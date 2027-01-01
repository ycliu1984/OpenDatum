"""Offline unit tests for the domain-agnostic adversarial review engine and circuit breaker."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy.orm import Session, sessionmaker

from opendatum.cache.store import InferenceCache, ModelRequest, ModelResponse
from opendatum.db import Base, create_db_engine
from opendatum.review.breaker import (
    MAX_EXTRA_PROMPT_CHARS,
    CircuitBreaker,
    build_extra_prompt,
)
from opendatum.review.engine import AdversarialReviewEngine
from opendatum.review.routing import (
    ADVERSARIAL_ISOLATION_PREFIX,
    HeterogeneousRouter,
    RoutingError,
)
from opendatum.review.schemas import (
    DeterministicFact,
    FindingDisposition,
    PerspectiveSpec,
    PerspectiveStatus,
    ReviewFinding,
    ReviewSeverity,
    ReviewTarget,
    ScaleTier,
    VerdictStatus,
)


def _sha(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


class MockReviewerProvider:
    """In-memory deterministic ReviewerProvider for offline tests."""

    def __init__(
        self,
        family: str,
        model_id: str,
        tier: int,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> None:
        self.family = family
        self.model_id = model_id
        self.tier = tier
        self._handler = handler
        self.calls: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        return self._handler(request)


def _ok_findings(
    *findings: dict[str, object], in_tok: int = 80, out_tok: int = 30
) -> ModelResponse:
    return ModelResponse(
        payload=json.dumps({"findings": list(findings)}),
        input_tokens=in_tok,
        output_tokens=out_tok,
    )


def _perspectives() -> list[PerspectiveSpec]:
    return [
        PerspectiveSpec(
            name="Lens Alpha",
            system_prompt="Check extraction accuracy.",
            prompt_version="alpha-v1",
            activation_tier=ScaleTier.SINGLE_PART,
        ),
        PerspectiveSpec(
            name="Lens Beta",
            system_prompt="Check PLM configuration rules.",
            prompt_version="beta-v1",
            activation_tier=ScaleTier.ASSEMBLY,
        ),
        PerspectiveSpec(
            name="Lens Gamma",
            system_prompt="Check hallucinations and ACL integrity.",
            prompt_version="gamma-v1",
            activation_tier=ScaleTier.HIGH_RISK,
        ),
    ]


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db_session:
        yield db_session
    engine.dispose()


@pytest.fixture
def cache(session: Session) -> InferenceCache:
    return InferenceCache(session)


def _target(
    *,
    scale_tier: ScaleTier = ScaleTier.SINGLE_PART,
    facts: list[DeterministicFact] | None = None,
    known_refs: list[str] | None = None,
    subject: str = '{"item_id":"PRT-001"}',
) -> ReviewTarget:
    return ReviewTarget(
        target_id="PRT-001",
        input_sha256=_sha(subject),
        intent="Verify PRT-001 candidate output",
        subject=subject,
        deterministic_facts=facts or [],
        scale_tier=scale_tier,
        known_node_refs=known_refs if known_refs is not None else ["PRT-001"],
    )


# --------------------------------------------------------------------------- routing & isolation
def test_heterogeneous_routing_forces_foreign_tier3(cache: InferenceCache) -> None:
    google_t2 = MockReviewerProvider("google", "gemini-primary", 2, lambda _: _ok_findings())
    google_t3 = MockReviewerProvider("google", "gemini-pro", 3, lambda _: _ok_findings())
    anthropic_t3 = MockReviewerProvider("anthropic", "claude-reason", 3, lambda _: _ok_findings())

    router = HeterogeneousRouter([google_t2, google_t3, anthropic_t3], cache)
    decision = router.select_reviewer(generator_family="google")
    assert decision.heterogeneous is True
    assert decision.degraded_isolation is False
    assert decision.provider.family == "anthropic"
    assert decision.provider.tier == 3

    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(scale_tier=ScaleTier.SINGLE_PART), generator_family="google")
    assert verdict.verdict == VerdictStatus.PASS
    assert verdict.degraded_isolation is False
    assert len(anthropic_t3.calls) == 1
    assert len(google_t3.calls) == 0
    assert anthropic_t3.calls[0].isolated is True
    assert not anthropic_t3.calls[0].system_prompt.startswith(ADVERSARIAL_ISOLATION_PREFIX)


def test_single_provider_degrades_to_isolated_context(cache: InferenceCache) -> None:
    only_provider = MockReviewerProvider("google", "gemini-single", 2, lambda _: _ok_findings())
    router = HeterogeneousRouter([only_provider], cache)
    decision = router.select_reviewer(generator_family="google")
    assert decision.heterogeneous is False
    assert decision.degraded_isolation is True

    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(scale_tier=ScaleTier.SINGLE_PART), generator_family="google")
    assert verdict.verdict == VerdictStatus.PASS
    assert verdict.degraded_isolation is True
    assert verdict.perspective_results[0].degraded_isolation is True
    assert only_provider.calls[0].isolated is True
    assert only_provider.calls[0].system_prompt.startswith(ADVERSARIAL_ISOLATION_PREFIX)


def test_empty_providers_rejected(cache: InferenceCache) -> None:
    with pytest.raises(RoutingError):
        HeterogeneousRouter([], cache)


# --------------------------------------------------------------------------- caching replay
def test_cache_zero_token_deterministic_replay(cache: InferenceCache) -> None:
    provider = MockReviewerProvider(
        "anthropic", "claude-reason", 3, lambda _: _ok_findings(in_tok=120, out_tok=40)
    )
    google = MockReviewerProvider("google", "gemini-primary", 2, lambda _: _ok_findings())
    router = HeterogeneousRouter([google, provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    target = _target(scale_tier=ScaleTier.ASSEMBLY)

    first = engine.review(target, generator_family="google")
    assert len(provider.calls) == 2
    assert all(r.cache_hit is False and r.tokens_spent == 160 for r in first.perspective_results)

    second = engine.review(target, generator_family="google")
    assert len(provider.calls) == 2  # zero additional provider calls
    assert all(r.cache_hit is True and r.tokens_spent == 0 for r in second.perspective_results)
    assert cache.hits == 2
    assert cache.tokens_saved == 320


# --------------------------------------------------------------------------- scale tier activation
@pytest.mark.parametrize(
    ("tier", "expected_count"),
    [
        (ScaleTier.SINGLE_PART, 1),
        (ScaleTier.ASSEMBLY, 2),
        (ScaleTier.HIGH_RISK, 3),
    ],
)
def test_scale_tier_activates_1_to_3_perspectives(
    cache: InferenceCache, tier: ScaleTier, expected_count: int
) -> None:
    provider = MockReviewerProvider("anthropic", "claude-reason", 3, lambda _: _ok_findings())
    router = HeterogeneousRouter([provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(scale_tier=tier))
    assert len(verdict.perspective_results) == expected_count
    assert len(provider.calls) == expected_count


# --------------------------------------------------------------------------- no silent skip
def test_perspective_exception_locks_verdict_at_contested(cache: InferenceCache) -> None:
    def flaky(req: ModelRequest) -> ModelResponse:
        if req.params.get("perspective") == "Lens Beta":
            raise RuntimeError("upstream 503")
        return _ok_findings()

    provider = MockReviewerProvider("anthropic", "claude-reason", 3, flaky)
    router = HeterogeneousRouter([provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(scale_tier=ScaleTier.ASSEMBLY))

    assert verdict.verdict == VerdictStatus.CONTESTED
    assert len(verdict.failed_perspectives) == 1
    assert verdict.failed_perspectives[0].perspective == "Lens Beta"
    assert "RuntimeError" in (verdict.failed_perspectives[0].error or "")
    assert verdict.locked_reasons


def test_perspective_empty_and_malformed_responses_locked_contested(cache: InferenceCache) -> None:
    def bad(req: ModelRequest) -> ModelResponse:
        if req.params.get("perspective") == "Lens Alpha":
            return ModelResponse(payload="   ", input_tokens=10, output_tokens=0)
        if req.params.get("perspective") == "Lens Beta":
            return ModelResponse(payload="{broken json", input_tokens=10, output_tokens=5)
        return _ok_findings()

    provider = MockReviewerProvider("anthropic", "claude-reason", 3, bad)
    router = HeterogeneousRouter([provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(scale_tier=ScaleTier.HIGH_RISK))

    assert verdict.verdict == VerdictStatus.CONTESTED
    failed = {r.perspective: r.error for r in verdict.failed_perspectives}
    assert set(failed) == {"Lens Alpha", "Lens Beta"}
    assert "empty" in (failed["Lens Alpha"] or "")
    assert "malformed" in (failed["Lens Beta"] or "")
    # Empty response must never be cached.
    assert cache.hits == 0


def test_perspective_timeout_never_silently_skipped(cache: InferenceCache) -> None:
    def slow(_: ModelRequest) -> ModelResponse:
        time.sleep(0.25)
        return _ok_findings()

    provider = MockReviewerProvider("anthropic", "claude-reason", 3, slow)
    router = HeterogeneousRouter([provider], cache, timeout_s=0.05)
    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(scale_tier=ScaleTier.SINGLE_PART))

    assert verdict.verdict == VerdictStatus.CONTESTED
    assert verdict.perspective_results[0].status == PerspectiveStatus.FAILED
    assert "ProviderTimeoutError" in (verdict.perspective_results[0].error or "")


# --------------------------------------------------------------------------- Lead Judgment
def test_lead_judgment_denoises_hallucinations_and_contradictions(cache: InferenceCache) -> None:
    facts = [
        DeterministicFact(
            fact_id="FACT-CLEAN-SHA",
            statement="Blueprint SHA-256 differs from previous revision.",
            severity=ReviewSeverity.INFO,
            violated=False,
            node_ref="PRT-001",
        ),
        DeterministicFact(
            fact_id="FACT-QTY-BAD",
            statement="Row qty is invalid.",
            severity=ReviewSeverity.WARNING,
            violated=True,
            node_ref="PRT-001",
        ),
    ]

    def noisy(_: ModelRequest) -> ModelResponse:
        return _ok_findings(
            {
                "severity": "blocker",
                "node_ref": "PRT-HALLUCINATED-999",
                "violated_rule": "missing_part",
                "fix": "Remove fake part.",
            },
            {
                "severity": "blocker",
                "node_ref": "PRT-001",
                "violated_rule": "sha_unchanged",
                "fix": "Upload new drawing.",
                "fact_refs": ["FACT-CLEAN-SHA"],  # contradicted by violated=False
            },
            {
                "severity": "warning",
                "node_ref": "PRT-001",
                "violated_rule": "qty_invalid",
                "fix": "Correct qty.",
                "fact_refs": ["FACT-QTY-BAD"],  # confirmed by violated=True
            },
        )

    provider = MockReviewerProvider("anthropic", "claude-reason", 3, noisy)
    router = HeterogeneousRouter([provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(facts=facts, known_refs=["PRT-001"]))

    assert verdict.verdict == VerdictStatus.CONTESTED  # only the confirmed warning survived
    decisions = {d.finding_id: d for d in verdict.lead_judgment}
    assert decisions["lens-alpha-01"].disposition == FindingDisposition.REJECT
    assert decisions["lens-alpha-02"].disposition == FindingDisposition.REJECT
    assert decisions["lens-alpha-03"].disposition == FindingDisposition.ACCEPT
    for dec in verdict.lead_judgment:
        assert dec.rationale and "\n" not in dec.rationale


def test_deterministic_fact_floor_blocks_sleepy_reviewer(cache: InferenceCache) -> None:
    facts = [
        DeterministicFact(
            fact_id="DET-001",
            statement="Unchanged blueprint_sha256 fingerprint trap.",
            severity=ReviewSeverity.BLOCKER,
            violated=True,
            node_ref="PRT-001",
        )
    ]
    provider = MockReviewerProvider("anthropic", "claude-reason", 3, lambda _: _ok_findings())
    router = HeterogeneousRouter([provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    verdict = engine.review(_target(facts=facts))

    assert verdict.verdict == VerdictStatus.REJECT
    assert any(f.finding_id == "FACT-DET-001" for f in verdict.accepted_findings)


# --------------------------------------------------------------------------- CircuitBreaker
def test_extra_prompt_compression_strictly_within_1000_chars() -> None:
    many_findings = [
        ReviewFinding(
            finding_id=f"f-{i}",
            perspective="Lens Alpha",
            severity=ReviewSeverity.BLOCKER if i % 2 == 0 else ReviewSeverity.WARNING,
            node_ref=f"PRT-{i:04d}",
            lens="Lens Alpha",
            violated_rule=f"rule_violation_{i}_" + ("x" * 60),
            fix="Re-extract the field carefully and verify against Layer A " + ("y" * 60),
        )
        for i in range(40)
    ]
    many_findings.append(
        ReviewFinding(
            finding_id="info-1",
            perspective="Lens Alpha",
            severity=ReviewSeverity.INFO,
            node_ref="PRT-INFO",
            lens="Lens Alpha",
            violated_rule="info_only",
            fix="Should be omitted from extra_prompt.",
        )
    )
    prompt = build_extra_prompt(many_findings)
    assert len(prompt) <= MAX_EXTRA_PROMPT_CHARS
    assert "PRT-INFO" not in prompt
    assert "[blocker]" in prompt


def test_circuit_breaker_trips_on_two_consecutive_rejects(cache: InferenceCache) -> None:
    facts = [
        DeterministicFact(
            fact_id="DET-001",
            statement="Annotation conflict on qty.",
            severity=ReviewSeverity.BLOCKER,
            violated=True,
            node_ref="PRT-001",
        )
    ]
    provider = MockReviewerProvider("anthropic", "claude-reason", 3, lambda _: _ok_findings())
    router = HeterogeneousRouter([provider], cache)
    engine = AdversarialReviewEngine(router, _perspectives())
    reject_verdict = engine.review(_target(facts=facts))
    pass_verdict = engine.review(_target())

    breaker = CircuitBreaker()

    first = breaker.record(reject_verdict)
    assert first.retry_allowed is True
    assert first.tripped is False
    assert first.consecutive_rejects == 1
    assert first.extra_prompt is not None and len(first.extra_prompt) <= MAX_EXTRA_PROMPT_CHARS

    # A PASS resets the consecutive counter.
    reset = breaker.record(pass_verdict)
    assert reset.consecutive_rejects == 0 and reset.retry_allowed is False and not reset.tripped

    # Two consecutive REJECTs trip the breaker.
    r1 = breaker.record(reject_verdict)
    assert r1.retry_allowed is True and not r1.tripped
    r2 = breaker.record(reject_verdict)
    assert r2.tripped is True
    assert r2.retry_allowed is False
    assert r2.escalate_to_human is True
    assert r2.consecutive_rejects == 2
    assert r2.extra_prompt is None

    # Stays tripped on subsequent calls.
    r3 = breaker.record(reject_verdict)
    assert r3.tripped is True and r3.retry_allowed is False

"""AdversarialReviewEngine: 1-3 perspectives, no silent skips, fact-checked Lead Judgment."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from opendatum.cache.store import ModelRequest, canonical_json
from opendatum.review.routing import HeterogeneousRouter, RouteDecision
from opendatum.review.schemas import (
    SCALE_TIER_RANK,
    DeterministicFact,
    FindingDisposition,
    LeadDecision,
    PerspectiveResult,
    PerspectiveSpec,
    PerspectiveStatus,
    ReviewFinding,
    ReviewSeverity,
    ReviewTarget,
    ReviewVerdict,
    VerdictStatus,
)

SEVERITY_RANK: dict[ReviewSeverity, int] = {
    ReviewSeverity.BLOCKER: 3,
    ReviewSeverity.WARNING: 2,
    ReviewSeverity.INFO: 1,
}
MAX_PERSPECTIVES = 3


class RawFinding(BaseModel):
    """Finding as emitted by a reviewer model."""

    model_config = ConfigDict(extra="ignore")

    severity: ReviewSeverity
    node_ref: str
    violated_rule: str
    message: str = ""
    fix: str
    fact_refs: list[str] = Field(default_factory=list)


class PerspectiveResponse(BaseModel):
    """Strict reviewer answer schema: ``{"findings": [...]}`` (an empty list means no issue)."""

    model_config = ConfigDict(extra="ignore")

    findings: list[RawFinding]


class LeadJudge(Protocol):
    def judge(self, target: ReviewTarget, findings: Sequence[ReviewFinding]) -> list[LeadDecision]:
        """Return exactly one decision per finding."""
        ...


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "perspective"


class FactCheckingLeadJudge:
    """Deterministic Lead Judgment: checks every finding against the deterministic facts."""

    def judge(self, target: ReviewTarget, findings: Sequence[ReviewFinding]) -> list[LeadDecision]:
        facts = {fact.fact_id: fact for fact in target.deterministic_facts}
        known_refs = set(target.known_node_refs) | {
            f.node_ref for f in facts.values() if f.node_ref
        }
        ordered = sorted(
            range(len(findings)), key=lambda i: (-SEVERITY_RANK[findings[i].severity], i)
        )
        decisions: dict[int, LeadDecision] = {}
        seen: set[tuple[str, str]] = set()
        for index in ordered:
            finding = findings[index]
            disposition, rationale = self._decide(finding, facts, known_refs, seen)
            decisions[index] = LeadDecision(
                finding_id=finding.finding_id, disposition=disposition, rationale=rationale
            )
        return [decisions[i] for i in range(len(findings))]

    @staticmethod
    def _decide(
        finding: ReviewFinding,
        facts: dict[str, DeterministicFact],
        known_refs: set[str],
        seen: set[tuple[str, str]],
    ) -> tuple[FindingDisposition, str]:
        reject = FindingDisposition.REJECT
        unknown = [ref for ref in finding.fact_refs if ref not in facts]
        if unknown:
            return reject, f"Rejected: it cites unknown deterministic fact {unknown[0]}."
        cited = [facts[ref] for ref in finding.fact_refs]
        if (
            cited
            and finding.severity != ReviewSeverity.INFO
            and not any(fact.violated for fact in cited)
        ):
            return reject, f"Rejected: deterministic fact {cited[0].fact_id} contradicts it."
        if known_refs and finding.node_ref not in known_refs:
            return reject, f"Rejected: node {finding.node_ref} does not exist in the input."
        key = (finding.node_ref, finding.violated_rule.strip().lower())
        if key in seen:
            return reject, "Rejected: duplicate of an already accepted finding."
        seen.add(key)
        if cited:
            return FindingDisposition.ACCEPT, f"Accepted: confirmed by fact {cited[0].fact_id}."
        return FindingDisposition.ACCEPT, "Accepted: consistent with all deterministic facts."


class AdversarialReviewEngine:
    """Runs the activated perspectives, then the Lead Judgment, then aggregates the light."""

    def __init__(
        self,
        router: HeterogeneousRouter,
        perspectives: Sequence[PerspectiveSpec],
        *,
        lead_judge: LeadJudge | None = None,
    ) -> None:
        if not perspectives:
            raise ValueError("At least one perspective is required.")
        self.router = router
        self.perspectives = list(perspectives)
        self.lead_judge: LeadJudge = lead_judge or FactCheckingLeadJudge()

    def active_perspectives(self, target: ReviewTarget) -> list[PerspectiveSpec]:
        rank = SCALE_TIER_RANK[target.scale_tier]
        active = [p for p in self.perspectives if SCALE_TIER_RANK[p.activation_tier] <= rank]
        if not active:
            raise ValueError("No perspective is activated for this scale tier.")
        return active[:MAX_PERSPECTIVES]

    def review(self, target: ReviewTarget, *, generator_family: str | None = None) -> ReviewVerdict:
        decision = self.router.select_reviewer(generator_family)
        results = [
            self._run_perspective(spec, target, decision)
            for spec in self.active_perspectives(target)
        ]
        findings = [finding for result in results for finding in result.findings]
        decisions = self.lead_judge.judge(target, findings)
        self._check_decisions(findings, decisions)

        findings, decisions = self._apply_fact_floor(target, findings, decisions)
        verdict, locked = self._aggregate(findings, decisions, results)
        return ReviewVerdict(
            target_id=target.target_id,
            input_sha256=target.input_sha256,
            intent=target.intent,
            verdict=verdict,
            findings=findings,
            lead_judgment=decisions,
            perspective_results=results,
            degraded_isolation=decision.degraded_isolation,
            locked_reasons=locked,
        )

    # -------------------------------------------------------------------- perspectives
    def _run_perspective(
        self, spec: PerspectiveSpec, target: ReviewTarget, decision: RouteDecision
    ) -> PerspectiveResult:
        provider = decision.provider
        base = PerspectiveResult(
            perspective=spec.name,
            status=PerspectiveStatus.FAILED,
            degraded_isolation=decision.degraded_isolation,
            provider_family=provider.family,
            model_id=provider.model_id,
        )
        request = ModelRequest(
            system_prompt=spec.system_prompt,
            user_prompt=canonical_json(
                {
                    "intent": target.intent,
                    "input_sha256": target.input_sha256,
                    "subject": target.subject,
                    "deterministic_facts": [
                        f.model_dump(mode="json") for f in target.deterministic_facts
                    ],
                }
            ),
            prompt_version=spec.prompt_version,
            params={"temperature": 0, "perspective": spec.name},
        )
        try:
            call = self.router.invoke(decision, request)
        except Exception as exc:  # noqa: BLE001 - every failure must be recorded, never skipped
            return base.model_copy(update={"error": f"{type(exc).__name__}: {exc}"})

        base = base.model_copy(
            update={"cache_hit": call.cache_hit, "tokens_spent": call.tokens_spent}
        )
        if not call.payload or not call.payload.strip():
            return base.model_copy(update={"error": "empty response"})
        try:
            parsed = PerspectiveResponse.model_validate_json(call.payload)
        except (ValidationError, json.JSONDecodeError, ValueError) as exc:
            return base.model_copy(update={"error": f"malformed response: {exc}"[:300]})

        findings = [
            ReviewFinding(
                finding_id=f"{_slug(spec.name)}-{index:02d}",
                perspective=spec.name,
                lens=spec.name,
                **raw.model_dump(),
            )
            for index, raw in enumerate(parsed.findings, start=1)
        ]
        return base.model_copy(update={"status": PerspectiveStatus.OK, "findings": findings})

    # -------------------------------------------------------------------- judgment + verdict
    @staticmethod
    def _check_decisions(
        findings: Sequence[ReviewFinding], decisions: Sequence[LeadDecision]
    ) -> None:
        if [d.finding_id for d in decisions] != [f.finding_id for f in findings]:
            raise ValueError("Lead judge must return exactly one decision per finding, in order.")

    @staticmethod
    def _apply_fact_floor(
        target: ReviewTarget,
        findings: list[ReviewFinding],
        decisions: list[LeadDecision],
    ) -> tuple[list[ReviewFinding], list[LeadDecision]]:
        """Violated blocker/warning facts always count, even if no reviewer noticed them."""
        accepted = [
            f
            for f, d in zip(findings, decisions, strict=True)
            if d.disposition == FindingDisposition.ACCEPT
        ]
        out_findings, out_decisions = list(findings), list(decisions)
        for fact in target.deterministic_facts:
            if not fact.violated or fact.severity == ReviewSeverity.INFO:
                continue
            covered = any(
                fact.fact_id in f.fact_refs
                and SEVERITY_RANK[f.severity] >= SEVERITY_RANK[fact.severity]
                for f in accepted
            )
            if covered:
                continue
            synthetic = ReviewFinding(
                finding_id=f"FACT-{fact.fact_id}",
                perspective="deterministic",
                lens="Deterministic Guard",
                severity=fact.severity,
                node_ref=fact.node_ref or target.target_id,
                violated_rule=fact.fact_id,
                message=fact.statement,
                fix=f"Resolve the deterministic violation: {fact.statement}",
                fact_refs=[fact.fact_id],
            )
            out_findings.append(synthetic)
            out_decisions.append(
                LeadDecision(
                    finding_id=synthetic.finding_id,
                    disposition=FindingDisposition.ACCEPT,
                    rationale=f"Accepted: deterministic fact {fact.fact_id} is violated.",
                )
            )
        return out_findings, out_decisions

    @staticmethod
    def _aggregate(
        findings: Sequence[ReviewFinding],
        decisions: Sequence[LeadDecision],
        results: Sequence[PerspectiveResult],
    ) -> tuple[VerdictStatus, list[str]]:
        accepted = [
            f
            for f, d in zip(findings, decisions, strict=True)
            if d.disposition == FindingDisposition.ACCEPT
        ]
        if any(f.severity == ReviewSeverity.BLOCKER for f in accepted):
            verdict = VerdictStatus.REJECT
        elif any(f.severity == ReviewSeverity.WARNING for f in accepted):
            verdict = VerdictStatus.CONTESTED
        else:
            verdict = VerdictStatus.PASS

        locked: list[str] = []
        failed = [r for r in results if r.status == PerspectiveStatus.FAILED]
        if failed:
            locked = [f"perspective '{r.perspective}' failed: {r.error}" for r in failed]
            if verdict == VerdictStatus.PASS:  # an incomplete review can never be green
                verdict = VerdictStatus.CONTESTED
        return verdict, locked

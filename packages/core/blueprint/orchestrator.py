"""End-to-end blueprint verification orchestrator (strictly read-only on PLM BOM).

Pipeline:
``ingest_pdf -> BlueprintExtractor (ROI-only, cached) -> DeterministicBlueprintGuard (4 rules +
ACL ghost mask) -> AdversarialReviewEngine (1..3 lenses) -> CircuitBreaker (<=2 REJECTs)``
-> :class:`BlueprintVerificationBundle`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from opendatum.blueprint.deterministic_guard import DeterministicBlueprintGuard
from opendatum.blueprint.extractor import BlueprintExtractor
from opendatum.blueprint.ingest import DEFAULT_DPI, ingest_pdf
from opendatum.blueprint.perspectives import infer_scale_tier
from opendatum.blueprint.schemas import (
    AttemptRecord,
    BlueprintPacket,
    BlueprintVerificationBundle,
    BreakerDecisionModel,
    DeterministicReport,
)
from opendatum.cache.store import canonical_json
from opendatum.review.breaker import TRIP_THRESHOLD, CircuitBreaker
from opendatum.review.engine import AdversarialReviewEngine
from opendatum.review.schemas import (
    DeterministicFact,
    ReviewSeverity,
    ReviewTarget,
    ScaleTier,
    VerdictStatus,
)

VERDICT_TO_LIGHT: dict[VerdictStatus, Literal["green", "yellow", "red"]] = {
    VerdictStatus.PASS: "green",
    VerdictStatus.CONTESTED: "yellow",
    VerdictStatus.REJECT: "red",
}


def build_review_target(
    packet: BlueprintPacket,
    report: DeterministicReport,
    *,
    scale_tier: ScaleTier | None = None,
) -> ReviewTarget:
    """Build a sanitized :class:`ReviewTarget` using ONLY ACL-masked draft fields."""
    target_id = report.masked_title_block.item_id or packet.source_name
    subject_payload = {
        "source_name": packet.source_name,
        "page_index": packet.page_index,
        "page_count": packet.page_count,
        "has_native_text": packet.has_native_text,
        "skew_angle_deg": packet.skew_angle_deg,
        "title_block": report.masked_title_block.model_dump(mode="json"),
        "bom_rows": [row.model_dump(mode="json") for row in report.masked_rows],
        "diff_regions": [region.model_dump(mode="json") for region in packet.diff_regions],
        "restricted_item_ids": report.restricted_item_ids,
    }
    facts = [
        DeterministicFact(
            fact_id=issue.issue_id,
            statement=f"[{issue.rule_id}] {issue.message}",
            severity=issue.severity,
            violated=issue.severity != ReviewSeverity.INFO,
            node_ref=issue.node_ref,
        )
        for issue in report.issues
    ]
    known_refs: set[str] = {target_id, packet.source_name, "title_block"}
    for row in report.masked_rows:
        if row.child_item_id:
            known_refs.add(row.child_item_id)
        if row.find_no is not None:
            known_refs.add(f"find_no:{row.find_no}")
    for issue in report.issues:
        known_refs.add(issue.node_ref)

    resolved_tier = scale_tier or infer_scale_tier(packet, report)
    return ReviewTarget(
        target_id=target_id,
        input_sha256=packet.source_sha256,
        intent=f"Verify engineering blueprint extraction for {target_id}",
        subject=canonical_json(subject_payload),
        deterministic_facts=facts,
        scale_tier=resolved_tier,
        known_node_refs=sorted(known_refs),
    )


class BlueprintOrchestrator:
    """Connects ingestion, ROI extraction, deterministic guard, adversarial review, and breaker."""

    def __init__(
        self,
        extractor: BlueprintExtractor,
        guard: DeterministicBlueprintGuard,
        review_engine: AdversarialReviewEngine,
        *,
        trip_threshold: int = TRIP_THRESHOLD,
    ) -> None:
        self.extractor = extractor
        self.guard = guard
        self.review_engine = review_engine
        self.trip_threshold = trip_threshold

    def verify(
        self,
        source: Path | bytes,
        *,
        source_name: str | None = None,
        page_index: int = 0,
        dpi: int = DEFAULT_DPI,
        scale_tier: ScaleTier | None = None,
    ) -> BlueprintVerificationBundle:
        """Ingest a PDF blueprint and run the full verification pipeline."""
        packet = ingest_pdf(source, source_name=source_name, page_index=page_index, dpi=dpi)
        return self.verify_packet(packet, scale_tier=scale_tier)

    def verify_packet(
        self,
        packet: BlueprintPacket,
        *,
        scale_tier: ScaleTier | None = None,
    ) -> BlueprintVerificationBundle:
        """Run extract -> deterministic_guard -> review_engine -> circuit_breaker on a packet."""
        breaker = CircuitBreaker(trip_threshold=self.trip_threshold)
        attempts: list[AttemptRecord] = []
        extra_prompt: str | None = None

        while True:
            extraction = self.extractor.extract(packet, extra_prompt=extra_prompt)
            report = self.guard.evaluate(packet, extraction)
            target = build_review_target(packet, report, scale_tier=scale_tier)
            generator_family = extraction.provider_family or self.extractor.provider.family
            verdict = self.review_engine.review(target, generator_family=generator_family)
            decision = breaker.record(verdict)

            attempts.append(
                AttemptRecord(
                    attempt=len(attempts) + 1,
                    extra_prompt=extra_prompt,
                    extraction=extraction,
                    report=report,
                    verdict=verdict,
                    breaker=BreakerDecisionModel.from_decision(decision),
                )
            )
            if decision.retry_allowed:
                extra_prompt = decision.extra_prompt
                continue
            break

        last = attempts[-1]
        return BlueprintVerificationBundle(
            source_name=packet.source_name,
            source_sha256=packet.source_sha256,
            light=VERDICT_TO_LIGHT[last.verdict.verdict],
            verdict=last.verdict.verdict,
            escalate_to_human=last.breaker.escalate_to_human,
            circuit_breaker_tripped=last.breaker.tripped,
            packet=packet,
            attempts=attempts,
            final_extraction=last.extraction,
            final_report=last.report,
            final_verdict=last.verdict,
        )

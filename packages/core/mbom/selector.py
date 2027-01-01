"""Deterministic multi-process routing selector and backup-plan override helpers."""

from __future__ import annotations

from collections.abc import Iterable

from .schema import DispatchRoutingDecision, ProcessPlan, RoutingCandidate


def _normalize_tags(tags: Iterable[str] | None) -> list[str]:
    """Strip, lowercase, and deduplicate tags while preserving first-seen order."""
    if not tags:
        return []
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in tags:
        cleaned = raw.strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return normalized


def recommend_process_plans(
    plans: list[ProcessPlan],
    mbom_part_number: str,
    requested_tags: list[str] | None = None,
    required_tags: list[str] | None = None,
    work_order_id: str = "WO-DRAFT",
) -> DispatchRoutingDecision:
    """Rank alternative process plans for an MBOM part and recommend the best eligible plan.

    Rules:
    - Filters plans matching `mbom_part_number`.
    - Normalizes all tags via strip + lowercase.
    - Marks inactive plans (`is_active=False`) as `eligible=False` with reason `"inactive"`.
    - Marks plans missing any `required_tags` as `eligible=False` with
      `missing_required_tags` populated.
    - Computes `match_score = len(matched_tags) / len(requested_tags)` when
      `requested_tags` is non-empty, else `1.0`.
    - Sorts eligible candidates deterministically by `(-len(matched_tags), priority, plan_id)`
      (lower `priority` integer ranks higher) and places ineligible candidates after
      eligible ones.
    - Raises `ValueError` if no eligible active plan exists.
    """
    norm_requested = _normalize_tags(requested_tags)
    norm_required = _normalize_tags(required_tags)

    part_plans = [plan for plan in plans if plan.mbom_part_number == mbom_part_number]
    candidates: list[RoutingCandidate] = []

    for plan in part_plans:
        plan_tag_set = set(_normalize_tags(plan.config_tags))
        matched_tags = sorted(tag for tag in norm_requested if tag in plan_tag_set)
        missing_required = sorted(tag for tag in norm_required if tag not in plan_tag_set)

        match_score = (
            len(matched_tags) / len(norm_requested) if norm_requested else 1.0
        )

        if not plan.is_active:
            eligible = False
            reason = "inactive"
        elif missing_required:
            eligible = False
            reason = f"missing required tags: {', '.join(missing_required)}"
        else:
            eligible = True
            if norm_requested:
                reason = f"eligible (matched {len(matched_tags)}/{len(norm_requested)} requested tags)"
            else:
                reason = "eligible (priority ranking)"

        candidates.append(
            RoutingCandidate(
                plan_id=plan.plan_id,
                plan_name=plan.plan_name,
                priority=plan.priority,
                matched_tags=matched_tags,
                missing_required_tags=missing_required,
                match_score=match_score,
                eligible=eligible,
                reason=reason,
            )
        )

    candidates.sort(
        key=lambda c: (
            0 if c.eligible else 1,
            -len(c.matched_tags),
            c.priority,
            c.plan_id,
        )
    )

    if not candidates or not candidates[0].eligible:
        raise ValueError(
            f"No eligible active process plan found for MBOM part {mbom_part_number!r}"
        )

    top_plan_id = candidates[0].plan_id
    return DispatchRoutingDecision(
        work_order_id=work_order_id,
        mbom_part_number=mbom_part_number,
        requested_tags=norm_requested,
        selected_plan_id=top_plan_id,
        recommended_plan_id=top_plan_id,
        is_manual_override=False,
        override_reason="",
        override_by=None,
        candidates=candidates,
    )


def switch_to_backup_plan(
    decision: DispatchRoutingDecision,
    backup_plan_id: str,
    operator: str,
    reason: str = "",
) -> DispatchRoutingDecision:
    """Return a new DispatchRoutingDecision switched to an eligible backup plan.

    Validates that `backup_plan_id` exists in `decision.candidates` and has
    `eligible=True`, raising `ValueError` otherwise.
    """
    target: RoutingCandidate | None = None
    for candidate in decision.candidates:
        if candidate.plan_id == backup_plan_id:
            target = candidate
            break

    if target is None:
        raise ValueError(
            f"Backup plan {backup_plan_id!r} not found in dispatch candidates for "
            f"{decision.mbom_part_number!r}"
        )
    if not target.eligible:
        raise ValueError(
            f"Backup plan {backup_plan_id!r} is ineligible: {target.reason}"
        )

    cloned_candidates = [
        RoutingCandidate(
            plan_id=c.plan_id,
            plan_name=c.plan_name,
            priority=c.priority,
            matched_tags=list(c.matched_tags),
            missing_required_tags=list(c.missing_required_tags),
            match_score=c.match_score,
            eligible=c.eligible,
            reason=c.reason,
        )
        for c in decision.candidates
    ]

    return DispatchRoutingDecision(
        work_order_id=decision.work_order_id,
        mbom_part_number=decision.mbom_part_number,
        requested_tags=list(decision.requested_tags),
        selected_plan_id=backup_plan_id,
        recommended_plan_id=decision.recommended_plan_id,
        is_manual_override=(backup_plan_id != decision.recommended_plan_id),
        override_reason=reason,
        override_by=operator,
        candidates=cloned_candidates,
    )

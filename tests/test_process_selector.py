"""Unit tests for deterministic multi-process routing selection and backup plan switching."""

from __future__ import annotations

import pytest

from opendatum.mbom import (
    ProcessPlan,
    recommend_process_plans,
    switch_to_backup_plan,
)


def _sample_plans() -> list[ProcessPlan]:
    return [
        ProcessPlan(
            plan_id="PLAN-CNC-STD",
            mbom_part_number="MFG-TW-STR-CARBON-01",
            plan_name="Standard 5-Axis CNC + Autoclave",
            config_tags=[" Plant-TW ", "Autoclave", "Low-Volume"],
            priority=20,
            is_active=True,
        ),
        ProcessPlan(
            plan_id="PLAN-PRESS-HIGH",
            mbom_part_number="MFG-TW-STR-CARBON-01",
            plan_name="Compression Mold High-Volume Line",
            config_tags=["plant-tw", "autoclave", "high-volume"],
            priority=10,
            is_active=True,
        ),
        ProcessPlan(
            plan_id="PLAN-BACKUP-MAN",
            mbom_part_number="MFG-TW-STR-CARBON-01",
            plan_name="Manual Layup Backup Line",
            config_tags=["plant-tw", "manual", "rush"],
            priority=30,
            is_active=True,
        ),
        ProcessPlan(
            plan_id="PLAN-LEGACY-OFF",
            mbom_part_number="MFG-TW-STR-CARBON-01",
            plan_name="Decommissioned Line 1",
            config_tags=["plant-tw", "autoclave", "high-volume"],
            priority=1,
            is_active=False,
        ),
        ProcessPlan(
            plan_id="PLAN-OTHER-PART",
            mbom_part_number="ASM-EXO-HIP",
            plan_name="Unrelated Part Plan",
            config_tags=["plant-tw", "autoclave"],
            priority=1,
            is_active=True,
        ),
    ]


def test_tag_matching_normalization_and_priority_tie_breaking() -> None:
    plans = _sample_plans()

    # Both PLAN-PRESS-HIGH (priority 10) and PLAN-CNC-STD (priority 20) match 2/2 tags;
    # lower priority integer (10 < 20) must win, and unrelated part plan must be filtered out.
    decision = recommend_process_plans(
        plans,
        mbom_part_number="MFG-TW-STR-CARBON-01",
        requested_tags=[" PLANT-TW ", "AutoClave"],
        work_order_id="WO-2026-101",
    )

    assert decision.work_order_id == "WO-2026-101"
    assert decision.requested_tags == ["plant-tw", "autoclave"]
    assert decision.recommended_plan_id == "PLAN-PRESS-HIGH"
    assert decision.selected_plan_id == "PLAN-PRESS-HIGH"
    assert decision.is_manual_override is False
    assert [c.plan_id for c in decision.candidates] == [
        "PLAN-PRESS-HIGH",
        "PLAN-CNC-STD",
        "PLAN-BACKUP-MAN",
        "PLAN-LEGACY-OFF",
    ]
    assert decision.candidates[0].match_score == 1.0
    assert decision.candidates[2].match_score == 0.5

    # Empty requested_tags defaults match_score to 1.0 and ranks purely by priority
    default_decision = recommend_process_plans(
        plans,
        mbom_part_number="MFG-TW-STR-CARBON-01",
    )
    assert default_decision.recommended_plan_id == "PLAN-PRESS-HIGH"
    assert default_decision.candidates[0].match_score == 1.0


def test_required_tags_hard_filtering_and_inactive_exclusion() -> None:
    plans = _sample_plans()
    decision = recommend_process_plans(
        plans,
        mbom_part_number="MFG-TW-STR-CARBON-01",
        requested_tags=["rush"],
        required_tags=["PLANT-TW", "AUTOCLAVE"],
        work_order_id="WO-2026-102",
    )

    # PLAN-BACKUP-MAN matches "rush" but is missing required "autoclave" -> ineligible
    # PLAN-LEGACY-OFF has all tags and priority 1, but is_active=False -> ineligible ("inactive")
    assert decision.recommended_plan_id == "PLAN-PRESS-HIGH"
    by_id = {c.plan_id: c for c in decision.candidates}

    assert by_id["PLAN-PRESS-HIGH"].eligible is True
    assert by_id["PLAN-CNC-STD"].eligible is True

    assert by_id["PLAN-BACKUP-MAN"].eligible is False
    assert by_id["PLAN-BACKUP-MAN"].missing_required_tags == ["autoclave"]

    assert by_id["PLAN-LEGACY-OFF"].eligible is False
    assert by_id["PLAN-LEGACY-OFF"].reason == "inactive"

    # Ineligible candidates must come strictly after all eligible candidates
    eligible_flags = [c.eligible for c in decision.candidates]
    assert eligible_flags == [True, True, False, False]


def test_no_eligible_plan_raises_value_error() -> None:
    plans = _sample_plans()

    with pytest.raises(ValueError, match="No eligible active process plan"):
        recommend_process_plans(
            plans,
            mbom_part_number="MFG-TW-STR-CARBON-01",
            required_tags=["nonexistent-cert"],
        )

    with pytest.raises(ValueError, match="No eligible active process plan"):
        recommend_process_plans(
            [p for p in plans if not p.is_active],
            mbom_part_number="MFG-TW-STR-CARBON-01",
        )

    with pytest.raises(ValueError, match="No eligible active process plan"):
        recommend_process_plans(plans, mbom_part_number="UNKNOWN-PART-999")


def test_deterministic_ordering_regardless_of_input_order() -> None:
    tied_plans = [
        ProcessPlan(
            plan_id="PLAN-B",
            mbom_part_number="PRT-TIE",
            plan_name="Line B",
            config_tags=["iso-9001"],
            priority=10,
        ),
        ProcessPlan(
            plan_id="PLAN-A",
            mbom_part_number="PRT-TIE",
            plan_name="Line A",
            config_tags=["iso-9001"],
            priority=10,
        ),
        ProcessPlan(
            plan_id="PLAN-C",
            mbom_part_number="PRT-TIE",
            plan_name="Line C",
            config_tags=["iso-9001"],
            priority=20,
        ),
    ]

    forward = recommend_process_plans(tied_plans, "PRT-TIE", requested_tags=["iso-9001"])
    reversed_order = recommend_process_plans(
        list(reversed(tied_plans)), "PRT-TIE", requested_tags=["iso-9001"]
    )

    assert [c.plan_id for c in forward.candidates] == ["PLAN-A", "PLAN-B", "PLAN-C"]
    assert [c.plan_id for c in reversed_order.candidates] == ["PLAN-A", "PLAN-B", "PLAN-C"]
    assert forward.recommended_plan_id == reversed_order.recommended_plan_id == "PLAN-A"


def test_switch_to_backup_plan_valid_revert_and_rejections() -> None:
    decision = recommend_process_plans(
        _sample_plans(),
        mbom_part_number="MFG-TW-STR-CARBON-01",
        requested_tags=["plant-tw", "autoclave"],
        required_tags=["plant-tw", "autoclave"],
        work_order_id="WO-2026-103",
    )
    assert decision.recommended_plan_id == "PLAN-PRESS-HIGH"

    # Valid switch to eligible backup plan
    switched = switch_to_backup_plan(
        decision,
        backup_plan_id="PLAN-CNC-STD",
        operator="eng.lin",
        reason="Press #1 scheduled maintenance",
    )
    assert switched.selected_plan_id == "PLAN-CNC-STD"
    assert switched.recommended_plan_id == "PLAN-PRESS-HIGH"
    assert switched.is_manual_override is True
    assert switched.override_by == "eng.lin"
    assert switched.override_reason == "Press #1 scheduled maintenance"
    # Original decision must remain unchanged
    assert decision.selected_plan_id == "PLAN-PRESS-HIGH"
    assert decision.is_manual_override is False

    # Switch back to the recommended plan clears is_manual_override
    reverted = switch_to_backup_plan(
        switched,
        backup_plan_id="PLAN-PRESS-HIGH",
        operator="eng.lin",
        reason="Press #1 back online",
    )
    assert reverted.selected_plan_id == "PLAN-PRESS-HIGH"
    assert reverted.is_manual_override is False
    assert reverted.override_by == "eng.lin"
    assert reverted.override_reason == "Press #1 back online"

    # Reject ineligible plan (missing required tag)
    with pytest.raises(ValueError, match="ineligible"):
        switch_to_backup_plan(decision, "PLAN-BACKUP-MAN", operator="eng.lin")

    # Reject inactive plan
    with pytest.raises(ValueError, match="ineligible"):
        switch_to_backup_plan(decision, "PLAN-LEGACY-OFF", operator="eng.lin")

    # Reject unknown plan ID
    with pytest.raises(ValueError, match="not found"):
        switch_to_backup_plan(decision, "PLAN-DOES-NOT-EXIST", operator="eng.lin")

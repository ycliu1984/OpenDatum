"""Deterministic offline rule-based routing and operation-BOM drafter."""

from __future__ import annotations

import re

from .schema import MBOMItem, MBOMView, RoutingOperation

_STANDARD_OPERATIONS: tuple[tuple[str, str, str, int], ...] = (
    ("OP10", "Fabrication", "WC-FAB", 10),
    ("OP20", "Sub-Assembly", "WC-SUBASM", 20),
    ("OP30", "Final Assembly", "WC-FINAL", 30),
    ("OP40", "Inspection & QA", "WC-QA", 40),
)

_FIXTURE_CATEGORIES: frozenset[str] = frozenset({"fixture", "tooling"})
_OP_NUM_RE = re.compile(r"(\d+)")


def _infer_sequence(op_code: str, fallback: int = 90) -> int:
    match = _OP_NUM_RE.search(op_code)
    return int(match.group(1)) if match else fallback


def _default_op_for_item(item: MBOMItem) -> str:
    """Assign a deterministic standard operation code for an unassigned MBOMItem."""
    if item.item_category == "tooling":
        return "OP10"
    if item.item_category == "fixture":
        return "OP20"
    if item.item_category == "part" and item.make_or_buy.lower() == "make":
        return "OP10"
    if item.item_category == "assembly" and item.parent_mfg_part_number is not None:
        return "OP20"
    return "OP30"


def _estimate_minutes(op_code: str, consumed_count: int, fixture_count: int) -> float:
    if op_code == "OP10":
        return float(15.0 * consumed_count + 5.0 * fixture_count)
    if op_code == "OP20":
        return float(10.0 * consumed_count + 3.0 * fixture_count)
    if op_code == "OP30":
        return float(10.0 + 4.0 * consumed_count + 2.0 * fixture_count)
    if op_code == "OP40":
        return float(10.0 + 2.0 * consumed_count + 2.0 * fixture_count)
    return float(5.0 * (consumed_count + fixture_count))


def draft_routing_and_op_bom(mbom_view: MBOMView) -> MBOMView:
    """Deterministically draft standard routing operations and operation BOM links.

    Standard operations:
    - OP10 Fabrication: make parts (and tooling)
    - OP20 Sub-Assembly: sub-assemblies (and fixtures)
    - OP30 Final Assembly: bought/top-level parts and consumables
    - OP40 Inspection & QA: final quality inspection step

    Preserves any existing non-null `operation_code` on items without overwriting,
    and populates `consumed_part_numbers` and `assigned_fixtures` deterministically.
    """
    existing_ops_by_code: dict[str, RoutingOperation] = {
        op.op_code: op for op in mbom_view.operations
    }

    ops_by_code: dict[str, RoutingOperation] = {}
    for op_code, op_name, work_center, sequence in _STANDARD_OPERATIONS:
        prev = existing_ops_by_code.get(op_code)
        ops_by_code[op_code] = RoutingOperation(
            op_code=op_code,
            op_name=prev.op_name if prev else op_name,
            work_center=prev.work_center if prev else work_center,
            sequence=prev.sequence if prev else sequence,
            consumed_part_numbers=[],
            assigned_fixtures=[],
            estimated_minutes=prev.estimated_minutes if prev else 0.0,
        )

    for op_code, prev in existing_ops_by_code.items():
        if op_code not in ops_by_code:
            ops_by_code[op_code] = RoutingOperation(
                op_code=prev.op_code,
                op_name=prev.op_name,
                work_center=prev.work_center,
                sequence=prev.sequence,
                consumed_part_numbers=[],
                assigned_fixtures=[],
                estimated_minutes=prev.estimated_minutes,
            )

    drafted_items: list[MBOMItem] = []

    for item in mbom_view.items:
        assigned_op_code = item.operation_code if item.operation_code else _default_op_for_item(item)

        if assigned_op_code not in ops_by_code:
            ops_by_code[assigned_op_code] = RoutingOperation(
                op_code=assigned_op_code,
                op_name=f"Custom Operation {assigned_op_code}",
                work_center="WC-CUSTOM",
                sequence=_infer_sequence(assigned_op_code),
                consumed_part_numbers=[],
                assigned_fixtures=[],
                estimated_minutes=0.0,
            )

        target_op = ops_by_code[assigned_op_code]
        if item.item_category in _FIXTURE_CATEGORIES:
            if item.mfg_part_number not in target_op.assigned_fixtures:
                target_op.assigned_fixtures.append(item.mfg_part_number)
        else:
            if item.mfg_part_number not in target_op.consumed_part_numbers:
                target_op.consumed_part_numbers.append(item.mfg_part_number)

        drafted_items.append(
            MBOMItem(
                mbom_item_id=item.mbom_item_id,
                mfg_part_number=item.mfg_part_number,
                source_ebom_part_number=item.source_ebom_part_number,
                name=item.name,
                parent_mfg_part_number=item.parent_mfg_part_number,
                quantity=item.quantity,
                origin=item.origin,
                item_category=item.item_category,
                operation_code=assigned_op_code,
                flattened_from=list(item.flattened_from),
                locked_by_mfg=item.locked_by_mfg,
                notes=item.notes,
                make_or_buy=item.make_or_buy,
            )
        )

    ordered_ops = sorted(ops_by_code.values(), key=lambda op: (op.sequence, op.op_code))
    for op in ordered_ops:
        if op.estimated_minutes == 0.0:
            op.estimated_minutes = _estimate_minutes(
                op.op_code,
                len(op.consumed_part_numbers),
                len(op.assigned_fixtures),
            )

    return MBOMView(
        view_id=mbom_view.view_id,
        root_part_number=mbom_view.root_part_number,
        mfg_view_name=mbom_view.mfg_view_name,
        items=drafted_items,
        operations=ordered_ops,
    )

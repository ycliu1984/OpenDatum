"""Deterministic EBOM-to-MBOM phantom flattening and non-destructive re-sync engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .schema import EBOMItem, MBOMItem, MBOMView, RoutingOperation, SyncDiffReport


def _validate_acyclic(ebom_items: Sequence[EBOMItem]) -> None:
    """Validate that the EBOM parent-child graph contains no cycles."""
    children_map: dict[str, list[str]] = {}
    all_nodes: set[str] = set()

    for item in ebom_items:
        all_nodes.add(item.part_number)
        if item.parent_part_number is not None:
            if item.parent_part_number == item.part_number:
                raise ValueError(f"Cycle detected in EBOM: self-loop on {item.part_number!r}")
            all_nodes.add(item.parent_part_number)
            children_map.setdefault(item.parent_part_number, []).append(item.part_number)

    # 0 = unvisited, 1 = visiting (on current recursion stack), 2 = fully visited
    state: dict[str, int] = {}
    stack: list[str] = []

    def _dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for child in children_map.get(node, ()):
            child_state = state.get(child, 0)
            if child_state == 1:
                cycle_start = stack.index(child)
                cycle_path = " -> ".join([*stack[cycle_start:], child])
                raise ValueError(f"Cycle detected in EBOM: {cycle_path}")
            if child_state == 0:
                _dfs(child)
        stack.pop()
        state[node] = 2

    for node in sorted(all_nodes):
        if state.get(node, 0) == 0:
            _dfs(node)


def _map_mfg_pn(ebom_pn: str, mfg_part_map: Mapping[str, str] | None) -> str:
    if mfg_part_map and ebom_pn in mfg_part_map:
        return mfg_part_map[ebom_pn]
    return ebom_pn


def _make_item_id(view_name: str, parent_mfg_pn: str | None, mfg_pn: str) -> str:
    parent_key = parent_mfg_pn if parent_mfg_pn is not None else "ROOT"
    return f"{view_name}:{parent_key}:{mfg_pn}"


def flatten_ebom_to_mbom(
    ebom_items: Sequence[EBOMItem],
    root_part_number: str,
    view_name: str = "MBOM-DEFAULT",
    mfg_part_map: Mapping[str, str] | None = None,
) -> tuple[MBOMView, list[str]]:
    """Flatten an EBOM hierarchy into an MBOMView by dissolving phantom assemblies.

    Recursively flattens single and nested `is_phantom=True` assemblies by
    multiplying child quantities along the phantom chain, re-attaching concrete
    children to the nearest non-phantom parent, recording phantom part numbers
    in `flattened_from`, applying optional `mfg_part_map` while preserving
    `source_ebom_part_number`, and raising `ValueError` on cycles.
    """
    _validate_acyclic(ebom_items)

    children_by_parent: dict[str, list[EBOMItem]] = {}
    root_candidates: list[EBOMItem] = []

    for item in ebom_items:
        if item.parent_part_number is None and item.part_number == root_part_number:
            root_candidates.append(item)
        if item.parent_part_number is not None:
            children_by_parent.setdefault(item.parent_part_number, []).append(item)

    if not root_candidates:
        # Also allow root item if listed with matching part_number even when not parentless
        fallback_roots = [i for i in ebom_items if i.part_number == root_part_number]
        if not fallback_roots:
            raise ValueError(f"Root part {root_part_number!r} not found in ebom_items")
        root_item = fallback_roots[0]
    else:
        root_item = root_candidates[0]

    if root_item.is_phantom:
        raise ValueError(f"Root part {root_part_number!r} cannot have is_phantom=True")

    flattened_phantoms: list[str] = []
    seen_phantoms: set[str] = set()
    emitted_items: list[MBOMItem] = []
    emitted_index: dict[tuple[str | None, str], MBOMItem] = {}

    def _has_concrete_descendant(ebom_pn: str) -> bool:
        for child in children_by_parent.get(ebom_pn, ()):
            if not child.is_phantom:
                return True
            if _has_concrete_descendant(child.part_number):
                return True
        return False

    def _record_item(
        ebom_item: EBOMItem,
        parent_mfg_pn: str | None,
        quantity: float,
        phantom_chain: tuple[str, ...],
        is_root: bool = False,
    ) -> str:
        mfg_pn = _map_mfg_pn(ebom_item.part_number, mfg_part_map)
        key = (parent_mfg_pn, ebom_item.part_number)
        category = (
            "assembly"
            if (is_root or _has_concrete_descendant(ebom_item.part_number))
            else "part"
        )

        existing = emitted_index.get(key)
        if existing is not None:
            existing.quantity += quantity
            for ph in phantom_chain:
                if ph not in existing.flattened_from:
                    existing.flattened_from.append(ph)
            return existing.mfg_part_number

        mbom_item = MBOMItem(
            mbom_item_id=_make_item_id(view_name, parent_mfg_pn, mfg_pn),
            mfg_part_number=mfg_pn,
            source_ebom_part_number=ebom_item.part_number,
            name=ebom_item.name,
            parent_mfg_part_number=parent_mfg_pn,
            quantity=quantity,
            origin="ebom",
            item_category=category,
            operation_code=None,
            flattened_from=list(phantom_chain),
            locked_by_mfg=False,
            notes="",
            make_or_buy=ebom_item.make_or_buy,
        )
        emitted_items.append(mbom_item)
        emitted_index[key] = mbom_item
        return mfg_pn

    def _walk_children(
        parent_ebom_pn: str,
        nearest_concrete_parent_mfg_pn: str,
        multiplier: float,
        phantom_chain: tuple[str, ...],
    ) -> None:
        for child in children_by_parent.get(parent_ebom_pn, ()):
            effective_qty = multiplier * child.quantity
            if child.is_phantom:
                if child.part_number not in seen_phantoms:
                    seen_phantoms.add(child.part_number)
                    flattened_phantoms.append(child.part_number)
                _walk_children(
                    parent_ebom_pn=child.part_number,
                    nearest_concrete_parent_mfg_pn=nearest_concrete_parent_mfg_pn,
                    multiplier=effective_qty,
                    phantom_chain=(*phantom_chain, child.part_number),
                )
            else:
                child_mfg_pn = _record_item(
                    ebom_item=child,
                    parent_mfg_pn=nearest_concrete_parent_mfg_pn,
                    quantity=effective_qty,
                    phantom_chain=phantom_chain,
                    is_root=False,
                )
                # Concrete sub-assemblies reset the phantom multiplier and chain for their own children
                _walk_children(
                    parent_ebom_pn=child.part_number,
                    nearest_concrete_parent_mfg_pn=child_mfg_pn,
                    multiplier=1.0,
                    phantom_chain=(),
                )

    root_mfg_pn = _record_item(
        ebom_item=root_item,
        parent_mfg_pn=None,
        quantity=root_item.quantity,
        phantom_chain=(),
        is_root=True,
    )
    _walk_children(
        parent_ebom_pn=root_item.part_number,
        nearest_concrete_parent_mfg_pn=root_mfg_pn,
        multiplier=1.0,
        phantom_chain=(),
    )

    view = MBOMView(
        view_id=f"MBOM-{root_mfg_pn}-{view_name}",
        root_part_number=root_mfg_pn,
        mfg_view_name=view_name,
        items=emitted_items,
        operations=[],
    )
    return view, flattened_phantoms


def _resolve_ebom_root(
    existing_mbom: MBOMView, updated_ebom_items: Sequence[EBOMItem]
) -> str:
    """Determine the EBOM root part number for re-flattening during sync."""
    for item in existing_mbom.items:
        if (
            item.origin == "ebom"
            and item.parent_mfg_part_number is None
            and item.source_ebom_part_number is not None
        ):
            return item.source_ebom_part_number
    for ebom_item in updated_ebom_items:
        if ebom_item.parent_part_number is None:
            return ebom_item.part_number
    return existing_mbom.root_part_number


def _clone_mbom_item(item: MBOMItem) -> MBOMItem:
    return MBOMItem(
        mbom_item_id=item.mbom_item_id,
        mfg_part_number=item.mfg_part_number,
        source_ebom_part_number=item.source_ebom_part_number,
        name=item.name,
        parent_mfg_part_number=item.parent_mfg_part_number,
        quantity=item.quantity,
        origin=item.origin,
        item_category=item.item_category,
        operation_code=item.operation_code,
        flattened_from=list(item.flattened_from),
        locked_by_mfg=item.locked_by_mfg,
        notes=item.notes,
        make_or_buy=item.make_or_buy,
    )


def sync_ebom_to_mbom(
    existing_mbom: MBOMView,
    updated_ebom_items: Sequence[EBOMItem],
    mfg_part_map: Mapping[str, str] | None = None,
) -> tuple[MBOMView, SyncDiffReport]:
    """Non-destructively re-sync an updated EBOM into an existing MBOMView.

    - Preserves all `origin == "manufacturing"` items untouched (including
      `locked_by_mfg`, `operation_code`, and `notes`).
    - Preserves existing `operation_code`, `notes`, `locked_by_mfg`, and custom
      `mfg_part_number` on retained EBOM items while updating `quantity`,
      `parent_mfg_part_number`, `flattened_from`, and `name`.
    - Adds newly introduced EBOM items and removes obsolete EBOM items.
    - Detects and records `orphaned_operation_links` if any existing operation
      referenced a removed EBOM item.
    """
    ebom_root_pn = _resolve_ebom_root(existing_mbom, updated_ebom_items)

    # Preserve custom mfg_part_number mappings from existing EBOM items; apply caller map for new items.
    effective_map: dict[str, str] = dict(mfg_part_map) if mfg_part_map else {}
    for item in existing_mbom.items:
        if (
            item.origin == "ebom"
            and item.source_ebom_part_number is not None
            and item.mfg_part_number != item.source_ebom_part_number
        ):
            effective_map[item.source_ebom_part_number] = item.mfg_part_number

    fresh_view, flattened_phantoms = flatten_ebom_to_mbom(
        updated_ebom_items,
        root_part_number=ebom_root_pn,
        view_name=existing_mbom.mfg_view_name,
        mfg_part_map=effective_map,
    )

    existing_ebom_items = [item for item in existing_mbom.items if item.origin == "ebom"]
    existing_mfg_items = [item for item in existing_mbom.items if item.origin == "manufacturing"]

    # Two-pass matching: (parent_mfg_part_number, source_ebom_part_number) first, then source_ebom_part_number.
    unmatched_existing_indices: set[int] = set(range(len(existing_ebom_items)))
    matched_existing_for_fresh: dict[int, int] = {}

    for fresh_idx, fresh_item in enumerate(fresh_view.items):
        for old_idx in sorted(unmatched_existing_indices):
            old_item = existing_ebom_items[old_idx]
            if (
                old_item.source_ebom_part_number == fresh_item.source_ebom_part_number
                and old_item.parent_mfg_part_number == fresh_item.parent_mfg_part_number
            ):
                matched_existing_for_fresh[fresh_idx] = old_idx
                unmatched_existing_indices.remove(old_idx)
                break

    for fresh_idx, fresh_item in enumerate(fresh_view.items):
        if fresh_idx in matched_existing_for_fresh:
            continue
        for old_idx in sorted(unmatched_existing_indices):
            old_item = existing_ebom_items[old_idx]
            if old_item.source_ebom_part_number == fresh_item.source_ebom_part_number:
                matched_existing_for_fresh[fresh_idx] = old_idx
                unmatched_existing_indices.remove(old_idx)
                break

    merged_items: list[MBOMItem] = []
    added_from_ebom: list[str] = []
    updated_from_ebom: list[str] = []
    removed_ebom_items: list[str] = []
    preserved_mfg_items: list[str] = []

    for fresh_idx, fresh_item in enumerate(fresh_view.items):
        old_idx = matched_existing_for_fresh.get(fresh_idx)
        if old_idx is None:
            merged_items.append(_clone_mbom_item(fresh_item))
            added_from_ebom.append(
                fresh_item.source_ebom_part_number or fresh_item.mfg_part_number
            )
            continue

        old_item = existing_ebom_items[old_idx]
        merged = MBOMItem(
            mbom_item_id=old_item.mbom_item_id,
            mfg_part_number=old_item.mfg_part_number,
            source_ebom_part_number=fresh_item.source_ebom_part_number,
            name=fresh_item.name,
            parent_mfg_part_number=fresh_item.parent_mfg_part_number,
            quantity=fresh_item.quantity,
            origin="ebom",
            item_category=fresh_item.item_category,
            operation_code=old_item.operation_code,
            flattened_from=list(fresh_item.flattened_from),
            locked_by_mfg=old_item.locked_by_mfg,
            notes=old_item.notes,
            make_or_buy=fresh_item.make_or_buy,
        )
        merged_items.append(merged)

        changed = (
            old_item.quantity != merged.quantity
            or old_item.parent_mfg_part_number != merged.parent_mfg_part_number
            or old_item.flattened_from != merged.flattened_from
            or old_item.name != merged.name
        )
        if changed:
            updated_from_ebom.append(
                merged.source_ebom_part_number or merged.mfg_part_number
            )

    # Strictly preserve all manufacturing-origin items untouched.
    for mfg_item in existing_mfg_items:
        merged_items.append(_clone_mbom_item(mfg_item))
        preserved_mfg_items.append(mfg_item.mfg_part_number)

    # Track removed EBOM items and detect orphaned operation references.
    removed_identifiers: set[str] = set()
    for old_idx in sorted(unmatched_existing_indices):
        removed = existing_ebom_items[old_idx]
        removed_ebom_items.append(
            removed.source_ebom_part_number or removed.mfg_part_number
        )
        removed_identifiers.add(removed.mfg_part_number)
        if removed.source_ebom_part_number is not None:
            removed_identifiers.add(removed.source_ebom_part_number)

    active_part_numbers: set[str] = {item.mfg_part_number for item in merged_items}
    orphaned_operation_links: list[str] = []
    synced_operations: list[RoutingOperation] = []

    for op in existing_mbom.operations:
        kept_consumed: list[str] = []
        for pn in op.consumed_part_numbers:
            if pn in removed_identifiers and pn not in active_part_numbers:
                orphaned_operation_links.append(f"{op.op_code}:{pn}")
            else:
                kept_consumed.append(pn)

        kept_fixtures: list[str] = []
        for pn in op.assigned_fixtures:
            if pn in removed_identifiers and pn not in active_part_numbers:
                orphaned_operation_links.append(f"{op.op_code}:{pn}")
            else:
                kept_fixtures.append(pn)

        synced_operations.append(
            RoutingOperation(
                op_code=op.op_code,
                op_name=op.op_name,
                work_center=op.work_center,
                sequence=op.sequence,
                consumed_part_numbers=kept_consumed,
                assigned_fixtures=kept_fixtures,
                estimated_minutes=op.estimated_minutes,
            )
        )

    synced_view = MBOMView(
        view_id=existing_mbom.view_id,
        root_part_number=fresh_view.root_part_number,
        mfg_view_name=existing_mbom.mfg_view_name,
        items=merged_items,
        operations=synced_operations,
    )
    diff = SyncDiffReport(
        added_from_ebom=added_from_ebom,
        updated_from_ebom=updated_from_ebom,
        removed_ebom_items=removed_ebom_items,
        flattened_phantoms=flattened_phantoms,
        preserved_mfg_items=preserved_mfg_items,
        orphaned_operation_links=orphaned_operation_links,
    )
    return synced_view, diff

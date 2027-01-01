"""Deterministic PLM BOM configuration state machine (no LLM involved).

Rules enforced here:

* Item / ItemRevision separation, revisions labelled ``<major_rev>.<minor_seq>``
  (``A.1`` ... ``Z.1`` -> ``AA.1``), sorted by the integer ``major_rank``.
* At most one In-Work revision per item; revisions are cut only from non-In-Work sources.
* Only In-Work parents may edit BOM edges, and the BOM must stay an acyclic graph.
* DRAWING_CHANGE revisions need a different non-empty blueprint SHA-256; METADATA_ONLY and
  BOM_ONLY revisions need a reason plus a deterministically verified effective change.
* Shared parts (where_used_count > 1) need an explicit ``notify_bump`` / ``fork_part`` strategy.
* 1:1 PIN snapshots the exactly resolved tree; releases are either single-point or PIN-driven.

The service flushes but never commits: the caller owns the transaction.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from opendatum.bom.enums import (
    AclLevel,
    BumpType,
    ChangeType,
    LifecycleState,
    RevisionRule,
    SharedPartStrategy,
)
from opendatum.bom.exceptions import (
    BomCycleError,
    InvalidStateTransitionError,
    ItemNotFoundError,
    NoEffectiveChangeError,
    PinNotFoundError,
    PinPrerequisiteError,
    PlmValidationError,
    RevisionNotFoundError,
    SharedPartProtectionError,
    UnchangedBlueprintError,
)
from opendatum.bom.models import (
    BomEdge,
    EcnRecord,
    Item,
    ItemRevision,
    PinLedger,
    Supplier,
)
from opendatum.bom.schemas import (
    RESTRICTED_PLACEHOLDER_NAME,
    BomTreeNode,
    DiffKind,
    PinDiffItem,
    PinDiffReport,
    ReleaseTreeResult,
    RevisionRef,
    WhereUsedParent,
    WhereUsedResult,
)

T = TypeVar("T")

DEFAULT_DATASET_DIR = Path(__file__).resolve().parents[3] / "examples" / "datasets"


class _Unset:
    """Sentinel distinguishing 'not provided' from an explicit ``None``."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET = _Unset()


def _pick(value: T | _Unset, default: T) -> T:
    return default if isinstance(value, _Unset) else value


# --------------------------------------------------------------------------- revision labels
def major_rank_of(major_rev: str) -> int:
    """Map ``A``..``Z``, ``AA``, ``AB``... to 1, 2, ... (bijective base-26)."""
    if not major_rev or not (major_rev.isascii() and major_rev.isalpha() and major_rev.isupper()):
        raise PlmValidationError(f"Invalid major revision {major_rev!r}; expected A-Z letters.")
    rank = 0
    for char in major_rev:
        rank = rank * 26 + (ord(char) - 64)
    return rank


def major_rev_of(rank: int) -> str:
    """Inverse of :func:`major_rank_of`."""
    if rank < 1:
        raise PlmValidationError(f"major_rank must be >= 1, got {rank}.")
    chars: list[str] = []
    while rank > 0:
        rank, remainder = divmod(rank - 1, 26)
        chars.append(chr(65 + remainder))
    return "".join(reversed(chars))


def next_major_rev(major_rev: str) -> str:
    """``A`` -> ``B``, ``Z`` -> ``AA``, ``AZ`` -> ``BA``."""
    return major_rev_of(major_rank_of(major_rev) + 1)


def _sort_key(rev: ItemRevision) -> tuple[int, int]:
    return (rev.major_rank, rev.minor_seq)


def _ref(rev: ItemRevision) -> RevisionRef:
    return RevisionRef(
        item_id=rev.item_id,
        major_rev=rev.major_rev,
        minor_seq=rev.minor_seq,
        lifecycle_state=rev.lifecycle_state,
    )


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "y"}


@dataclass
class RevisionBumpResult:
    """Outcome of :meth:`BomService.create_next_revision`."""

    revision: ItemRevision
    affected_parents: list[RevisionRef] = field(default_factory=list)
    strategy: SharedPartStrategy | None = None


class BomService:
    """PLM BOM configuration service bound to a SQLAlchemy session."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------ lookups
    def get_item(self, item_id: str) -> Item:
        item = self.session.get(Item, item_id)
        if item is None:
            raise ItemNotFoundError(f"Item {item_id!r} does not exist.")
        return item

    def list_revisions(self, item_id: str) -> list[ItemRevision]:
        self.get_item(item_id)
        return list(
            self.session.scalars(
                select(ItemRevision)
                .where(ItemRevision.item_id == item_id)
                .order_by(ItemRevision.major_rank, ItemRevision.minor_seq)
            )
        )

    def get_revision(self, item_id: str, major_rev: str, minor_seq: int) -> ItemRevision:
        rev = self.session.scalars(
            select(ItemRevision).where(
                ItemRevision.item_id == item_id,
                ItemRevision.major_rev == major_rev,
                ItemRevision.minor_seq == minor_seq,
            )
        ).one_or_none()
        if rev is None:
            raise RevisionNotFoundError(f"Revision {item_id} {major_rev}.{minor_seq} not found.")
        return rev

    def get_latest_revision(
        self, item_id: str, rule: RevisionRule = RevisionRule.LATEST_WORKING
    ) -> ItemRevision | None:
        """Resolve the floating revision of an item (None when no frozen revision exists)."""
        revisions = self.list_revisions(item_id)
        if rule == RevisionRule.LATEST_FROZEN:
            revisions = [r for r in revisions if r.lifecycle_state != LifecycleState.IN_WORK]
        return revisions[-1] if revisions else None

    # ------------------------------------------------------------------ authoring
    def create_item(
        self,
        item_id: str,
        name: str,
        *,
        category: str | None = None,
        supplier_id: str | None = None,
        acl_level: AclLevel = AclLevel.PUBLIC,
    ) -> Item:
        if not item_id.strip():
            raise PlmValidationError("item_id must not be empty.")
        if self.session.get(Item, item_id) is not None:
            raise PlmValidationError(f"Item {item_id!r} already exists.")
        item = Item(
            item_id=item_id,
            name=name,
            category=category,
            supplier_id=supplier_id,
            acl_level=acl_level,
        )
        self.session.add(item)
        self.session.flush()
        return item

    def create_initial_revision(
        self,
        item_id: str,
        *,
        description: str | None = None,
        unit_cost_usd: float | None = None,
        blueprint_sha256: str | None = None,
    ) -> ItemRevision:
        """Create ``A.1`` In-Work for an item that has no revision yet."""
        self.get_item(item_id)
        if self.list_revisions(item_id):
            raise PlmValidationError(f"Item {item_id!r} already has revisions.")
        rev = ItemRevision(
            item_id=item_id,
            major_rev="A",
            major_rank=1,
            minor_seq=1,
            lifecycle_state=LifecycleState.IN_WORK,
            description=description,
            unit_cost_usd=unit_cost_usd,
            blueprint_sha256=blueprint_sha256,
        )
        self.session.add(rev)
        self.session.flush()
        return rev

    def update_revision(
        self,
        item_id: str,
        major_rev: str,
        minor_seq: int,
        *,
        description: str | None | _Unset = UNSET,
        unit_cost_usd: float | None | _Unset = UNSET,
        blueprint_sha256: str | None | _Unset = UNSET,
    ) -> ItemRevision:
        """Edit attributes of an In-Work revision."""
        rev = self.get_revision(item_id, major_rev, minor_seq)
        self._require_in_work(rev, "edit attributes of")
        rev.description = _pick(description, rev.description)
        rev.unit_cost_usd = _pick(unit_cost_usd, rev.unit_cost_usd)
        rev.blueprint_sha256 = _pick(blueprint_sha256, rev.blueprint_sha256)
        self.session.flush()
        return rev

    # ------------------------------------------------------------------ BOM edges
    def add_bom_edge(
        self,
        parent_item_id: str,
        parent_major_rev: str,
        parent_minor_seq: int,
        child_item_id: str,
        find_no: int,
        qty: float = 1.0,
        unit: str = "EA",
        is_phantom: bool = False,
    ) -> BomEdge:
        parent = self.get_revision(parent_item_id, parent_major_rev, parent_minor_seq)
        self._require_in_work(parent, "add a BOM edge to")
        self.get_item(child_item_id)
        if qty <= 0:
            raise PlmValidationError(f"qty must be > 0, got {qty}.")
        if self._find_edge(parent.id, find_no) is not None:
            raise PlmValidationError(
                f"find_no {find_no} already used in {parent_item_id} {parent.label}."
            )
        self._assert_no_cycle(parent_item_id, child_item_id)
        edge = BomEdge(
            parent_rev_id=parent.id,
            child_item_id=child_item_id,
            find_no=find_no,
            qty=qty,
            unit=unit,
            is_phantom=is_phantom,
        )
        self.session.add(edge)
        self.session.flush()
        return edge

    def update_bom_edge(
        self,
        parent_item_id: str,
        parent_major_rev: str,
        parent_minor_seq: int,
        find_no: int,
        *,
        qty: float | None = None,
        unit: str | None = None,
        is_phantom: bool | None = None,
        child_item_id: str | None = None,
    ) -> BomEdge:
        parent = self.get_revision(parent_item_id, parent_major_rev, parent_minor_seq)
        self._require_in_work(parent, "edit a BOM edge of")
        edge = self._find_edge(parent.id, find_no)
        if edge is None:
            raise PlmValidationError(f"No edge with find_no {find_no} in {parent_item_id}.")
        if qty is not None:
            if qty <= 0:
                raise PlmValidationError(f"qty must be > 0, got {qty}.")
            edge.qty = qty
        if unit is not None:
            edge.unit = unit
        if is_phantom is not None:
            edge.is_phantom = is_phantom
        if child_item_id is not None and child_item_id != edge.child_item_id:
            self.get_item(child_item_id)
            self._assert_no_cycle(parent_item_id, child_item_id)
            edge.child_item_id = child_item_id
        self.session.flush()
        return edge

    def remove_bom_edge(
        self, parent_item_id: str, parent_major_rev: str, parent_minor_seq: int, find_no: int
    ) -> None:
        parent = self.get_revision(parent_item_id, parent_major_rev, parent_minor_seq)
        self._require_in_work(parent, "remove a BOM edge from")
        edge = self._find_edge(parent.id, find_no)
        if edge is None:
            raise PlmValidationError(f"No edge with find_no {find_no} in {parent_item_id}.")
        self.session.delete(edge)
        self.session.flush()
        self.session.expire(parent, ["edges"])

    def list_edges(self, parent_item_id: str, major_rev: str, minor_seq: int) -> list[BomEdge]:
        parent = self.get_revision(parent_item_id, major_rev, minor_seq)
        return list(
            self.session.scalars(
                select(BomEdge).where(BomEdge.parent_rev_id == parent.id).order_by(BomEdge.find_no)
            )
        )

    def _edges_of(self, parent_rev_id: int) -> list[BomEdge]:
        return list(
            self.session.scalars(
                select(BomEdge)
                .where(BomEdge.parent_rev_id == parent_rev_id)
                .order_by(BomEdge.find_no)
            )
        )

    def _find_edge(self, parent_rev_id: int, find_no: int) -> BomEdge | None:
        return self.session.scalars(
            select(BomEdge).where(
                BomEdge.parent_rev_id == parent_rev_id, BomEdge.find_no == find_no
            )
        ).one_or_none()

    def _require_in_work(self, rev: ItemRevision, action: str) -> None:
        if rev.lifecycle_state != LifecycleState.IN_WORK:
            raise InvalidStateTransitionError(
                f"Cannot {action} {rev.item_id} {rev.label}: state is "
                f"{rev.lifecycle_state.value!r}, only In-Work revisions are editable."
            )

    def _assert_no_cycle(self, parent_item_id: str, child_item_id: str) -> None:
        """DFS over the item-level graph (all revisions): reject edges that create a cycle."""
        if parent_item_id == child_item_id:
            raise BomCycleError([parent_item_id, child_item_id])
        adjacency: dict[str, set[str]] = {}
        rows = self.session.execute(
            select(ItemRevision.item_id, BomEdge.child_item_id)
            .join(BomEdge, BomEdge.parent_rev_id == ItemRevision.id)
            .distinct()
        ).all()
        for parent_id, child_id in rows:
            adjacency.setdefault(parent_id, set()).add(child_id)

        visited: set[str] = set()
        stack: list[tuple[str, list[str]]] = [(child_item_id, [parent_item_id, child_item_id])]
        while stack:
            node, path = stack.pop()
            if node == parent_item_id:
                raise BomCycleError(path)
            if node in visited:
                continue
            visited.add(node)
            for nxt in sorted(adjacency.get(node, ()), reverse=True):
                stack.append((nxt, [*path, nxt]))

    # ------------------------------------------------------------------ revision state machine
    def freeze_revision(
        self,
        item_id: str,
        major_rev: str,
        minor_seq: int,
        *,
        change_type: ChangeType | None = None,
        change_reason: str | None = None,
    ) -> ItemRevision:
        """In-Work -> Frozen after deterministic change verification."""
        rev = self.get_revision(item_id, major_rev, minor_seq)
        if rev.lifecycle_state != LifecycleState.IN_WORK:
            raise InvalidStateTransitionError(
                f"Cannot freeze {item_id} {rev.label}: state is {rev.lifecycle_state.value!r}."
            )
        effective_type = change_type or rev.change_type or ChangeType.DRAWING_CHANGE
        # Overriding the change type at freeze time requires an explicit, fresh reason.
        reason = (
            change_reason
            if change_reason is not None or change_type is not None
            else rev.change_reason
        )
        parent = (
            self.session.get(ItemRevision, rev.parent_revision_id)
            if rev.parent_revision_id is not None
            else None
        )
        self._verify_effective_change(rev, parent, effective_type, reason)
        rev.change_type = effective_type
        rev.change_reason = reason
        rev.lifecycle_state = LifecycleState.FROZEN
        self.session.flush()
        return rev

    @staticmethod
    def _require_reason(change_type: ChangeType, reason: str | None) -> None:
        if change_type != ChangeType.DRAWING_CHANGE and not (reason and reason.strip()):
            raise PlmValidationError(f"{change_type.value} requires a non-empty change_reason.")

    def _verify_effective_change(
        self,
        rev: ItemRevision,
        source: ItemRevision | None,
        change_type: ChangeType,
        reason: str | None,
    ) -> None:
        self._require_reason(change_type, reason)
        if source is None:  # initial revision: nothing to compare against
            return
        if change_type == ChangeType.DRAWING_CHANGE:
            new_hash, old_hash = rev.blueprint_sha256, source.blueprint_sha256
            if new_hash and old_hash and new_hash == old_hash:
                raise UnchangedBlueprintError(
                    f"{rev.item_id} {rev.label} is a DRAWING_CHANGE but blueprint_sha256 equals "
                    f"{source.label}; update the drawing or declare METADATA_ONLY / BOM_ONLY."
                )
        elif change_type == ChangeType.METADATA_ONLY:
            if (rev.description, rev.unit_cost_usd) == (source.description, source.unit_cost_usd):
                raise NoEffectiveChangeError(
                    f"{rev.item_id} {rev.label} declares METADATA_ONLY but attributes equal "
                    f"{source.label}."
                )
        elif self._edge_signature(rev.id) == self._edge_signature(source.id):
            raise NoEffectiveChangeError(
                f"{rev.item_id} {rev.label} declares BOM_ONLY but its BOM equals {source.label}."
            )

    def _edge_signature(self, rev_id: int) -> list[tuple[int, str, float, str, bool]]:
        edges = self.session.scalars(
            select(BomEdge).where(BomEdge.parent_rev_id == rev_id).order_by(BomEdge.find_no)
        )
        return [(e.find_no, e.child_item_id, e.qty, e.unit, e.is_phantom) for e in edges]

    def create_next_revision(
        self,
        item_id: str,
        *,
        source_major_rev: str | None = None,
        source_minor_seq: int | None = None,
        bump_type: BumpType = BumpType.MINOR,
        change_type: ChangeType = ChangeType.DRAWING_CHANGE,
        change_reason: str | None = None,
        blueprint_sha256: str | None | _Unset = UNSET,
        description: str | None | _Unset = UNSET,
        unit_cost_usd: float | None | _Unset = UNSET,
        strategy: SharedPartStrategy | None = None,
        new_item_id: str | None = None,
    ) -> RevisionBumpResult:
        """Cut a new In-Work revision from a non-In-Work source (out-edges are copied)."""
        self.get_item(item_id)
        revisions = self.list_revisions(item_id)
        if not revisions:
            raise RevisionNotFoundError(f"Item {item_id!r} has no revision to bump.")
        if (source_major_rev is None) != (source_minor_seq is None):
            raise PlmValidationError("Provide both source_major_rev and source_minor_seq or none.")

        in_work = [r for r in revisions if r.lifecycle_state == LifecycleState.IN_WORK]
        if source_major_rev is not None and source_minor_seq is not None:
            source = self.get_revision(item_id, source_major_rev, source_minor_seq)
        else:
            source = revisions[-1]
        if source.lifecycle_state == LifecycleState.IN_WORK:
            raise InvalidStateTransitionError(
                f"Cannot bump from {item_id} {source.label}: the source is still In-Work."
            )
        if in_work:
            raise InvalidStateTransitionError(
                f"Item {item_id!r} already has In-Work revision {in_work[0].label}; "
                "an item may have only one In-Work revision."
            )

        self._require_reason(change_type, change_reason)
        new_hash = _pick(blueprint_sha256, source.blueprint_sha256)
        if (
            change_type == ChangeType.DRAWING_CHANGE
            and not isinstance(blueprint_sha256, _Unset)
            and new_hash
            and new_hash == source.blueprint_sha256
        ):
            raise UnchangedBlueprintError(
                f"New blueprint_sha256 for {item_id} equals that of {source.label}."
            )

        parents = self._direct_parents(item_id)
        parent_ids = sorted(parent_rev.item_id for parent_rev, _ in parents)
        if len(parent_ids) > 1 and strategy is None:
            raise SharedPartProtectionError(item_id, parent_ids)

        description_value = _pick(description, source.description)
        cost_value = _pick(unit_cost_usd, source.unit_cost_usd)

        if strategy == SharedPartStrategy.FORK_PART:
            return self._fork_part(
                source,
                new_item_id,
                description=description_value,
                unit_cost_usd=cost_value,
                blueprint_sha256=new_hash,
                change_reason=change_reason,
            )

        if bump_type == BumpType.MAJOR:
            major_rank = max(r.major_rank for r in revisions) + 1
            minor_seq = 1
        else:
            major_rank = source.major_rank
            minor_seq = max(r.minor_seq for r in revisions if r.major_rank == major_rank) + 1
        new_rev = ItemRevision(
            item_id=item_id,
            major_rev=major_rev_of(major_rank),
            major_rank=major_rank,
            minor_seq=minor_seq,
            lifecycle_state=LifecycleState.IN_WORK,
            parent_revision_id=source.id,
            change_type=change_type,
            change_reason=change_reason,
            description=description_value,
            unit_cost_usd=cost_value,
            blueprint_sha256=new_hash,
        )
        self.session.add(new_rev)
        self.session.flush()
        self._copy_edges(source.id, new_rev.id)

        affected = [_ref(parent_rev) for parent_rev, _ in parents]
        return RevisionBumpResult(revision=new_rev, affected_parents=affected, strategy=strategy)

    def _fork_part(
        self,
        source: ItemRevision,
        new_item_id: str | None,
        *,
        description: str | None,
        unit_cost_usd: float | None,
        blueprint_sha256: str | None,
        change_reason: str | None,
    ) -> RevisionBumpResult:
        if not new_item_id or not new_item_id.strip():
            raise PlmValidationError("strategy 'fork_part' requires a new_item_id.")
        if new_item_id == source.item_id or self.session.get(Item, new_item_id) is not None:
            raise PlmValidationError(f"Item {new_item_id!r} already exists; choose a new item_id.")
        original = self.get_item(source.item_id)
        self.create_item(
            new_item_id,
            original.name,
            category=original.category,
            supplier_id=original.supplier_id,
            acl_level=original.acl_level,
        )
        forked = ItemRevision(
            item_id=new_item_id,
            major_rev="A",
            major_rank=1,
            minor_seq=1,
            lifecycle_state=LifecycleState.IN_WORK,
            parent_revision_id=None,
            change_reason=change_reason or f"Forked from {source.item_id} {source.label}",
            description=description,
            unit_cost_usd=unit_cost_usd,
            blueprint_sha256=blueprint_sha256,
        )
        self.session.add(forked)
        self.session.flush()
        self._copy_edges(source.id, forked.id)
        return RevisionBumpResult(
            revision=forked, affected_parents=[], strategy=SharedPartStrategy.FORK_PART
        )

    def _copy_edges(self, from_rev_id: int, to_rev_id: int) -> None:
        """Copy-on-Write of out-edges into the new revision."""
        for edge in self.session.scalars(
            select(BomEdge).where(BomEdge.parent_rev_id == from_rev_id).order_by(BomEdge.find_no)
        ).all():
            self.session.add(
                BomEdge(
                    parent_rev_id=to_rev_id,
                    child_item_id=edge.child_item_id,
                    find_no=edge.find_no,
                    qty=edge.qty,
                    unit=edge.unit,
                    is_phantom=edge.is_phantom,
                )
            )
        self.session.flush()

    # ------------------------------------------------------------------ where-used
    def _direct_parents(self, item_id: str) -> list[tuple[ItemRevision, BomEdge]]:
        """Per parent item: its latest revision that references ``item_id`` (and that edge)."""
        rows = self.session.execute(
            select(ItemRevision, BomEdge)
            .join(BomEdge, BomEdge.parent_rev_id == ItemRevision.id)
            .where(BomEdge.child_item_id == item_id)
            .order_by(ItemRevision.item_id, ItemRevision.major_rank, ItemRevision.minor_seq)
        ).all()
        latest: dict[str, tuple[ItemRevision, BomEdge]] = {}
        for rev, edge in rows:
            current = latest.get(rev.item_id)
            if current is None or current[0].id != rev.id:
                latest[rev.item_id] = (rev, edge)
        return [latest[key] for key in sorted(latest)]

    def get_where_used(self, item_id: str) -> WhereUsedResult:
        """Direct parents plus recursively reached ancestors and top-level products."""
        self.get_item(item_id)
        direct = self._direct_parents(item_id)
        ancestors: set[str] = set()
        top_level: set[str] = set()
        queue = [rev.item_id for rev, _ in direct]
        while queue:
            current = queue.pop()
            if current in ancestors:
                continue
            ancestors.add(current)
            parents = self._direct_parents(current)
            if not parents:
                top_level.add(current)
            queue.extend(rev.item_id for rev, _ in parents)
        return WhereUsedResult(
            item_id=item_id,
            where_used_count=len(direct),
            direct_parents=[
                WhereUsedParent(
                    item_id=rev.item_id,
                    major_rev=rev.major_rev,
                    minor_seq=rev.minor_seq,
                    lifecycle_state=rev.lifecycle_state,
                    find_no=edge.find_no,
                    qty=edge.qty,
                )
                for rev, edge in direct
            ],
            ancestor_item_ids=sorted(ancestors),
            top_level_products=sorted(top_level),
        )

    # ------------------------------------------------------------------ BOM export
    def export_bom_tree(
        self,
        root_item_id: str,
        revision_rule: RevisionRule = RevisionRule.LATEST_WORKING,
        viewer_clearance: AclLevel = AclLevel.PUBLIC,
        *,
        root_major_rev: str | None = None,
        root_minor_seq: int | None = None,
    ) -> BomTreeNode:
        """Resolve the floating BOM with ACL ghost nodes and unresolved markers."""
        item = self.get_item(root_item_id)
        if root_major_rev is not None and root_minor_seq is not None:
            root_rev: ItemRevision | None = self.get_revision(
                root_item_id, root_major_rev, root_minor_seq
            )
        else:
            root_rev = self.get_latest_revision(root_item_id, revision_rule)
        return self._build_node(
            item, root_rev, None, revision_rule, viewer_clearance, [root_item_id]
        )

    def _build_node(
        self,
        item: Item,
        rev: ItemRevision | None,
        edge: BomEdge | None,
        rule: RevisionRule,
        clearance: AclLevel,
        path: list[str],
    ) -> BomTreeNode:
        link: dict[str, Any] = {}
        if edge is not None:
            link = {
                "find_no": edge.find_no,
                "qty": edge.qty,
                "unit": edge.unit,
                "is_phantom": edge.is_phantom,
            }
        is_unresolved = rev is None
        if item.acl_level == AclLevel.RESTRICTED and clearance == AclLevel.PUBLIC:
            return BomTreeNode(
                item_id=item.item_id,
                name=RESTRICTED_PLACEHOLDER_NAME,
                major_rev=rev.major_rev if rev else None,
                minor_seq=rev.minor_seq if rev else None,
                lifecycle_state=rev.lifecycle_state if rev else None,
                acl_level=item.acl_level,
                unit_cost_usd=None,
                blueprint_sha256=None,
                is_ghost=True,
                is_unresolved=is_unresolved,
                children=[],
                **link,
            )
        if rev is None:
            return BomTreeNode(
                item_id=item.item_id,
                name=item.name,
                category=item.category,
                acl_level=item.acl_level,
                is_unresolved=True,
                **link,
            )

        children: list[BomTreeNode] = []
        for child_edge in self._edges_of(rev.id):
            child_item = self.get_item(child_edge.child_item_id)
            if child_item.item_id in path:
                raise BomCycleError([*path, child_item.item_id])
            child_rev = self.get_latest_revision(child_item.item_id, rule)
            children.append(
                self._build_node(
                    child_item, child_rev, child_edge, rule, clearance, [*path, child_item.item_id]
                )
            )
        return BomTreeNode(
            item_id=item.item_id,
            name=item.name,
            category=item.category,
            major_rev=rev.major_rev,
            minor_seq=rev.minor_seq,
            lifecycle_state=rev.lifecycle_state,
            acl_level=item.acl_level,
            unit_cost_usd=rev.unit_cost_usd,
            blueprint_sha256=rev.blueprint_sha256,
            children=children,
            **link,
        )

    # ------------------------------------------------------------------ 1:1 PIN
    def pin_configuration(
        self,
        root_item_id: str,
        revision_rule: RevisionRule = RevisionRule.LATEST_FROZEN,
        *,
        actor: str = "system",
        reason: str | None = None,
    ) -> PinLedger:
        """Snapshot the exact resolved tree to the PIN ledger; only the root becomes Pinned."""
        tree = self.export_bom_tree(root_item_id, revision_rule, AclLevel.RESTRICTED)
        offenders = [
            f"{node.item_id} (unresolved: no frozen revision)"
            if node.is_unresolved
            else f"{node.item_id} {node.revision_label} is In-Work"
            for node in tree.walk()
            if node.is_unresolved or node.lifecycle_state == LifecycleState.IN_WORK
        ]
        if offenders:
            raise PinPrerequisiteError(offenders)

        assert tree.major_rev is not None and tree.minor_seq is not None
        root_rev = self.get_revision(root_item_id, tree.major_rev, tree.minor_seq)
        if root_rev.lifecycle_state not in (LifecycleState.FROZEN, LifecycleState.PINNED):
            raise InvalidStateTransitionError(
                f"Cannot pin {root_item_id} {root_rev.label}: state is "
                f"{root_rev.lifecycle_state.value!r}, expected Frozen."
            )

        snapshot_json = _canonical_json(self._snapshot_node(tree))
        previous = self.session.scalars(
            select(PinLedger)
            .where(PinLedger.root_rev_id == root_rev.id)
            .order_by(PinLedger.id.desc())
        ).first()
        sequence = (
            self.session.scalar(
                select(func.count()).select_from(PinLedger).where(
                    PinLedger.root_rev_id == root_rev.id
                )
            )
            or 0
        ) + 1
        pin = PinLedger(
            pin_code=f"PIN-{root_item_id}-{root_rev.label}-{sequence:03d}",
            root_rev_id=root_rev.id,
            revision_rule=revision_rule,
            parent_pin_id=previous.id if previous else None,
            snapshot_hash=hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest(),
            snapshot_json=snapshot_json,
            actor=actor,
            reason=reason,
        )
        self.session.add(pin)
        root_rev.lifecycle_state = LifecycleState.PINNED
        self.session.flush()
        return pin

    def _snapshot_node(self, node: BomTreeNode) -> dict[str, Any]:
        return {
            "item_id": node.item_id,
            "major_rev": node.major_rev,
            "minor_seq": node.minor_seq,
            "blueprint_sha256": node.blueprint_sha256,
            "find_no": node.find_no,
            "qty": node.qty,
            "unit": node.unit,
            "is_phantom": node.is_phantom,
            "children": [self._snapshot_node(child) for child in node.children],
        }

    def get_pin(self, pin_code: str) -> PinLedger:
        pin = self.session.scalars(
            select(PinLedger).where(PinLedger.pin_code == pin_code)
        ).one_or_none()
        if pin is None:
            raise PinNotFoundError(f"PIN {pin_code!r} not found.")
        return pin

    # ------------------------------------------------------------------ releases
    def release_single(self, item_id: str, major_rev: str, minor_seq: int) -> ItemRevision:
        """Single-point release: Frozen -> Released, never cascades."""
        rev = self.get_revision(item_id, major_rev, minor_seq)
        if rev.lifecycle_state != LifecycleState.FROZEN:
            raise InvalidStateTransitionError(
                f"Cannot release {item_id} {rev.label}: state is "
                f"{rev.lifecycle_state.value!r}, only Frozen -> Released is allowed."
            )
        rev.lifecycle_state = LifecycleState.RELEASED
        self.session.flush()
        return rev

    def release_tree(self, pin_code: str, max_depth: int | None = None) -> ReleaseTreeResult:
        """PIN-driven cascade to Tree Released for depths 0..max_depth (idempotent)."""
        if max_depth is not None and max_depth < 0:
            raise PlmValidationError("max_depth must be >= 0.")
        pin = self.get_pin(pin_code)
        snapshot = json.loads(pin.snapshot_json)

        depth_by_rev: dict[tuple[str, str, int], int] = {}

        def visit(node: dict[str, Any], depth: int) -> None:
            key = (node["item_id"], node["major_rev"], node["minor_seq"])
            depth_by_rev[key] = min(depth, depth_by_rev.get(key, depth))
            for child in node["children"]:
                visit(child, depth + 1)

        visit(snapshot, 0)
        ordered = sorted(depth_by_rev.items(), key=lambda kv: (kv[1], kv[0]))
        targets = [
            (self.get_revision(*key), depth)
            for key, depth in ordered
            if max_depth is None or depth <= max_depth
        ]

        root_rev = self.session.get(ItemRevision, pin.root_rev_id)
        assert root_rev is not None
        if root_rev.lifecycle_state not in (LifecycleState.PINNED, LifecycleState.TREE_RELEASED):
            raise InvalidStateTransitionError(
                f"Cannot release tree of {pin_code}: root {root_rev.item_id} {root_rev.label} "
                f"is {root_rev.lifecycle_state.value!r}, expected 1:1 PIN Pinned."
            )
        for rev, _ in targets:  # validate everything before mutating anything
            if rev.lifecycle_state == LifecycleState.IN_WORK:
                raise InvalidStateTransitionError(
                    f"Cannot tree-release {rev.item_id} {rev.label}: revision is In-Work."
                )

        released: list[RevisionRef] = []
        skipped: list[RevisionRef] = []
        for rev, _ in targets:
            if rev.lifecycle_state in (LifecycleState.RELEASED, LifecycleState.TREE_RELEASED):
                skipped.append(_ref(rev))
                continue
            rev.lifecycle_state = LifecycleState.TREE_RELEASED
            released.append(_ref(rev))
        self.session.flush()
        return ReleaseTreeResult(
            pin_code=pin_code, max_depth=max_depth, released=released, skipped=skipped
        )

    # ------------------------------------------------------------------ PIN diff
    @staticmethod
    def _flatten_snapshot(
        snapshot: dict[str, Any],
    ) -> tuple[dict[str, tuple[str, int, str | None]], dict[tuple[str, str], float]]:
        nodes: dict[str, tuple[str, int, str | None]] = {}
        edges: dict[tuple[str, str], float] = {}

        def visit(node: dict[str, Any], parent_id: str | None) -> None:
            nodes.setdefault(
                node["item_id"], (node["major_rev"], node["minor_seq"], node["blueprint_sha256"])
            )
            if parent_id is not None:
                key = (parent_id, node["item_id"])
                edges[key] = edges.get(key, 0.0) + float(node["qty"])
            for child in node["children"]:
                visit(child, node["item_id"])

        visit(snapshot, None)
        return nodes, edges

    def diff_pins(self, pin_a: str, pin_b: str) -> PinDiffReport:
        """Compare two PIN snapshots (A = baseline, B = candidate)."""
        ledger_a, ledger_b = self.get_pin(pin_a), self.get_pin(pin_b)
        snap_a, snap_b = json.loads(ledger_a.snapshot_json), json.loads(ledger_b.snapshot_json)
        nodes_a, edges_a = self._flatten_snapshot(snap_a)
        nodes_b, edges_b = self._flatten_snapshot(snap_b)

        def first_parent(edges: dict[tuple[str, str], float], item: str) -> str | None:
            parents = sorted(parent for parent, child in edges if child == item)
            return parents[0] if parents else None

        def label(entry: tuple[str, int, str | None]) -> str:
            return f"{entry[0]}.{entry[1]}"

        items: list[PinDiffItem] = []
        for item in sorted(set(nodes_b) - set(nodes_a)):
            major, minor, digest = nodes_b[item]
            items.append(
                PinDiffItem(
                    kind="added",
                    item_id=item,
                    parent_item_id=first_parent(edges_b, item),
                    after_rev=f"{major}.{minor}",
                    after_blueprint_sha256=digest,
                )
            )
        for item in sorted(set(nodes_a) - set(nodes_b)):
            major, minor, digest = nodes_a[item]
            items.append(
                PinDiffItem(
                    kind="removed",
                    item_id=item,
                    parent_item_id=first_parent(edges_a, item),
                    before_rev=f"{major}.{minor}",
                    before_blueprint_sha256=digest,
                )
            )
        common = sorted(set(nodes_a) & set(nodes_b))
        kinds: tuple[DiffKind, ...] = ("revision_changed", "blueprint_changed")
        for kind in kinds:
            for item in common:
                before, after = nodes_a[item], nodes_b[item]
                changed = (
                    before[:2] != after[:2] if kind == "revision_changed" else before[2] != after[2]
                )
                if changed:
                    items.append(
                        PinDiffItem(
                            kind=kind,
                            item_id=item,
                            before_rev=label(before),
                            after_rev=label(after),
                            before_blueprint_sha256=before[2],
                            after_blueprint_sha256=after[2],
                        )
                    )
        for parent_id, child_id in sorted(set(edges_a) & set(edges_b)):
            qty_before, qty_after = edges_a[(parent_id, child_id)], edges_b[(parent_id, child_id)]
            if qty_before != qty_after:
                items.append(
                    PinDiffItem(
                        kind="qty_changed",
                        item_id=child_id,
                        parent_item_id=parent_id,
                        before_qty=qty_before,
                        after_qty=qty_after,
                    )
                )
        return PinDiffReport(
            pin_a=pin_a,
            pin_b=pin_b,
            root_item_a=snap_a["item_id"],
            root_item_b=snap_b["item_id"],
            snapshot_hash_a=ledger_a.snapshot_hash,
            snapshot_hash_b=ledger_b.snapshot_hash,
            identical=ledger_a.snapshot_hash == ledger_b.snapshot_hash,
            items=items,
        )

    # ------------------------------------------------------------------ demo dataset import
    def import_demo_dataset(self, dataset_dir: Path | None = None) -> dict[str, int]:
        """Idempotently load the demo dataset; returns the number of rows created per table."""
        base = dataset_dir or DEFAULT_DATASET_DIR
        created = dict.fromkeys(
            ("suppliers", "items", "item_revisions", "bom_edges", "ecn_records"), 0
        )

        for row in _read_json(base / "suppliers.json"):
            if self.session.get(Supplier, row["supplier_id"]) is None:
                self.session.add(Supplier(**row))
                created["suppliers"] += 1
        self.session.flush()

        for row in _read_json(base / "items.json"):
            if self.session.get(Item, row["item_id"]) is None:
                self.session.add(
                    Item(
                        item_id=row["item_id"],
                        name=row["name"],
                        category=row.get("category"),
                        supplier_id=row.get("supplier_id"),
                        acl_level=AclLevel(row["acl_level"]),
                    )
                )
                created["items"] += 1
        self.session.flush()

        revision_rows = sorted(
            _read_json(base / "item_revisions.json"),
            key=lambda r: (r["item_id"], major_rank_of(r["major_rev"]), r["minor_seq"]),
        )
        for row in revision_rows:
            exists = self.session.scalars(
                select(ItemRevision.id).where(
                    ItemRevision.item_id == row["item_id"],
                    ItemRevision.major_rev == row["major_rev"],
                    ItemRevision.minor_seq == row["minor_seq"],
                )
            ).first()
            if exists is not None:
                continue
            parent_id: int | None = None
            if row.get("parent_major_rev") is not None:
                parent_id = self.get_revision(
                    row["item_id"], row["parent_major_rev"], row["parent_minor_seq"]
                ).id
            self.session.add(
                ItemRevision(
                    item_id=row["item_id"],
                    major_rev=row["major_rev"],
                    major_rank=major_rank_of(row["major_rev"]),
                    minor_seq=row["minor_seq"],
                    lifecycle_state=LifecycleState(row["lifecycle_state"]),
                    parent_revision_id=parent_id,
                    change_type=ChangeType(row["change_type"]) if row.get("change_type") else None,
                    change_reason=row.get("change_reason"),
                    description=row.get("description"),
                    unit_cost_usd=row.get("unit_cost_usd"),
                    blueprint_sha256=row.get("blueprint_sha256"),
                )
            )
            self.session.flush()
            created["item_revisions"] += 1

        with (base / "bom_edges.csv").open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                parent = self.get_revision(
                    row["parent_item_id"], row["parent_major_rev"], int(row["parent_minor_seq"])
                )
                find_no = int(row["find_no"])
                if self._find_edge(parent.id, find_no) is not None:
                    continue
                self.get_item(row["child_item_id"])
                self.session.add(
                    BomEdge(
                        parent_rev_id=parent.id,
                        child_item_id=row["child_item_id"],
                        find_no=find_no,
                        qty=float(row["qty"]),
                        unit=row["unit"],
                        is_phantom=_parse_bool(row["is_phantom"]),
                    )
                )
                self.session.flush()
                created["bom_edges"] += 1

        for row in _read_json(base / "ecn_history.json"):
            exists_ecn = self.session.scalars(
                select(EcnRecord.id).where(EcnRecord.ecn_id == row["ecn_id"])
            ).first()
            if exists_ecn is not None:
                continue
            self.session.add(
                EcnRecord(
                    ecn_id=row["ecn_id"],
                    ecn_date=date.fromisoformat(row["date"]),
                    title=row["title"],
                    target_item_id=row["target_item_id"],
                    from_rev=row.get("from_rev"),
                    to_rev=row.get("to_rev"),
                    status=row["status"],
                    reason=row.get("reason"),
                    unit_cost_delta_usd=row.get("unit_cost_delta_usd"),
                    affected_top_assemblies=list(row.get("affected_top_assemblies", [])),
                    disposition=row.get("disposition"),
                )
            )
            created["ecn_records"] += 1
        self.session.flush()
        return created


def _read_json(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise PlmValidationError(f"{path.name} must contain a JSON array.")
    return [dict(entry) for entry in data]

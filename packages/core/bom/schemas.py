"""Pydantic 2.x data contracts returned by the PLM BOM service."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from opendatum.bom.enums import AclLevel, LifecycleState

RESTRICTED_PLACEHOLDER_NAME = "[RESTRICTED SUB-ASSEMBLY]"


class RevisionRef(BaseModel):
    """Lightweight pointer to an exact revision."""

    model_config = ConfigDict(frozen=True)

    item_id: str
    major_rev: str
    minor_seq: int
    lifecycle_state: LifecycleState

    @property
    def label(self) -> str:
        return f"{self.major_rev}.{self.minor_seq}"


class BomTreeNode(BaseModel):
    """One resolved node of an exported BOM tree."""

    item_id: str
    name: str
    category: str | None = None
    major_rev: str | None = None
    minor_seq: int | None = None
    lifecycle_state: LifecycleState | None = None
    acl_level: AclLevel = AclLevel.PUBLIC
    unit_cost_usd: float | None = None
    blueprint_sha256: str | None = None
    find_no: int | None = None
    qty: float = 1.0
    unit: str = "EA"
    is_phantom: bool = False
    is_ghost: bool = False
    is_unresolved: bool = False
    children: list[BomTreeNode] = Field(default_factory=list)

    @property
    def revision_label(self) -> str | None:
        if self.major_rev is None or self.minor_seq is None:
            return None
        return f"{self.major_rev}.{self.minor_seq}"

    def walk(self) -> list[BomTreeNode]:
        """Pre-order flattening of this node and all descendants."""
        nodes: list[BomTreeNode] = [self]
        for child in self.children:
            nodes.extend(child.walk())
        return nodes


BomTreeNode.model_rebuild()


class WhereUsedParent(BaseModel):
    """Direct parent that references an item."""

    item_id: str
    major_rev: str
    minor_seq: int
    lifecycle_state: LifecycleState
    find_no: int
    qty: float


class WhereUsedResult(BaseModel):
    """Recursive where-used analysis of an item."""

    item_id: str
    where_used_count: int
    direct_parents: list[WhereUsedParent]
    ancestor_item_ids: list[str]
    top_level_products: list[str]


DiffKind = Literal["added", "removed", "revision_changed", "qty_changed", "blueprint_changed"]


class PinDiffItem(BaseModel):
    """One difference between two PIN snapshots."""

    kind: DiffKind
    item_id: str
    parent_item_id: str | None = None
    before_rev: str | None = None
    after_rev: str | None = None
    before_qty: float | None = None
    after_qty: float | None = None
    before_blueprint_sha256: str | None = None
    after_blueprint_sha256: str | None = None


class PinDiffReport(BaseModel):
    """Precise comparison of two PIN snapshots."""

    pin_a: str
    pin_b: str
    root_item_a: str
    root_item_b: str
    snapshot_hash_a: str
    snapshot_hash_b: str
    identical: bool
    items: list[PinDiffItem]

    def of_kind(self, kind: DiffKind) -> list[PinDiffItem]:
        return [item for item in self.items if item.kind == kind]


class ReleaseTreeResult(BaseModel):
    """Outcome of a PIN-based tree release."""

    pin_code: str
    max_depth: int | None
    released: list[RevisionRef]
    skipped: list[RevisionRef]

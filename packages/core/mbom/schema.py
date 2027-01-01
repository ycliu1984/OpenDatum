"""Data structures for EBOM-to-MBOM transformation, synchronization, and routing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

MBOMOrigin = Literal["ebom", "manufacturing"]
ItemCategory = Literal["part", "assembly", "fixture", "tooling", "consumable"]

VALID_ORIGINS: frozenset[str] = frozenset({"ebom", "manufacturing"})
VALID_ITEM_CATEGORIES: frozenset[str] = frozenset(
    {"part", "assembly", "fixture", "tooling", "consumable"}
)


@dataclass(slots=True)
class EBOMItem:
    """Single engineering BOM node in an input EBOM hierarchy."""

    part_number: str
    name: str
    parent_part_number: str | None = None
    quantity: float = 1.0
    is_phantom: bool = False
    rev: str = "A"
    unit: str = "EA"
    make_or_buy: str = "buy"

    def __post_init__(self) -> None:
        if self.quantity < 0:
            raise ValueError(f"EBOMItem quantity must be non-negative, got {self.quantity}")


@dataclass(slots=True)
class MBOMItem:
    """Single manufacturing BOM node belonging to an MBOMView."""

    mbom_item_id: str
    mfg_part_number: str
    source_ebom_part_number: str | None
    name: str
    parent_mfg_part_number: str | None
    quantity: float
    origin: str
    item_category: str
    operation_code: str | None = None
    flattened_from: list[str] = field(default_factory=list)
    locked_by_mfg: bool = False
    notes: str = ""
    make_or_buy: str = "buy"

    def __post_init__(self) -> None:
        if self.origin not in VALID_ORIGINS:
            raise ValueError(
                f"Invalid origin {self.origin!r}; expected one of {sorted(VALID_ORIGINS)}"
            )
        if self.item_category not in VALID_ITEM_CATEGORIES:
            raise ValueError(
                f"Invalid item_category {self.item_category!r}; expected one of "
                f"{sorted(VALID_ITEM_CATEGORIES)}"
            )
        if self.quantity < 0:
            raise ValueError(f"MBOMItem quantity must be non-negative, got {self.quantity}")


@dataclass(slots=True)
class RoutingOperation:
    """Manufacturing routing step referencing consumed parts and assigned fixtures."""

    op_code: str
    op_name: str
    work_center: str
    sequence: int
    consumed_part_numbers: list[str] = field(default_factory=list)
    assigned_fixtures: list[str] = field(default_factory=list)
    estimated_minutes: float = 0.0


@dataclass(slots=True)
class MBOMView:
    """Complete manufacturing BOM view with items and routing operations."""

    view_id: str
    root_part_number: str
    mfg_view_name: str = "MBOM-DEFAULT"
    items: list[MBOMItem] = field(default_factory=list)
    operations: list[RoutingOperation] = field(default_factory=list)


@dataclass(slots=True)
class SyncDiffReport:
    """Structured diff report produced by non-destructive EBOM-to-MBOM re-sync."""

    added_from_ebom: list[str] = field(default_factory=list)
    updated_from_ebom: list[str] = field(default_factory=list)
    removed_ebom_items: list[str] = field(default_factory=list)
    flattened_phantoms: list[str] = field(default_factory=list)
    preserved_mfg_items: list[str] = field(default_factory=list)
    orphaned_operation_links: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ProcessPlan:
    """Alternative manufacturing process plan / routing for an MBOM part."""

    plan_id: str
    mbom_part_number: str
    plan_name: str
    config_tags: list[str]
    priority: int
    is_active: bool = True
    operations: list[RoutingOperation] = field(default_factory=list)
    notes: str = ""


@dataclass(slots=True)
class RoutingCandidate:
    """Evaluated candidate process plan for a work order dispatch decision."""

    plan_id: str
    plan_name: str
    priority: int
    matched_tags: list[str]
    missing_required_tags: list[str]
    match_score: float
    eligible: bool
    reason: str


@dataclass(slots=True)
class DispatchRoutingDecision:
    """Dispatch routing recommendation and optional manual override audit record."""

    work_order_id: str
    mbom_part_number: str
    requested_tags: list[str]
    selected_plan_id: str
    recommended_plan_id: str
    is_manual_override: bool
    override_reason: str = ""
    override_by: str | None = None
    candidates: list[RoutingCandidate] = field(default_factory=list)

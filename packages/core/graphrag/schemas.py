"""Pydantic v2 contracts for deterministic multi-level ECN impact analysis."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from opendatum.bom.enums import AclLevel, LifecycleState, RevisionRule


class ImpactPath(BaseModel):
    """One upward Where-Used propagation path from the target item to an ancestor."""

    node_ids: list[str]
    display_names: list[str]
    edge_qtys: list[float]
    cumulative_qty: float
    has_restricted_node: bool = False


class ImpactTreeEdge(BaseModel):
    """One directed upward edge in the multi-level Where-Used impact graph."""

    child_item_id: str
    parent_item_id: str
    parent_name: str
    parent_revision: str | None = None
    find_no: int
    qty: float
    unit: str = "EA"
    parent_is_ghost: bool = False


class ImpactedNode(BaseModel):
    """An impacted parent or top-level product reached by multi-level Where-Used."""

    item_id: str
    name: str
    category: str | None = None
    revision_label: str | None = None
    lifecycle_state: LifecycleState | None = None
    acl_level: AclLevel = AclLevel.PUBLIC
    is_ghost: bool = False
    is_top_level: bool = False
    depth: int
    cumulative_qty: float
    unit_cost_usd: float | None = None
    target_extended_cost_usd: float | None = None
    total_bom_cost_usd: float | None = None
    cost_complete: bool = True
    cost_delta_usd: float | None = None
    restricted_descendants: list[str] = Field(default_factory=list)
    paths: list[ImpactPath] = Field(default_factory=list)


class SupplierRiskFlag(BaseModel):
    """Supply-chain risk marker (single-source and/or long lead time)."""

    item_id: str
    item_name: str
    supplier_id: str
    supplier_name: str
    region: str | None = None
    lead_time_days: int | None = None
    moq: int | None = None
    risk_tier: str | None = None
    is_single_source: bool = False
    is_long_lead_time: bool = False
    risk_tags: list[str] = Field(default_factory=list)
    severity: Literal["high", "medium", "low"] = "medium"
    message: str


class RelatedEcnSummary(BaseModel):
    """Read-only summary of historical or open ECNs touching the impacted graph."""

    ecn_id: str
    title: str
    target_item_id: str
    from_rev: str | None = None
    to_rev: str | None = None
    status: str
    unit_cost_delta_usd: float | None = None


class EcnImpactReport(BaseModel):
    """Deterministic multi-level ECN impact, cost rollup, risk, and ACL report."""

    report_version: str = "1"
    target_item_id: str
    target_name: str
    target_revision: str | None = None
    target_lifecycle_state: LifecycleState | None = None
    target_acl_level: AclLevel
    target_is_ghost: bool = False
    target_unit_cost_usd: float | None = None
    viewer_role: str
    viewer_clearance: AclLevel
    revision_rule: RevisionRule
    unit_cost_delta_usd: float | None = None
    where_used_count: int
    impacted_parents: list[ImpactedNode] = Field(default_factory=list)
    top_level_products: list[ImpactedNode] = Field(default_factory=list)
    total_target_qty_across_top_products: float = 0.0
    total_target_extended_cost_usd: float | None = None
    total_impacted_bom_cost_usd: float | None = None
    total_cost_delta_usd: float | None = None
    cost_complete: bool = True
    cost_incomplete_reasons: list[str] = Field(default_factory=list)
    restricted_nodes_masked: list[str] = Field(default_factory=list)
    supplier_risks: list[SupplierRiskFlag] = Field(default_factory=list)
    related_ecns: list[RelatedEcnSummary] = Field(default_factory=list)
    impact_tree_edges: list[ImpactTreeEdge] = Field(default_factory=list)

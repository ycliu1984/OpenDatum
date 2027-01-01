"""Deterministic EBOM-to-MBOM transformation, non-destructive re-sync, and routing drafter."""

from .report import render_mbom_sync_report_html
from .routing import draft_routing_and_op_bom
from .schema import (
    VALID_ITEM_CATEGORIES,
    VALID_ORIGINS,
    DispatchRoutingDecision,
    EBOMItem,
    ItemCategory,
    MBOMItem,
    MBOMOrigin,
    MBOMView,
    ProcessPlan,
    RoutingCandidate,
    RoutingOperation,
    SyncDiffReport,
)
from .selector import recommend_process_plans, switch_to_backup_plan
from .transformer import flatten_ebom_to_mbom, sync_ebom_to_mbom

__all__ = [
    "DispatchRoutingDecision",
    "EBOMItem",
    "ItemCategory",
    "MBOMItem",
    "MBOMOrigin",
    "MBOMView",
    "ProcessPlan",
    "RoutingCandidate",
    "RoutingOperation",
    "SyncDiffReport",
    "VALID_ITEM_CATEGORIES",
    "VALID_ORIGINS",
    "draft_routing_and_op_bom",
    "flatten_ebom_to_mbom",
    "recommend_process_plans",
    "render_mbom_sync_report_html",
    "switch_to_backup_plan",
    "sync_ebom_to_mbom",
]

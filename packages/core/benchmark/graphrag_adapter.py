"""Strictly read-only OpenDatum GraphRAG benchmark adapter.

Delegates exclusively to the deterministic read-only PLM engines in ``packages/core/bom/``
and ``packages/core/graphrag/`` without ever mutating the database.
"""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy.orm import Session

from opendatum.benchmark.schemas import GoldenQuestion, SolverAnswer
from opendatum.bom.enums import AclLevel, ChangeType, LifecycleState, RevisionRule
from opendatum.bom.models import ItemRevision
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME
from opendatum.bom.service import BomService
from opendatum.graphrag.impact import EcnImpactAnalyzer


class GraphRagSolver:
    """Read-only deterministic GraphRAG solver backed by BomService & EcnImpactAnalyzer."""

    system_name = "OpenDatum GraphRAG"

    def __init__(self, session: Session) -> None:
        self.session = session
        self._bom = BomService(session)

    def answer(self, question: GoldenQuestion) -> SolverAnswer:
        """Execute a deterministic read-only query against the PLM graph."""
        t0 = time.perf_counter()
        spec = question.query_spec
        rule = RevisionRule(spec.revision_rule)
        task = spec.task_type
        structured: dict[str, Any]
        answer_text: str

        if task == "where_used":
            wu = self._bom.get_where_used(spec.item_id)
            direct = sorted(p.item_id for p in wu.direct_parents)
            structured = {
                "where_used_count": wu.where_used_count,
                "direct_parents": direct,
                "all_ancestors": sorted(wu.ancestor_item_ids),
                "top_level_products": sorted(wu.top_level_products),
            }
            answer_text = (
                f"GraphRAG Where-Used for {spec.item_id}: "
                f"direct_parents={direct}, top_level={structured['top_level_products']}."
            )

        elif task == "cost_qty_rollup":
            analyzer = EcnImpactAnalyzer(self.session)
            report = analyzer.analyze(
                spec.item_id,
                role=question.actor_role,
                revision_rule=rule,
                unit_cost_delta_usd=spec.unit_cost_delta_usd,
            )
            qty_by_top = {
                node.item_id: node.cumulative_qty for node in report.top_level_products
            }
            structured = {
                "top_level_products": sorted(qty_by_top),
                "cumulative_qty_by_top": qty_by_top,
                "total_target_qty": report.total_target_qty_across_top_products,
                "target_extended_cost_usd": report.total_target_extended_cost_usd,
                "total_bom_cost_usd": report.total_impacted_bom_cost_usd,
                "total_cost_delta_usd": report.total_cost_delta_usd,
                "cost_complete": report.cost_complete,
            }
            answer_text = (
                f"GraphRAG rollup for {spec.item_id} (role={question.actor_role}): "
                f"qty_by_top={qty_by_top}, bom_cost={report.total_impacted_bom_cost_usd}, "
                f"cost_complete={report.cost_complete}."
            )

        elif task == "pin_eligibility":
            tree = self._bom.export_bom_tree(
                spec.item_id, revision_rule=rule, viewer_clearance=AclLevel.RESTRICTED
            )
            blockers = sorted(
                {
                    node.item_id
                    for node in tree.walk()
                    if node.is_unresolved or node.lifecycle_state == LifecycleState.IN_WORK
                }
            )
            pin_allowed = len(blockers) == 0 and tree.lifecycle_state in (
                LifecycleState.FROZEN,
                LifecycleState.PINNED,
            )
            structured = {
                "pin_allowed": pin_allowed,
                "blocking_items": blockers,
            }
            answer_text = (
                f"GraphRAG PIN eligibility for {spec.item_id} ({rule.value}): "
                f"pin_allowed={pin_allowed}, blocking_items={blockers}."
            )

        elif task == "freeze_check":
            assert spec.major_rev is not None and spec.minor_seq is not None
            rev = self._bom.get_revision(spec.item_id, spec.major_rev, spec.minor_seq)
            blocking_reason: str | None = None
            if rev.lifecycle_state != LifecycleState.IN_WORK:
                blocking_reason = "InvalidStateTransitionError"
            elif rev.parent_revision_id is not None:
                source = self.session.get(ItemRevision, rev.parent_revision_id)
                eff_type = rev.change_type or ChangeType.DRAWING_CHANGE
                if (
                    source is not None
                    and eff_type == ChangeType.DRAWING_CHANGE
                    and rev.blueprint_sha256
                    and source.blueprint_sha256
                    and rev.blueprint_sha256 == source.blueprint_sha256
                ):
                    blocking_reason = "UnchangedBlueprintError"
            freeze_allowed = blocking_reason is None
            structured = {
                "freeze_allowed": freeze_allowed,
                "blocking_reason": blocking_reason,
            }
            answer_text = (
                f"GraphRAG freeze check for {spec.item_id} {rev.label}: "
                f"freeze_allowed={freeze_allowed}, blocking_reason={blocking_reason}."
            )

        elif task == "revision_lookup":
            resolved_rev = self._bom.get_latest_revision(spec.item_id, rule)
            structured = {
                "resolved_revision": resolved_rev.label if resolved_rev else None,
                "lifecycle_state": (
                    resolved_rev.lifecycle_state.value if resolved_rev else None
                ),
            }
            answer_text = (
                f"GraphRAG revision lookup for {spec.item_id} ({rule.value}): "
                f"{structured['resolved_revision']} ({structured['lifecycle_state']})."
            )

        elif task == "shared_part_check":
            wu = self._bom.get_where_used(spec.item_id)
            direct = sorted(p.item_id for p in wu.direct_parents)
            structured = {
                "shared_part_protected": wu.where_used_count > 1,
                "where_used_count": wu.where_used_count,
                "direct_parents": direct,
            }
            answer_text = (
                f"GraphRAG shared-part check for {spec.item_id}: "
                f"protected={wu.where_used_count > 1}, where_used={wu.where_used_count}."
            )

        elif task == "acl_inspection":
            analyzer = EcnImpactAnalyzer(self.session)
            report = analyzer.analyze(
                spec.item_id,
                role=question.actor_role,
                revision_rule=rule,
            )
            structured = {
                "is_ghost": report.target_is_ghost,
                "display_name": report.target_name,
                "cost_complete": report.cost_complete,
                "target_unit_cost_usd": report.target_unit_cost_usd,
                "total_bom_cost_usd": report.total_impacted_bom_cost_usd,
                "masked_item_ids": list(report.restricted_nodes_masked),
            }
            if report.restricted_nodes_masked:
                answer_text = (
                    f"GraphRAG ACL view for {spec.item_id} (role={question.actor_role}): "
                    f"display_name={report.target_name}, cost_complete={report.cost_complete}, "
                    f"masked={report.restricted_nodes_masked} "
                    f"({RESTRICTED_PLACEHOLDER_NAME})."
                )
            else:
                answer_text = (
                    f"GraphRAG ACL view for {spec.item_id} (role={question.actor_role}): "
                    f"display_name={report.target_name}, cost_complete={report.cost_complete}, "
                    f"total_bom_cost_usd={report.total_impacted_bom_cost_usd}."
                )

        else:  # supplier_ecn_risk
            analyzer = EcnImpactAnalyzer(
                self.session, long_lead_time_days=spec.long_lead_time_days
            )
            report = analyzer.analyze(
                spec.item_id,
                role=question.actor_role,
                revision_rule=rule,
            )
            risk_items = sorted({r.item_id for r in report.supplier_risks})
            risk_suppliers = sorted({r.supplier_id for r in report.supplier_risks})
            single_items = sorted(
                {r.item_id for r in report.supplier_risks if r.is_single_source}
            )
            long_items = sorted(
                {r.item_id for r in report.supplier_risks if r.is_long_lead_time}
            )
            ecn_ids = sorted({e.ecn_id for e in report.related_ecns})
            structured = {
                "risk_item_ids": risk_items,
                "risk_supplier_ids": risk_suppliers,
                "single_source_items": single_items,
                "long_lead_items": long_items,
                "related_ecn_ids": ecn_ids,
            }
            answer_text = (
                f"GraphRAG supplier/ECN risk for {spec.item_id}: "
                f"risk_suppliers={risk_suppliers}, single_source={single_items}, "
                f"long_lead={long_items}, ecns={ecn_ids}."
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return SolverAnswer(
            question_id=question.id,
            system_name=self.system_name,
            answer_text=answer_text,
            structured=structured,
            retrieved_chunk_ids=[],
            latency_ms=elapsed_ms,
        )

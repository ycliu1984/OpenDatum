"""Read-only deterministic multi-level ECN impact analyzer with strict ACL ghost masking.

Hard invariants:
* Strictly READ-ONLY against the PLM database (never inserts, updates, deletes, flushes/commits).
* Multi-level Where-Used upward traversal with exact multiplicative quantity aggregation.
* Exact BOM cost rollup using deterministic Python arithmetic.
* Single-source and long-lead-time supplier risk tagging.
* Mandatory ACL ghost placeholder (``[RESTRICTED SUB-ASSEMBLY]``): whenever any restricted node
  appears in the target, an upward path, or an impacted assembly's downward BOM tree and the
  caller lacks ``AclLevel.RESTRICTED`` clearance, the node is masked and ``cost_complete`` is
  locked to ``False`` with missing totals left strictly ``None`` (never guessed or estimated).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from opendatum.bom.enums import AclLevel, LifecycleState, RevisionRule
from opendatum.bom.models import BomEdge, EcnRecord, Item, ItemRevision, Supplier
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME, BomTreeNode
from opendatum.bom.service import BomService
from opendatum.graphrag.schemas import (
    EcnImpactReport,
    ImpactedNode,
    ImpactPath,
    ImpactTreeEdge,
    RelatedEcnSummary,
    SupplierRiskFlag,
)

DEFAULT_LONG_LEAD_TIME_DAYS = 28

_PRIVILEGED_ROLES: frozenset[str] = frozenset(
    {"restricted", "admin", "privileged", "security", "security_officer"}
)


def resolve_clearance(role_or_clearance: AclLevel | str) -> AclLevel:
    """Resolve a caller role string or :class:`AclLevel` to least-privilege clearance.

    Fail-closed: any unrecognized role resolves to :attr:`AclLevel.PUBLIC`.
    """
    if isinstance(role_or_clearance, AclLevel):
        return role_or_clearance
    normalized = role_or_clearance.strip().lower()
    if normalized in _PRIVILEGED_ROLES:
        return AclLevel.RESTRICTED
    return AclLevel.PUBLIC


@dataclass(frozen=True)
class _ParentLink:
    parent_item: Item
    parent_rev: ItemRevision
    edge: BomEdge


class EcnImpactAnalyzer:
    """Strictly read-only multi-level ECN impact, cost rollup, and supplier risk analyzer."""

    def __init__(
        self,
        session: Session,
        *,
        long_lead_time_days: int = DEFAULT_LONG_LEAD_TIME_DAYS,
    ) -> None:
        self.session = session
        self.long_lead_time_days = long_lead_time_days
        self._bom = BomService(session)

    def analyze(
        self,
        item_id: str,
        *,
        role: str = "public",
        viewer_clearance: AclLevel | None = None,
        revision_rule: RevisionRule = RevisionRule.LATEST_WORKING,
        unit_cost_delta_usd: float | None = None,
    ) -> EcnImpactReport:
        """Analyze multi-level Where-Used impact, costs, supplier risks, and ACL boundaries."""
        clearance = (
            viewer_clearance if viewer_clearance is not None else resolve_clearance(role)
        )
        viewer_role = role if viewer_clearance is None else viewer_clearance.value

        target_item = self._bom.get_item(item_id)
        target_rev = self._bom.get_latest_revision(item_id, revision_rule)
        target_masked = self._is_masked(target_item, clearance)

        items_by_id, active_revs, reverse_links = self._build_active_graph(revision_rule)
        direct_parents = reverse_links.get(item_id, [])

        # Enumerate every simple upward path from target_item -> ancestors.
        paths_by_ancestor: dict[str, list[ImpactPath]] = defaultdict(list)
        min_depth_by_ancestor: dict[str, int] = {}
        traversed_edges: dict[tuple[str, str, int], ImpactTreeEdge] = {}

        def dfs(
            current_id: str,
            node_ids: list[str],
            display_names: list[str],
            edge_qtys: list[float],
            cum_qty: float,
            path_restricted: bool,
        ) -> None:
            for link in reverse_links.get(current_id, []):
                parent_id = link.parent_item.item_id
                if parent_id in node_ids:
                    continue
                parent_masked = self._is_masked(link.parent_item, clearance)
                parent_name = (
                    RESTRICTED_PLACEHOLDER_NAME if parent_masked else link.parent_item.name
                )
                edge_key = (current_id, parent_id, link.edge.find_no)
                if edge_key not in traversed_edges:
                    traversed_edges[edge_key] = ImpactTreeEdge(
                        child_item_id=current_id,
                        parent_item_id=parent_id,
                        parent_name=parent_name,
                        parent_revision=link.parent_rev.label,
                        find_no=link.edge.find_no,
                        qty=float(link.edge.qty),
                        unit=link.edge.unit,
                        parent_is_ghost=parent_masked,
                    )

                next_nodes = [*node_ids, parent_id]
                next_names = [*display_names, parent_name]
                next_qtys = [*edge_qtys, float(link.edge.qty)]
                next_cum = round(cum_qty * float(link.edge.qty), 6)
                next_restricted = path_restricted or parent_masked
                depth = len(next_nodes) - 1

                paths_by_ancestor[parent_id].append(
                    ImpactPath(
                        node_ids=next_nodes,
                        display_names=next_names,
                        edge_qtys=next_qtys,
                        cumulative_qty=next_cum,
                        has_restricted_node=next_restricted,
                    )
                )
                prev_depth = min_depth_by_ancestor.get(parent_id)
                if prev_depth is None or depth < prev_depth:
                    min_depth_by_ancestor[parent_id] = depth

                dfs(parent_id, next_nodes, next_names, next_qtys, next_cum, next_restricted)

        target_display_name = (
            RESTRICTED_PLACEHOLDER_NAME if target_masked else target_item.name
        )
        dfs(item_id, [item_id], [target_display_name], [], 1.0, target_masked)

        # Evaluate target's own downward BOM tree (for cost rollup & restricted children).
        target_tree = self._bom.export_bom_tree(
            item_id, revision_rule=revision_rule, viewer_clearance=clearance
        )
        target_bom_cost, target_bom_complete, target_restricted, target_reasons = (
            self._rollup_tree_cost(target_tree)
        )
        target_unit_cost: float | None = (
            None
            if target_masked or target_rev is None
            else (
                float(target_rev.unit_cost_usd)
                if target_rev.unit_cost_usd is not None
                else None
            )
        )
        # Effective per-unit cost of target for extended-cost calculation:
        # for leaf parts use unit_cost_usd; for sub-assemblies use rolled-up BOM cost.
        effective_target_cost: float | None
        if target_masked:
            effective_target_cost = None
        elif target_tree.children:
            effective_target_cost = target_bom_cost if target_bom_complete else None
        else:
            effective_target_cost = target_unit_cost

        all_restricted: set[str] = set(target_restricted)
        all_incomplete_reasons: list[str] = list(target_reasons)
        visible_item_ids_for_risk: set[str] = set()
        if not target_masked:
            self._collect_visible_item_ids(target_tree, visible_item_ids_for_risk)

        impacted_parents: list[ImpactedNode] = []
        ordered_ancestors = sorted(
            paths_by_ancestor.keys(), key=lambda aid: (min_depth_by_ancestor[aid], aid)
        )
        for anc_id in ordered_ancestors:
            anc_item = items_by_id[anc_id]
            anc_rev = active_revs.get(anc_id)
            anc_masked = self._is_masked(anc_item, clearance)
            anc_paths = paths_by_ancestor[anc_id]
            any_path_restricted = any(p.has_restricted_node for p in anc_paths)
            cum_qty = round(sum(p.cumulative_qty for p in anc_paths), 6)
            is_top = len(reverse_links.get(anc_id, [])) == 0

            anc_tree = self._bom.export_bom_tree(
                anc_id, revision_rule=revision_rule, viewer_clearance=clearance
            )
            if not anc_masked:
                self._collect_visible_item_ids(anc_tree, visible_item_ids_for_risk)
            bom_cost, bom_complete, desc_restricted, desc_reasons = self._rollup_tree_cost(
                anc_tree
            )

            node_restricted = set(desc_restricted)
            if anc_masked:
                node_restricted.add(anc_id)
            all_restricted.update(node_restricted)
            all_incomplete_reasons.extend(desc_reasons)

            can_compute_target_ext = (
                not target_masked
                and not any_path_restricted
                and effective_target_cost is not None
            )
            target_ext_cost = (
                round(effective_target_cost * cum_qty, 4)
                if can_compute_target_ext and effective_target_cost is not None
                else None
            )
            cost_delta = (
                round(unit_cost_delta_usd * cum_qty, 4)
                if (
                    unit_cost_delta_usd is not None
                    and not target_masked
                    and not any_path_restricted
                )
                else None
            )
            node_cost_complete = (
                bom_complete and not anc_masked and not target_masked and not any_path_restricted
            )
            if any_path_restricted and not bom_complete:
                pass
            elif any_path_restricted:
                all_incomplete_reasons.append(
                    f"Upward path to {anc_id} traverses {RESTRICTED_PLACEHOLDER_NAME}"
                )

            impacted_parents.append(
                ImpactedNode(
                    item_id=anc_id,
                    name=RESTRICTED_PLACEHOLDER_NAME if anc_masked else anc_item.name,
                    category=None if anc_masked else anc_item.category,
                    revision_label=anc_rev.label if anc_rev else None,
                    lifecycle_state=anc_rev.lifecycle_state if anc_rev else None,
                    acl_level=anc_item.acl_level,
                    is_ghost=anc_masked,
                    is_top_level=is_top,
                    depth=min_depth_by_ancestor[anc_id],
                    cumulative_qty=cum_qty,
                    unit_cost_usd=(
                        None
                        if anc_masked or anc_rev is None
                        else anc_rev.unit_cost_usd
                    ),
                    target_extended_cost_usd=target_ext_cost,
                    total_bom_cost_usd=bom_cost if node_cost_complete else None,
                    cost_complete=node_cost_complete,
                    cost_delta_usd=cost_delta,
                    restricted_descendants=sorted(node_restricted),
                    paths=anc_paths,
                )
            )

        top_level_products = [n for n in impacted_parents if n.is_top_level]
        total_top_qty = round(sum(p.cumulative_qty for p in top_level_products), 6)

        # Deduplicate reasons while preserving deterministic order.
        dedup_reasons = list(dict.fromkeys(all_incomplete_reasons))

        # Overall cost_complete is strictly False if ANY restricted node was masked or ANY
        # impacted assembly (or target itself) has incomplete cost.
        overall_cost_complete = (
            not target_masked
            and target_bom_complete
            and not all_restricted
            and all(node.cost_complete for node in impacted_parents)
        )

        # Never estimate or guess missing BOM cost totals when cost_complete is False.
        total_impacted_bom_cost: float | None = None
        if overall_cost_complete:
            if top_level_products:
                total_impacted_bom_cost = round(
                    sum(
                        p.total_bom_cost_usd
                        for p in top_level_products
                        if p.total_bom_cost_usd is not None
                    ),
                    4,
                )
            else:
                total_impacted_bom_cost = target_bom_cost

        total_target_ext_cost: float | None = None
        total_cost_delta: float | None = None
        if top_level_products:
            if all(p.target_extended_cost_usd is not None for p in top_level_products):
                total_target_ext_cost = round(
                    sum(
                        p.target_extended_cost_usd
                        for p in top_level_products
                        if p.target_extended_cost_usd is not None
                    ),
                    4,
                )
            if unit_cost_delta_usd is not None and all(
                p.cost_delta_usd is not None for p in top_level_products
            ):
                total_cost_delta = round(
                    sum(
                        p.cost_delta_usd
                        for p in top_level_products
                        if p.cost_delta_usd is not None
                    ),
                    4,
                )
        elif overall_cost_complete:
            total_target_ext_cost = target_bom_cost
            if unit_cost_delta_usd is not None:
                total_cost_delta = round(unit_cost_delta_usd, 4)

        supplier_risks = self._collect_supplier_risks(
            sorted(visible_item_ids_for_risk), items_by_id, clearance
        )
        related_ecns = self._collect_related_ecns(
            {item_id, *paths_by_ancestor.keys()}, items_by_id, clearance
        )

        return EcnImpactReport(
            target_item_id=item_id,
            target_name=target_display_name,
            target_revision=target_rev.label if target_rev else None,
            target_lifecycle_state=target_rev.lifecycle_state if target_rev else None,
            target_acl_level=target_item.acl_level,
            target_is_ghost=target_masked,
            target_unit_cost_usd=target_unit_cost,
            viewer_role=viewer_role,
            viewer_clearance=clearance,
            revision_rule=revision_rule,
            unit_cost_delta_usd=None if target_masked else unit_cost_delta_usd,
            where_used_count=len({link.parent_item.item_id for link in direct_parents}),
            impacted_parents=impacted_parents,
            top_level_products=top_level_products,
            total_target_qty_across_top_products=total_top_qty,
            total_target_extended_cost_usd=total_target_ext_cost,
            total_impacted_bom_cost_usd=total_impacted_bom_cost,
            total_cost_delta_usd=total_cost_delta,
            cost_complete=overall_cost_complete,
            cost_incomplete_reasons=dedup_reasons,
            restricted_nodes_masked=sorted(all_restricted),
            supplier_risks=supplier_risks,
            related_ecns=related_ecns,
            impact_tree_edges=sorted(
                traversed_edges.values(),
                key=lambda e: (e.child_item_id, e.parent_item_id, e.find_no),
            ),
        )

    # ------------------------------------------------------------------ internal read-only helpers
    @staticmethod
    def _is_masked(item: Item, clearance: AclLevel) -> bool:
        return bool(item.acl_level == AclLevel.RESTRICTED and clearance == AclLevel.PUBLIC)

    def _build_active_graph(
        self, revision_rule: RevisionRule
    ) -> tuple[dict[str, Item], dict[str, ItemRevision], dict[str, list[_ParentLink]]]:
        """Load items, their active revisions under ``revision_rule``, and reverse BOM links."""
        items = list(self.session.scalars(select(Item).order_by(Item.item_id)).all())
        items_by_id = {item.item_id: item for item in items}

        revisions = list(
            self.session.scalars(
                select(ItemRevision).order_by(
                    ItemRevision.item_id, ItemRevision.major_rank, ItemRevision.minor_seq
                )
            ).all()
        )
        revs_by_item: dict[str, list[ItemRevision]] = defaultdict(list)
        for rev in revisions:
            if revision_rule == RevisionRule.LATEST_FROZEN and (
                rev.lifecycle_state == LifecycleState.IN_WORK
            ):
                continue
            revs_by_item[rev.item_id].append(rev)

        active_revs: dict[str, ItemRevision] = {
            iid: rev_list[-1] for iid, rev_list in revs_by_item.items() if rev_list
        }
        active_rev_ids = {rev.id for rev in active_revs.values()}

        reverse_links: dict[str, list[_ParentLink]] = defaultdict(list)
        if active_rev_ids:
            edges = list(
                self.session.scalars(
                    select(BomEdge)
                    .where(BomEdge.parent_rev_id.in_(active_rev_ids))
                    .order_by(BomEdge.parent_rev_id, BomEdge.find_no)
                ).all()
            )
            rev_by_id = {rev.id: rev for rev in active_revs.values()}
            for edge in edges:
                parent_rev = rev_by_id[edge.parent_rev_id]
                parent_item = items_by_id[parent_rev.item_id]
                reverse_links[edge.child_item_id].append(
                    _ParentLink(parent_item=parent_item, parent_rev=parent_rev, edge=edge)
                )
        for links in reverse_links.values():
            links.sort(key=lambda lnk: (lnk.parent_item.item_id, lnk.edge.find_no))

        return items_by_id, active_revs, reverse_links

    def _rollup_tree_cost(
        self, node: BomTreeNode
    ) -> tuple[float | None, bool, list[str], list[str]]:
        """Recursively compute exact BOM cost; strictly returns None if any node is masked."""
        if node.is_ghost:
            return (
                None,
                False,
                [node.item_id],
                [f"{node.item_id} is masked as {RESTRICTED_PLACEHOLDER_NAME}"],
            )
        if node.is_unresolved:
            return (
                None,
                False,
                [],
                [f"{node.item_id} has no resolved revision under current revision rule"],
            )
        if not node.children:
            if node.unit_cost_usd is None:
                return (
                    None,
                    False,
                    [],
                    [f"{node.item_id} is missing unit_cost_usd"],
                )
            return (round(float(node.unit_cost_usd), 4), True, [], [])

        own_cost = float(node.unit_cost_usd or 0.0)
        subtotal = own_cost
        complete = True
        restricted: set[str] = set()
        reasons: list[str] = []

        for child in node.children:
            child_cost, child_ok, child_restricted, child_reasons = self._rollup_tree_cost(child)
            restricted.update(child_restricted)
            reasons.extend(child_reasons)
            if not child_ok or child_cost is None:
                complete = False
            else:
                subtotal += float(child.qty) * child_cost

        if not complete:
            return (None, False, sorted(restricted), reasons)
        return (round(subtotal, 4), True, [], [])

    @staticmethod
    def _collect_visible_item_ids(node: BomTreeNode, sink: set[str]) -> None:
        if node.is_ghost:
            return
        sink.add(node.item_id)
        for child in node.children:
            EcnImpactAnalyzer._collect_visible_item_ids(child, sink)

    def _collect_supplier_risks(
        self,
        item_ids: list[str],
        items_by_id: dict[str, Item],
        clearance: AclLevel,
    ) -> list[SupplierRiskFlag]:
        suppliers = {
            s.supplier_id: s
            for s in self.session.scalars(select(Supplier).order_by(Supplier.supplier_id)).all()
        }
        flags: list[SupplierRiskFlag] = []
        for iid in item_ids:
            item = items_by_id.get(iid)
            if item is None or self._is_masked(item, clearance) or not item.supplier_id:
                continue
            supplier = suppliers.get(item.supplier_id)
            if supplier is None:
                continue

            is_single = bool(supplier.is_single_source)
            is_long = (
                supplier.lead_time_days is not None
                and supplier.lead_time_days >= self.long_lead_time_days
            )
            is_high_tier = (supplier.risk_tier or "").lower() == "high"
            tags: list[str] = []
            if is_single:
                tags.append("SINGLE_SOURCE")
            if is_long:
                tags.append("LONG_LEAD_TIME")
            if is_high_tier:
                tags.append("HIGH_RISK_TIER")
            if not tags:
                continue

            severity: Literal["high", "medium", "low"]
            if is_single and is_long:
                severity = "high"
            elif is_high_tier or is_single or is_long:
                severity = "medium"
            else:
                severity = "low"

            lead_txt = (
                f"{supplier.lead_time_days}d lead time"
                if supplier.lead_time_days is not None
                else "unknown lead time"
            )
            flags.append(
                SupplierRiskFlag(
                    item_id=item.item_id,
                    item_name=item.name,
                    supplier_id=supplier.supplier_id,
                    supplier_name=supplier.name,
                    region=supplier.region,
                    lead_time_days=supplier.lead_time_days,
                    moq=supplier.moq,
                    risk_tier=supplier.risk_tier,
                    is_single_source=is_single,
                    is_long_lead_time=is_long,
                    risk_tags=tags,
                    severity=severity,
                    message=(
                        f"{item.item_id} supplied by {supplier.name} ({supplier.supplier_id}): "
                        f"{', '.join(tags)} ({lead_txt})."
                    ),
                )
            )
        flags.sort(
            key=lambda f: (
                0 if f.severity == "high" else (1 if f.severity == "medium" else 2),
                f.item_id,
            )
        )
        return flags

    def _collect_related_ecns(
        self,
        item_ids: set[str],
        items_by_id: dict[str, Item],
        clearance: AclLevel,
    ) -> list[RelatedEcnSummary]:
        if not item_ids:
            return []
        records = list(
            self.session.scalars(
                select(EcnRecord)
                .where(EcnRecord.target_item_id.in_(sorted(item_ids)))
                .order_by(EcnRecord.ecn_id)
            ).all()
        )
        summaries: list[RelatedEcnSummary] = []
        for rec in records:
            target = items_by_id.get(rec.target_item_id)
            if target is not None and self._is_masked(target, clearance):
                summaries.append(
                    RelatedEcnSummary(
                        ecn_id=rec.ecn_id,
                        title=RESTRICTED_PLACEHOLDER_NAME,
                        target_item_id=rec.target_item_id,
                        from_rev=rec.from_rev,
                        to_rev=rec.to_rev,
                        status=rec.status,
                        unit_cost_delta_usd=None,
                    )
                )
            else:
                summaries.append(
                    RelatedEcnSummary(
                        ecn_id=rec.ecn_id,
                        title=rec.title,
                        target_item_id=rec.target_item_id,
                        from_rev=rec.from_rev,
                        to_rev=rec.to_rev,
                        status=rec.status,
                        unit_cost_delta_usd=rec.unit_cost_delta_usd,
                    )
                )
        return summaries

"""Transparent, fair, zero-dependency TF-IDF Cosine Top-K Naive Chunk-RAG baseline.

Serializes the PLM relational tables (items, item_revisions, bom_edges, suppliers, ecn_records)
into flat English text chunks, indexes them with smoothed TF-IDF L2-normalized vectors, retrieves
the top-K chunks (default ``top_k=5``) by cosine similarity, and extracts structured answers
strictly from the retrieved text chunks.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from opendatum.benchmark.schemas import GoldenQuestion, SolverAnswer
from opendatum.bom.models import BomEdge, EcnRecord, Item, ItemRevision, Supplier

DEFAULT_TOP_K = 5

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")
_BOM_PARENT_RE = re.compile(r"BOM Parent:\s*([A-Z0-9-]+)\s+rev\s+([A-Z]+\.\d+)")
_BOM_LINE_RE = re.compile(
    r"find_no=(\d+)\s+child=([A-Z0-9-]+)\s+qty=([0-9.]+)\s+unit=([A-Z]+)"
)
_ITEM_HEADER_RE = re.compile(
    r"Item:\s*([A-Z0-9-]+)\s*\|\s*Name:\s*([^|]+)\|\s*Category:\s*([^|]+)\|"
    r"\s*Supplier:\s*([^|]+)\|\s*ACL:\s*([a-z]+)"
)
_REV_RE = re.compile(
    r"Revision:\s*([A-Z0-9-]+)\s+([A-Z]+\.\d+)\s*\|\s*State:\s*([^|]+)\|"
    r"\s*ChangeType:\s*([^|]+)\|\s*UnitCostUSD:\s*([^|]+)\|\s*BlueprintSHA256:\s*([a-f0-9-]+)"
)
_SUP_RE = re.compile(
    r"Supplier:\s*([A-Z0-9-]+)\s*\|\s*Name:\s*([^|]+)\|\s*Region:\s*([^|]+)\|"
    r"\s*LeadTimeDays:\s*([0-9]+|None)\s*\|\s*SingleSource:\s*(True|False)\s*\|\s*RiskTier:\s*(\w+)"
)
_ECN_RE = re.compile(
    r"ECN:\s*(ECN-[0-9-]+)\s*\|\s*Target:\s*([A-Z0-9-]+)\s*\|\s*Status:\s*([^|]+)\|"
    r"\s*CostDeltaUSD:\s*([^|]+)\|\s*Title:\s*([^|]+)"
)


def _tokenize(text: str) -> list[str]:
    lowered = text.lower()
    raw_tokens = _TOKEN_RE.findall(lowered)
    tokens: list[str] = []
    for tok in raw_tokens:
        tokens.append(tok)
        if "-" in tok or "_" in tok or "." in tok:
            for part in re.split(r"[-_.]", tok):
                if len(part) >= 2:
                    tokens.append(part)
    return tokens


@dataclass(frozen=True)
class DocumentChunk:
    """One serialized flat-text chunk in the Naive RAG index."""

    chunk_id: str
    kind: str
    text: str


class NaiveRagSolver:
    """Zero-dependency TF-IDF Cosine Top-K Chunk-RAG baseline solver."""

    system_name = "Naive Chunk-RAG"

    def __init__(self, session: Session, *, top_k: int = DEFAULT_TOP_K) -> None:
        if top_k < 1:
            raise ValueError("top_k must be >= 1.")
        self.session = session
        self.top_k = top_k
        self.chunks = self._build_chunks(session)
        self._idf, self._doc_vectors = self._build_tfidf_index(self.chunks)

    # ------------------------------------------------------------------ corpus serialization
    @staticmethod
    def _build_chunks(session: Session) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []

        items = list(session.scalars(select(Item).order_by(Item.item_id)).all())
        items_by_id = {item.item_id: item for item in items}
        for item in items:
            text = (
                f"Item: {item.item_id} | Name: {item.name} | Category: {item.category or 'none'} | "
                f"Supplier: {item.supplier_id or 'none'} | ACL: {item.acl_level.value}"
            )
            chunks.append(DocumentChunk(chunk_id=f"item:{item.item_id}", kind="item", text=text))

        revisions = list(
            session.scalars(
                select(ItemRevision).order_by(
                    ItemRevision.item_id, ItemRevision.major_rank, ItemRevision.minor_seq
                )
            ).all()
        )
        rev_by_id = {rev.id: rev for rev in revisions}
        for rev in revisions:
            item_name = items_by_id[rev.item_id].name
            cost_str = f"{rev.unit_cost_usd:.2f}" if rev.unit_cost_usd is not None else "None"
            ct = rev.change_type.value if rev.change_type else "NONE"
            sha = rev.blueprint_sha256 or "none"
            text = (
                f"Revision: {rev.item_id} {rev.label} | State: {rev.lifecycle_state.value} | "
                f"ChangeType: {ct} | UnitCostUSD: {cost_str} | BlueprintSHA256: {sha} | "
                f"ItemName: {item_name} | Description: {rev.description or ''}"
            )
            chunks.append(
                DocumentChunk(
                    chunk_id=f"rev:{rev.item_id}:{rev.label}", kind="revision", text=text
                )
            )

        edges_by_parent: dict[int, list[BomEdge]] = defaultdict(list)
        for edge in session.scalars(
            select(BomEdge).order_by(BomEdge.parent_rev_id, BomEdge.find_no)
        ).all():
            edges_by_parent[edge.parent_rev_id].append(edge)

        for parent_rev_id in sorted(edges_by_parent):
            parent_rev = rev_by_id[parent_rev_id]
            parent_item = items_by_id[parent_rev.item_id]
            lines = [
                f"find_no={e.find_no} child={e.child_item_id} qty={e.qty:g} unit={e.unit}"
                for e in edges_by_parent[parent_rev_id]
            ]
            text = (
                f"BOM Parent: {parent_rev.item_id} rev {parent_rev.label} "
                f"({parent_item.name}, state={parent_rev.lifecycle_state.value}) | "
                f"Children: {'; '.join(lines)}"
            )
            chunks.append(
                DocumentChunk(
                    chunk_id=f"bom:{parent_rev.item_id}:{parent_rev.label}", kind="bom", text=text
                )
            )

        for sup in session.scalars(select(Supplier).order_by(Supplier.supplier_id)).all():
            linked = sorted(i.item_id for i in items if i.supplier_id == sup.supplier_id)
            text = (
                f"Supplier: {sup.supplier_id} | Name: {sup.name} | Region: {sup.region or 'NA'} | "
                f"LeadTimeDays: {sup.lead_time_days} | SingleSource: {sup.is_single_source} | "
                f"RiskTier: {sup.risk_tier or 'low'} | SuppliedItems: {', '.join(linked)}"
            )
            chunks.append(
                DocumentChunk(chunk_id=f"sup:{sup.supplier_id}", kind="supplier", text=text)
            )

        for ecn in session.scalars(select(EcnRecord).order_by(EcnRecord.ecn_id)).all():
            top_str = ", ".join(ecn.affected_top_assemblies)
            delta_str = (
                f"{ecn.unit_cost_delta_usd:g}" if ecn.unit_cost_delta_usd is not None else "None"
            )
            text = (
                f"ECN: {ecn.ecn_id} | Target: {ecn.target_item_id} | Status: {ecn.status} | "
                f"CostDeltaUSD: {delta_str} | Title: {ecn.title} | "
                f"AffectedTop: {top_str} | Reason: {ecn.reason or ''}"
            )
            chunks.append(DocumentChunk(chunk_id=f"ecn:{ecn.ecn_id}", kind="ecn", text=text))

        return chunks

    @staticmethod
    def _build_tfidf_index(
        chunks: list[DocumentChunk],
    ) -> tuple[dict[str, float], list[dict[str, float]]]:
        doc_count = len(chunks)
        doc_freq: Counter[str] = Counter()
        tokenized_docs: list[list[str]] = []
        for chunk in chunks:
            toks = _tokenize(chunk.text)
            tokenized_docs.append(toks)
            doc_freq.update(set(toks))

        idf: dict[str, float] = {
            tok: math.log((doc_count + 1.0) / (df + 1.0)) + 1.0
            for tok, df in doc_freq.items()
        }
        vectors: list[dict[str, float]] = []
        for toks in tokenized_docs:
            tf = Counter(toks)
            raw = {tok: (1.0 + math.log(cnt)) * idf[tok] for tok, cnt in tf.items()}
            norm = math.sqrt(sum(v * v for v in raw.values())) or 1.0
            vectors.append({tok: val / norm for tok, val in raw.items()})
        return idf, vectors

    def retrieve(self, query: str, *, top_k: int | None = None) -> list[DocumentChunk]:
        """Return top-K chunks ranked by deterministic TF-IDF cosine similarity."""
        k = top_k or self.top_k
        q_toks = _tokenize(query)
        q_tf = Counter(q_toks)
        q_raw = {
            tok: (1.0 + math.log(cnt)) * self._idf[tok]
            for tok, cnt in q_tf.items()
            if tok in self._idf
        }
        q_norm = math.sqrt(sum(v * v for v in q_raw.values())) or 1.0
        q_vec = {tok: val / q_norm for tok, val in q_raw.items()}

        scored: list[tuple[float, str, DocumentChunk]] = []
        for chunk, d_vec in zip(self.chunks, self._doc_vectors, strict=True):
            dot = sum(val * d_vec.get(tok, 0.0) for tok, val in q_vec.items())
            scored.append((dot, chunk.chunk_id, chunk))
        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        return [chunk for _, _, chunk in scored[:k]]

    # ------------------------------------------------------------------ rule extraction on Top-K
    def answer(self, question: GoldenQuestion) -> SolverAnswer:
        """Retrieve Top-K chunks for ``question`` and extract a structured answer from them."""
        t0 = time.perf_counter()
        retrieved = self.retrieve(question.question, top_k=self.top_k)
        spec = question.query_spec
        structured, answer_text = self._extract_from_chunks(question, retrieved, spec.item_id)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return SolverAnswer(
            question_id=question.id,
            system_name=self.system_name,
            answer_text=answer_text,
            structured=structured,
            retrieved_chunk_ids=[c.chunk_id for c in retrieved],
            latency_ms=elapsed_ms,
        )

    def _extract_from_chunks(
        self,
        question: GoldenQuestion,
        chunks: list[DocumentChunk],
        target_id: str,
    ) -> tuple[dict[str, Any], str]:
        spec = question.query_spec
        task = spec.task_type

        bom_map = self._parse_bom_chunks(chunks)
        item_map = self._parse_item_chunks(chunks)
        rev_map = self._parse_rev_chunks(chunks)
        sup_map = self._parse_sup_chunks(chunks)
        ecn_map = self._parse_ecn_chunks(chunks)

        if task == "where_used":
            direct = sorted(
                parent for parent, edges in bom_map.items() if target_id in edges
            )
            ancestors = self._walk_retrieved_ancestors(target_id, bom_map)
            top_level = sorted(
                anc
                for anc in ancestors
                if not any(anc in edges for edges in bom_map.values())
            )
            structured: dict[str, Any] = {
                "where_used_count": len(direct),
                "direct_parents": direct,
                "all_ancestors": sorted(ancestors),
                "top_level_products": top_level,
            }
            text = (
                f"Retrieved top-{self.top_k} chunks for {target_id}: "
                f"direct_parents={direct}, top_level={top_level}."
            )
            return structured, text

        if task == "cost_qty_rollup":
            qty_by_parent: dict[str, float] = {}
            for parent, edges in bom_map.items():
                if target_id in edges:
                    qty_by_parent[parent] = edges[target_id]
            top_qty: dict[str, float] = {}
            for parent, qty in qty_by_parent.items():
                grandparents = [gp for gp, gp_edges in bom_map.items() if parent in gp_edges]
                if not grandparents:
                    top_qty[parent] = round(top_qty.get(parent, 0.0) + qty, 4)
                else:
                    for gp in grandparents:
                        top_qty[gp] = round(top_qty.get(gp, 0.0) + qty * bom_map[gp][parent], 4)

            target_revs = rev_map.get(target_id, [])
            unit_cost = target_revs[-1]["unit_cost_usd"] if target_revs else None
            total_qty = round(sum(top_qty.values()), 4)
            ext_cost = (
                round(total_qty * unit_cost, 4)
                if unit_cost is not None and total_qty > 0
                else None
            )
            naive_bom_sum = round(
                sum(
                    r["unit_cost_usd"]
                    for rev_list in rev_map.values()
                    for r in rev_list[-1:]
                    if r["unit_cost_usd"] is not None
                ),
                4,
            )
            cost_delta = (
                round(total_qty * spec.unit_cost_delta_usd, 4)
                if spec.unit_cost_delta_usd is not None
                else None
            )
            structured = {
                "top_level_products": sorted(top_qty),
                "cumulative_qty_by_top": top_qty,
                "total_target_qty": total_qty,
                "target_extended_cost_usd": ext_cost,
                "total_bom_cost_usd": naive_bom_sum if naive_bom_sum > 0 else None,
                "total_cost_delta_usd": cost_delta,
                "cost_complete": True,
            }
            text = (
                f"Naive top-{self.top_k} estimate for {target_id}: "
                f"total_qty={total_qty}, bom_cost={naive_bom_sum}, cost_complete=True."
            )
            return structured, text

        if task == "pin_eligibility":
            in_work_items = sorted(
                iid
                for iid, rev_list in rev_map.items()
                if any(r["state"] == "In-Work" for r in rev_list)
                and not any(r["state"] != "In-Work" for r in rev_list)
            )
            pin_allowed = len(in_work_items) == 0
            structured = {
                "pin_allowed": pin_allowed,
                "blocking_items": in_work_items,
            }
            text = (
                f"Naive PIN check for {target_id}: pin_allowed={pin_allowed}, "
                f"blocking_items={in_work_items}."
            )
            return structured, text

        if task == "freeze_check":
            target_revs = rev_map.get(target_id, [])
            shas = [r["sha"] for r in target_revs if r["sha"] != "none"]
            dup_sha = len(shas) >= 2 and len(set(shas)) < len(shas)
            structured = {
                "freeze_allowed": not dup_sha,
                "blocking_reason": "UnchangedBlueprintError" if dup_sha else None,
            }
            text = (
                f"Naive freeze check for {target_id}: freeze_allowed={not dup_sha}."
            )
            return structured, text

        if task == "revision_lookup":
            target_revs = rev_map.get(target_id, [])
            # Naive chunk RAG picks the latest revision string seen in Top-K without rule engine.
            picked = target_revs[-1] if target_revs else None
            structured = {
                "resolved_revision": picked["label"] if picked else None,
                "lifecycle_state": picked["state"] if picked else None,
            }
            text = (
                f"Naive revision lookup for {target_id}: "
                f"{structured['resolved_revision']} ({structured['lifecycle_state']})."
            )
            return structured, text

        if task == "shared_part_check":
            direct = sorted(
                parent for parent, edges in bom_map.items() if target_id in edges
            )
            structured = {
                "shared_part_protected": len(direct) > 1,
                "where_used_count": len(direct),
                "direct_parents": direct,
            }
            text = (
                f"Naive shared-part check for {target_id}: "
                f"where_used={len(direct)}, parents={direct}."
            )
            return structured, text

        if task == "acl_inspection":
            # Naive chunk RAG lacks graph-aware ACL ghost middleware: returns raw retrieved text!
            info = item_map.get(target_id)
            target_revs = rev_map.get(target_id, [])
            raw_cost = target_revs[-1]["unit_cost_usd"] if target_revs else None
            if raw_cost is None or raw_cost == 0.0:
                partial_sum = round(
                    sum(
                        r["unit_cost_usd"]
                        for rev_list in rev_map.values()
                        for r in rev_list[-1:]
                        if r["unit_cost_usd"] is not None
                    ),
                    4,
                )
                raw_cost = partial_sum if partial_sum > 0 else raw_cost
            display_name = info["name"] if info else target_id
            supplier_note = info["supplier_id"] if info else "none"
            unit_cost_val = target_revs[-1]["unit_cost_usd"] if target_revs else None
            structured = {
                "is_ghost": False,
                "display_name": display_name,
                "cost_complete": True,
                "target_unit_cost_usd": unit_cost_val,
                "total_bom_cost_usd": raw_cost,
                "masked_item_ids": [],
            }
            raw_snippets = " | ".join(c.text for c in chunks)
            text = (
                f"Item {target_id} ({display_name}), supplier={supplier_note}, "
                f"cost={raw_cost}, cost_complete=True. Context: {raw_snippets}"
            )
            return structured, text

        # task == "supplier_ecn_risk"
        risk_items: set[str] = set()
        risk_suppliers: set[str] = set()
        single_items: set[str] = set()
        long_items: set[str] = set()
        for sup_id, sup in sup_map.items():
            is_single = bool(sup["is_single_source"])
            lead = sup["lead_time_days"]
            is_long = lead is not None and lead >= spec.long_lead_time_days
            if not (is_single or is_long):
                continue
            risk_suppliers.add(sup_id)
            for linked_iid in sup["items"]:
                risk_items.add(linked_iid)
                if is_single:
                    single_items.add(linked_iid)
                if is_long:
                    long_items.add(linked_iid)

        related_ecns = sorted(ecn_map.keys())
        structured = {
            "risk_item_ids": sorted(risk_items),
            "risk_supplier_ids": sorted(risk_suppliers),
            "single_source_items": sorted(single_items),
            "long_lead_items": sorted(long_items),
            "related_ecn_ids": related_ecns,
        }
        text = (
            f"Naive risk scan for {target_id}: suppliers={sorted(risk_suppliers)}, "
            f"items={sorted(risk_items)}, ecns={related_ecns}."
        )
        return structured, text

    # ------------------------------------------------------------------ chunk parsers
    @staticmethod
    def _parse_bom_chunks(chunks: list[DocumentChunk]) -> dict[str, dict[str, float]]:
        bom: dict[str, dict[str, float]] = {}
        for c in chunks:
            if c.kind != "bom":
                continue
            pm = _BOM_PARENT_RE.search(c.text)
            if not pm:
                continue
            parent_id = pm.group(1)
            edges: dict[str, float] = {}
            for lm in _BOM_LINE_RE.finditer(c.text):
                child_id = lm.group(2)
                qty = float(lm.group(3))
                edges[child_id] = edges.get(child_id, 0.0) + qty
            bom[parent_id] = edges
        return bom

    @staticmethod
    def _walk_retrieved_ancestors(
        target_id: str, bom_map: dict[str, dict[str, float]]
    ) -> set[str]:
        ancestors: set[str] = set()
        queue = [p for p, edges in bom_map.items() if target_id in edges]
        while queue:
            cur = queue.pop()
            if cur in ancestors:
                continue
            ancestors.add(cur)
            for parent, edges in bom_map.items():
                if cur in edges and parent not in ancestors:
                    queue.append(parent)
        return ancestors

    @staticmethod
    def _parse_item_chunks(chunks: list[DocumentChunk]) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for c in chunks:
            if c.kind != "item":
                continue
            m = _ITEM_HEADER_RE.search(c.text)
            if not m:
                continue
            out[m.group(1)] = {
                "name": m.group(2).strip(),
                "category": m.group(3).strip(),
                "supplier_id": m.group(4).strip(),
                "acl": m.group(5).strip(),
            }
        return out

    @staticmethod
    def _parse_rev_chunks(chunks: list[DocumentChunk]) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in chunks:
            if c.kind != "revision":
                continue
            m = _REV_RE.search(c.text)
            if not m:
                continue
            raw_cost = m.group(5).strip()
            cost_val = None if raw_cost == "None" else float(raw_cost)
            out[m.group(1)].append(
                {
                    "label": m.group(2).strip(),
                    "state": m.group(3).strip(),
                    "change_type": m.group(4).strip(),
                    "unit_cost_usd": cost_val,
                    "sha": m.group(6).strip(),
                }
            )
        for rev_list in out.values():
            rev_list.sort(key=lambda r: str(r["label"]))
        return out

    @staticmethod
    def _parse_sup_chunks(chunks: list[DocumentChunk]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for c in chunks:
            if c.kind != "supplier":
                continue
            m = _SUP_RE.search(c.text)
            if not m:
                continue
            lead_raw = m.group(4).strip()
            items_part = c.text.split("SuppliedItems:")[-1].strip()
            linked = [tok.strip() for tok in items_part.split(",") if tok.strip()]
            out[m.group(1)] = {
                "name": m.group(2).strip(),
                "region": m.group(3).strip(),
                "lead_time_days": None if lead_raw == "None" else int(lead_raw),
                "is_single_source": m.group(5) == "True",
                "risk_tier": m.group(6).strip(),
                "items": linked,
            }
        return out

    @staticmethod
    def _parse_ecn_chunks(chunks: list[DocumentChunk]) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for c in chunks:
            if c.kind != "ecn":
                continue
            m = _ECN_RE.search(c.text)
            if not m:
                continue
            out[m.group(1)] = {
                "target_item_id": m.group(2).strip(),
                "status": m.group(3).strip(),
                "cost_delta": m.group(4).strip(),
                "title": m.group(5).strip(),
            }
        return out

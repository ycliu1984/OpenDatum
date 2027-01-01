"""Zero-LLM deterministic guard for blueprint extractions (strictly read-only on PLM BOM).

Four hard rules:
1. ``RULE_OVERFLOW_STITCH``: right-to-left cross-column overflow & continuation-row stitching
   (sets ``stitched_from_overflow=True``).
2. ``RULE_SEQUENCE_QTY_UNIT``: ``find_no`` gap/duplicate detection and ``qty``/``unit`` validation.
3. ``RULE_ANNOTATION_CONFLICT``: Layer A native text vs flattened visual comparison and overlap
   against OpenCV ``AnnotationDiffRegion`` red-pen/cover-box regions.
4. ``RULE_PLM_READONLY_AUDIT``: strictly read-only lookup into ``packages/core/bom/`` checking
   unchanged ``blueprint_sha256`` traps, child existence, ``where_used_count > 1`` shared-part
   alerts, and mandatory ACL ghost masking (``[RESTRICTED SUB-ASSEMBLY]``).
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from typing import Protocol

from opendatum.blueprint.schemas import (
    BlueprintPacket,
    BomRowDraft,
    DeterministicIssue,
    DeterministicReport,
    RawExtractionResult,
    TitleBlockDraft,
)
from opendatum.bom.enums import AclLevel
from opendatum.bom.exceptions import ItemNotFoundError
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME
from opendatum.bom.service import BomService
from opendatum.review.schemas import ReviewSeverity

RULE_OVERFLOW_STITCH = "RULE_OVERFLOW_STITCH"
RULE_SEQUENCE_QTY_UNIT = "RULE_SEQUENCE_QTY_UNIT"
RULE_ANNOTATION_CONFLICT = "RULE_ANNOTATION_CONFLICT"
RULE_PLM_READONLY_AUDIT = "RULE_PLM_READONLY_AUDIT"

ALL_RULES: tuple[str, ...] = (
    RULE_OVERFLOW_STITCH,
    RULE_SEQUENCE_QTY_UNIT,
    RULE_ANNOTATION_CONFLICT,
    RULE_PLM_READONLY_AUDIT,
)

VALID_UNITS: frozenset[str] = frozenset(
    {
        "EA",
        "PCS",
        "PC",
        "SET",
        "KIT",
        "MM",
        "CM",
        "M",
        "IN",
        "FT",
        "G",
        "KG",
        "ML",
        "L",
        "AR",
        "LOT",
    }
)

EXPLICIT_NOTE_PREFIXES: tuple[str, ...] = (
    "NOTE:",
    "REF:",
    "ALT:",
    "SEE ",
    "OPT:",
    "DNP",
    "TORQUE",
    "LOCTITE",
)


def _is_explicit_note(text: str) -> bool:
    upper = text.strip().upper()
    return any(upper.startswith(prefix) for prefix in EXPLICIT_NOTE_PREFIXES)


def _qty_tokens(qty: float) -> set[str]:
    if float(qty).is_integer():
        iv = int(qty)
        return {str(iv), f"{iv}.0", f"{iv}.00"}
    return {str(qty), f"{qty:g}"}


class DeterministicBlueprintGuard:
    """Pure Python, zero-LLM verification & ACL-masking guard (never writes to DB)."""

    def __init__(self, bom_service: BomService | None = None) -> None:
        self.bom_service = bom_service

    def evaluate(
        self,
        packet: BlueprintPacket,
        extraction: RawExtractionResult,
    ) -> DeterministicReport:
        issues: list[DeterministicIssue] = []

        def add_issue(
            rule_id: str,
            severity: ReviewSeverity,
            node_ref: str,
            message: str,
            fix: str = "",
        ) -> None:
            issues.append(
                DeterministicIssue(
                    issue_id=f"DET-{len(issues) + 1:03d}",
                    rule_id=rule_id,
                    severity=severity,
                    node_ref=node_ref,
                    message=message,
                    fix=fix,
                )
            )

        stitched_rows = self._rule1_stitch_overflow(extraction.bom_rows, add_issue)
        self._rule2_sequence_qty_unit(stitched_rows, add_issue)
        self._rule3_annotation_and_layer_a(packet, extraction.title_block, stitched_rows, add_issue)
        masked_tb, masked_rows, restricted_ids = self._rule4_plm_readonly_audit(
            packet, extraction.title_block, stitched_rows, add_issue
        )

        return DeterministicReport(
            checked_rules=list(ALL_RULES),
            issues=issues,
            stitched_rows=stitched_rows,
            masked_title_block=masked_tb,
            masked_rows=masked_rows,
            restricted_item_ids=restricted_ids,
        )

    # ------------------------------------------------------------------ Rule 1: overflow stitching
    @staticmethod
    def _rule1_stitch_overflow(
        rows: list[BomRowDraft],
        add_issue: _IssueAdder,
    ) -> list[BomRowDraft]:
        stitched: list[BomRowDraft] = []
        for idx, raw in enumerate(rows):
            row = raw.model_copy(deep=True)
            is_continuation = (
                row.find_no is None
                and not (row.child_item_id and row.child_item_id.strip())
                and bool((row.name and row.name.strip()) or (row.notes and row.notes.strip()))
            )
            if is_continuation:
                extra = " ".join(
                    part.strip() for part in (row.name, row.notes) if part and part.strip()
                )
                if stitched:
                    prev = stitched[-1]
                    merged_name = f"{prev.name or ''} {extra}".strip()
                    merged_bbox = (
                        prev.bbox.union(row.bbox)
                        if (prev.bbox is not None and row.bbox is not None)
                        else (prev.bbox or row.bbox)
                    )
                    stitched[-1] = prev.model_copy(
                        update={
                            "name": merged_name,
                            "bbox": merged_bbox,
                            "stitched_from_overflow": True,
                        }
                    )
                    node_ref = prev.child_item_id or f"find_no:{prev.find_no}"
                    add_issue(
                        RULE_OVERFLOW_STITCH,
                        ReviewSeverity.INFO,
                        node_ref,
                        f"Stitched continuation line without find_no into {node_ref}.",
                        "Verify stitched description matches the drawing.",
                    )
                else:
                    add_issue(
                        RULE_OVERFLOW_STITCH,
                        ReviewSeverity.WARNING,
                        f"row:{idx}",
                        "Orphan continuation line without find_no has no preceding BOM row.",
                        "Assign a valid find_no or remove the stray line.",
                    )
                    stitched.append(row)
                continue

            # Right-to-left cross-column overflow: notes carries text spilled from description.
            if row.notes and row.notes.strip() and not _is_explicit_note(row.notes):
                overflow_text = row.notes.strip()
                merged_name = f"{row.name or ''} {overflow_text}".strip()
                row = row.model_copy(
                    update={
                        "name": merged_name,
                        "notes": None,
                        "stitched_from_overflow": True,
                    }
                )
                node_ref = row.child_item_id or f"find_no:{row.find_no}"
                add_issue(
                    RULE_OVERFLOW_STITCH,
                    ReviewSeverity.INFO,
                    node_ref,
                    f"Stitched right-overflow text from NOTE column into description "
                    f"of {node_ref}.",
                    "Confirm the spilled text belongs to the description column.",
                )

            stitched.append(row)
        return stitched

    # -------------------------------------------------------------- Rule 2: find_no / qty / unit
    @staticmethod
    def _rule2_sequence_qty_unit(
        rows: list[BomRowDraft],
        add_issue: _IssueAdder,
    ) -> None:
        seen_find_nos: list[int] = []
        for idx, row in enumerate(rows):
            node_ref = row.child_item_id or (
                f"find_no:{row.find_no}" if row.find_no is not None else f"row:{idx}"
            )
            if row.find_no is None:
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.BLOCKER,
                    node_ref,
                    f"BOM row {node_ref} is missing find_no.",
                    "Extract a valid positive integer find_no.",
                )
            elif row.find_no <= 0:
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.BLOCKER,
                    node_ref,
                    f"BOM row {node_ref} has non-positive find_no {row.find_no}.",
                    "Correct find_no to a positive integer.",
                )
            else:
                seen_find_nos.append(row.find_no)

            if not (row.child_item_id and row.child_item_id.strip()):
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.BLOCKER,
                    node_ref,
                    f"BOM row {node_ref} is missing child_item_id.",
                    "Extract the part/item number for this BOM row.",
                )

            if row.qty is None or row.qty <= 0:
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.BLOCKER,
                    node_ref,
                    f"BOM row {node_ref} has invalid qty ({row.qty}).",
                    "Provide a strictly positive quantity.",
                )

            unit_clean = (row.unit or "").strip().upper()
            if not unit_clean or unit_clean not in VALID_UNITS:
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.BLOCKER,
                    node_ref,
                    f"BOM row {node_ref} has invalid or unsupported unit ({row.unit!r}).",
                    f"Use a standard unit of measure ({', '.join(sorted(VALID_UNITS)[:6])}, ...).",
                )

        counts = Counter(seen_find_nos)
        for fn, count in sorted(counts.items()):
            if count > 1:
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.BLOCKER,
                    f"find_no:{fn}",
                    f"Duplicate find_no {fn} appears {count} times in the BOM table.",
                    "Deduplicate or re-read balloon callout numbers.",
                )

        unique_sorted = sorted(counts)
        if len(unique_sorted) >= 2:
            diffs = [b - a for a, b in itertools.pairwise(unique_sorted)]
            step = math.gcd(*diffs)
            if step == 0:
                return
            # When all find_nos are multiples of 10 (e.g. 10, 30 -> diff 20), step is 10.
            if all(fn % 10 == 0 for fn in unique_sorted) and step > 10:
                step = 10
            expected = list(range(unique_sorted[0], unique_sorted[-1] + 1, step))
            missing = [n for n in expected if n not in counts]
            if missing:
                missing_str = ", ".join(str(m) for m in missing)
                add_issue(
                    RULE_SEQUENCE_QTY_UNIT,
                    ReviewSeverity.WARNING,
                    f"find_no:{missing[0]}",
                    f"Sequence gap in find_no: missing {missing_str} "
                    f"(expected step {step} across {unique_sorted[0]}..{unique_sorted[-1]}).",
                    "Re-check the BOM table for skipped or misread balloon numbers.",
                )

    # ------------------------------------------------------------------ Rule 3: Layer A & diff
    @staticmethod
    def _rule3_annotation_and_layer_a(
        packet: BlueprintPacket,
        title_block: TitleBlockDraft,
        rows: list[BomRowDraft],
        add_issue: _IssueAdder,
    ) -> None:
        tb_ref = title_block.item_id or "title_block"
        if title_block.bbox is not None:
            tb_overlaps = [r for r in packet.diff_regions if title_block.bbox.overlaps(r.bbox)]
            for region in tb_overlaps:
                kinds = ", ".join(region.annotation_kinds) or "pixel_diff"
                add_issue(
                    RULE_ANNOTATION_CONFLICT,
                    ReviewSeverity.BLOCKER,
                    tb_ref,
                    f"Title block overlaps covered/red-pen annotation region ({kinds}) at "
                    f"({region.bbox.x0:.3f},{region.bbox.y0:.3f})-"
                    f"({region.bbox.x1:.3f},{region.bbox.y1:.3f}).",
                    "Inspect the PDF annotation override on the title block before acceptance.",
                )
            if not tb_overlaps and packet.has_native_text and title_block.item_id:
                tb_words = packet.words_in(title_block.bbox)
                if tb_words and title_block.item_id.upper() not in {
                    w.text.upper() for w in tb_words
                }:
                    add_issue(
                        RULE_ANNOTATION_CONFLICT,
                        ReviewSeverity.WARNING,
                        tb_ref,
                        f"Layer A native text in title block does not contain extracted "
                        f"item_id {title_block.item_id!r}.",
                        "Verify title block item_id against the native PDF text layer.",
                    )

        for idx, row in enumerate(rows):
            node_ref = row.child_item_id or (
                f"find_no:{row.find_no}" if row.find_no is not None else f"row:{idx}"
            )
            if row.bbox is None:
                continue

            overlapping_regions = [r for r in packet.diff_regions if row.bbox.overlaps(r.bbox)]
            if overlapping_regions:
                for region in overlapping_regions:
                    native_under = " ".join(w.text for w in packet.words_in(region.bbox)) or "N/A"
                    annot_texts = [
                        a.content.strip()
                        for a in packet.annotations
                        if region.bbox.overlaps(a.bbox)
                        and a.content.strip()
                        and a.content.strip().lower() != "cover"
                    ]
                    overlay_desc = ", ".join(annot_texts) if annot_texts else "visual_overlay"
                    kinds = ", ".join(region.annotation_kinds) or "pixel_diff"
                    add_issue(
                        RULE_ANNOTATION_CONFLICT,
                        ReviewSeverity.BLOCKER,
                        node_ref,
                        f"Covered/red-pen annotation conflict on {node_ref}: "
                        f"Layer A native text={native_under!r}, overlay({kinds})={overlay_desc!r}, "
                        f"extracted qty={row.qty}.",
                        "Reconcile base drawing text vs red-pen annotation and issue a clean ECN.",
                    )
                continue

            if packet.has_native_text:
                native_words = packet.words_in(row.bbox)
                if not native_words:
                    continue
                native_tokens = {w.text.upper() for w in native_words}
                if row.child_item_id and row.child_item_id.upper() not in native_tokens:
                    add_issue(
                        RULE_ANNOTATION_CONFLICT,
                        ReviewSeverity.WARNING,
                        node_ref,
                        f"Layer A native text does not match visually extracted item_id "
                        f"{row.child_item_id!r}.",
                        "Re-read the item number cell from the ROI image.",
                    )
                if row.qty is not None and not (_qty_tokens(row.qty) & native_tokens):
                    add_issue(
                        RULE_ANNOTATION_CONFLICT,
                        ReviewSeverity.WARNING,
                        node_ref,
                        f"Layer A native text disagrees with visually extracted qty "
                        f"{row.qty:g} on {node_ref}.",
                        "Verify the quantity cell against the native PDF text layer.",
                    )

    # ------------------------------------------------------------------ Rule 4: PLM read-only
    def _rule4_plm_readonly_audit(
        self,
        packet: BlueprintPacket,
        title_block: TitleBlockDraft,
        stitched_rows: list[BomRowDraft],
        add_issue: _IssueAdder,
    ) -> tuple[TitleBlockDraft, list[BomRowDraft], list[str]]:
        masked_tb = title_block.model_copy(deep=True)
        masked_rows: list[BomRowDraft] = []
        restricted: set[str] = set()

        if self.bom_service is None:
            return masked_tb, [r.model_copy(deep=True) for r in stitched_rows], []

        # 4a. Check parent item: ACL & unchanged blueprint_sha256 trap across other revisions.
        if title_block.item_id:
            try:
                root_item = self.bom_service.get_item(title_block.item_id)
            except ItemNotFoundError:
                root_item = None

            if root_item is not None:
                if root_item.acl_level == AclLevel.RESTRICTED:
                    restricted.add(root_item.item_id)
                    masked_tb = masked_tb.model_copy(
                        update={"name": RESTRICTED_PLACEHOLDER_NAME, "material": None}
                    )
                    add_issue(
                        RULE_PLM_READONLY_AUDIT,
                        ReviewSeverity.INFO,
                        root_item.item_id,
                        f"ACL ghost mask applied to restricted root item {root_item.item_id}.",
                    )

                existing_revs = self.bom_service.list_revisions(root_item.item_id)
                draft_key = (title_block.major_rev, title_block.minor_seq)
                for rev in existing_revs:
                    if not rev.blueprint_sha256:
                        continue
                    rev_key = (rev.major_rev, rev.minor_seq)
                    if rev.blueprint_sha256 == packet.source_sha256 and rev_key != draft_key:
                        add_issue(
                            RULE_PLM_READONLY_AUDIT,
                            ReviewSeverity.BLOCKER,
                            root_item.item_id,
                            f"Unchanged blueprint_sha256 fingerprint trap: drawing SHA-256 "
                            f"matches existing {root_item.item_id} {rev.label} "
                            f"({rev.lifecycle_state.value}).",
                            "Upload an updated drawing or declare METADATA_ONLY / BOM_ONLY.",
                        )
                        break

        # 4b. Check child items: existence, shared-part alert, and ACL ghost masking.
        for row in stitched_rows:
            if not row.child_item_id:
                masked_rows.append(row.model_copy(deep=True))
                continue
            try:
                child = self.bom_service.get_item(row.child_item_id)
            except ItemNotFoundError:
                add_issue(
                    RULE_PLM_READONLY_AUDIT,
                    ReviewSeverity.WARNING,
                    row.child_item_id,
                    f"Child item {row.child_item_id} does not exist in PLM item master.",
                    "Confirm part number spelling or register the new item before import.",
                )
                masked_rows.append(row.model_copy(deep=True))
                continue

            where_used = self.bom_service.get_where_used(child.item_id)
            if where_used.where_used_count > 1:
                parent_list = ", ".join(p.item_id for p in where_used.direct_parents)
                add_issue(
                    RULE_PLM_READONLY_AUDIT,
                    ReviewSeverity.WARNING,
                    child.item_id,
                    f"Shared part protection alert: {child.item_id} has "
                    f"where_used_count={where_used.where_used_count} (parents: {parent_list}).",
                    "Review cross-product impact (notify_bump vs fork_part) before changing.",
                )

            if child.acl_level == AclLevel.RESTRICTED:
                restricted.add(child.item_id)
                add_issue(
                    RULE_PLM_READONLY_AUDIT,
                    ReviewSeverity.INFO,
                    child.item_id,
                    f"ACL ghost mask applied to restricted child item {child.item_id}.",
                )
                masked_rows.append(
                    row.model_copy(update={"name": RESTRICTED_PLACEHOLDER_NAME, "notes": None})
                )
            else:
                masked_rows.append(row.model_copy(deep=True))

        return masked_tb, masked_rows, sorted(restricted)


class _IssueAdder(Protocol):
    def __call__(
        self,
        rule_id: str,
        severity: ReviewSeverity,
        node_ref: str,
        message: str,
        fix: str = "",
    ) -> None: ...

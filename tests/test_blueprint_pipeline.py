"""100% offline unit & integration tests for the scanned-PDF dual-layer blueprint pipeline.

Uses in-memory SQLite, mock VLM/reviewer providers, and real PDFs generated in examples/blueprints/.
Also verifies strict read-only guarantees against packages/core/bom/ (zero PLM DB writes).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from opendatum.blueprint.deterministic_guard import (
    ALL_RULES,
    RULE_ANNOTATION_CONFLICT,
    RULE_OVERFLOW_STITCH,
    RULE_PLM_READONLY_AUDIT,
    RULE_SEQUENCE_QTY_UNIT,
    DeterministicBlueprintGuard,
)
from opendatum.blueprint.extractor import BlueprintExtractor
from opendatum.blueprint.ingest import deskew_image, ingest_pdf
from opendatum.blueprint.orchestrator import BlueprintOrchestrator, build_review_target
from opendatum.blueprint.perspectives import BLUEPRINT_PERSPECTIVES
from opendatum.blueprint.schemas import (
    BBox,
    BomRowDraft,
    RawExtractionResult,
    RoiName,
    TitleBlockDraft,
)
from opendatum.bom.models import BomEdge, EcnRecord, Item, ItemRevision, PinLedger, Supplier
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME
from opendatum.bom.service import BomService
from opendatum.cache.store import InferenceCache, ModelRequest, ModelResponse
from opendatum.db import Base, create_db_engine
from opendatum.review.breaker import MAX_EXTRA_PROMPT_CHARS
from opendatum.review.engine import AdversarialReviewEngine
from opendatum.review.routing import HeterogeneousRouter
from opendatum.review.schemas import ReviewSeverity, ScaleTier, VerdictStatus

REPO_ROOT = Path(__file__).resolve().parent.parent
BLUEPRINTS_DIR = REPO_ROOT / "examples" / "blueprints"
CLEAN_PDF = BLUEPRINTS_DIR / "asm_arm_101_a1_clean.pdf"
TRAP_PDF = BLUEPRINTS_DIR / "asm_exo_100_a1_trap.pdf"


def _load_generator_module() -> Any:
    path = REPO_ROOT / "scripts" / "generate_demo_blueprints.py"
    spec = importlib.util.spec_from_file_location("demo_blueprints_gen", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


GEN = _load_generator_module()


class MockVlmProvider:
    def __init__(
        self,
        handler: Callable[[ModelRequest], ModelResponse],
        *,
        family: str = "google",
        model_id: str = "gemini-vlm-t2",
        tier: int = 2,
    ) -> None:
        self.family = family
        self.model_id = model_id
        self.tier = tier
        self._handler = handler
        self.calls: list[ModelRequest] = []

    def extract(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        return self._handler(request)


class MockReviewer:
    def __init__(
        self,
        family: str,
        model_id: str,
        tier: int,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> None:
        self.family = family
        self.model_id = model_id
        self.tier = tier
        self._handler = handler
        self.calls: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        return self._handler(request)


def _bbox(rect: tuple[float, float, float, float]) -> BBox:
    return BBox(x0=rect[0], y0=rect[1], x1=rect[2], y1=rect[3])


def _clean_extraction() -> RawExtractionResult:
    spec = GEN.build_clean_spec()
    rows = [
        BomRowDraft(
            find_no=int(line.find_no),
            child_item_id=line.item_id,
            name=line.description,
            qty=float(line.qty),
            unit=line.unit,
            notes=line.note or None,
            bbox=_bbox(GEN.line_rect(idx)),
        )
        for idx, line in enumerate(spec.lines)
    ]
    return RawExtractionResult(
        title_block=TitleBlockDraft(
            item_id=spec.item_id,
            major_rev="A",
            minor_seq=1,
            name=spec.name,
            material=spec.material,
            bbox=_bbox(GEN.title_block_rect()),
        ),
        bom_rows=rows,
    )


def _trap_extraction() -> RawExtractionResult:
    spec = GEN.build_trap_spec()
    rows: list[BomRowDraft] = []
    for idx, line in enumerate(spec.lines):
        # Simulate VLM reading the flattened red-pen overlay ("4") on line 3.
        qty_str = "4" if idx == 3 else line.qty
        rows.append(
            BomRowDraft(
                find_no=int(line.find_no) if line.find_no else None,
                child_item_id=line.item_id or None,
                name=line.description or None,
                qty=float(qty_str) if qty_str else None,
                unit=line.unit or None,
                notes=line.note or None,
                bbox=_bbox(GEN.line_rect(idx)),
            )
        )
    return RawExtractionResult(
        title_block=TitleBlockDraft(
            item_id=spec.item_id,
            major_rev="A",
            minor_seq=1,
            name=spec.name,
            material=spec.material,
            bbox=_bbox(GEN.title_block_rect()),
        ),
        bom_rows=rows,
    )


def _plm_db_snapshot(session: Session) -> dict[str, list[tuple[Any, ...]]]:
    """Capture complete state of every PLM table to prove zero database writes."""
    return {
        "suppliers": [
            (s.supplier_id, s.name)
            for s in session.scalars(select(Supplier).order_by(Supplier.supplier_id)).all()
        ],
        "items": [
            (i.item_id, i.name, i.acl_level.value)
            for i in session.scalars(select(Item).order_by(Item.item_id)).all()
        ],
        "item_revisions": [
            (r.id, r.item_id, r.major_rev, r.minor_seq, r.lifecycle_state.value, r.blueprint_sha256)
            for r in session.scalars(select(ItemRevision).order_by(ItemRevision.id)).all()
        ],
        "bom_edges": [
            (e.id, e.parent_rev_id, e.child_item_id, e.find_no, e.qty)
            for e in session.scalars(select(BomEdge).order_by(BomEdge.id)).all()
        ],
        "pin_ledger": [
            (p.id, p.pin_code, p.snapshot_hash)
            for p in session.scalars(select(PinLedger).order_by(PinLedger.id)).all()
        ],
        "ecn_records": [
            (e.id, e.ecn_id, e.status)
            for e in session.scalars(select(EcnRecord).order_by(EcnRecord.id)).all()
        ],
    }


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as db_session:
        yield db_session
    engine.dispose()


@pytest.fixture
def demo_bom(session: Session) -> BomService:
    svc = BomService(session)
    svc.import_demo_dataset()
    session.commit()
    return svc


# --------------------------------------------------------------------------- generator & ingest
def test_demo_blueprints_exist_and_are_idempotent(tmp_path: Path) -> None:
    assert CLEAN_PDF.is_file()
    assert TRAP_PDF.is_file()
    first = GEN.generate_all(tmp_path)
    assert all(first.values())
    second = GEN.generate_all(tmp_path)
    assert not any(second.values())
    assert (tmp_path / CLEAN_PDF.name).read_bytes() == CLEAN_PDF.read_bytes()
    assert (tmp_path / TRAP_PDF.name).read_bytes() == TRAP_PDF.read_bytes()


def test_ingest_clean_pdf_grid_rois_and_no_diff() -> None:
    packet = ingest_pdf(CLEAN_PDF)
    assert packet.source_sha256 == hashlib.sha256(CLEAN_PDF.read_bytes()).hexdigest()
    assert packet.has_native_text is True
    assert packet.annotations == []
    assert packet.diff_regions == []
    assert packet.skew_angle_deg == 0.0

    tb_roi = packet.roi(RoiName.TITLE_BLOCK)
    bom_roi = packet.roi(RoiName.BOM_TABLE)
    assert tb_roi is not None and tb_roi.strategy == "grid_contour"
    assert bom_roi is not None and bom_roi.strategy == "grid_contour"
    assert len(tb_roi.png_bytes) > 1000 and len(bom_roi.png_bytes) > 1000
    assert tb_roi.bbox.overlaps(_bbox(GEN.title_block_rect()), min_ratio=0.8)
    assert bom_roi.bbox.overlaps(_bbox(GEN.bom_table_rect(GEN.build_clean_spec())), min_ratio=0.8)
    # Round-trip local_to_page matches the ROI's page bbox.
    mapped = bom_roi.local_to_page(BBox(x0=0.0, y0=0.0, x1=1.0, y1=1.0))
    assert mapped == bom_roi.bbox


def test_ingest_trap_pdf_detects_annotation_pixel_diff() -> None:
    packet = ingest_pdf(TRAP_PDF)
    assert len(packet.annotations) == 2
    assert {a.kind for a in packet.annotations} == {"Square", "FreeText"}
    assert len(packet.diff_regions) == 1

    region = packet.diff_regions[0]
    assert region.changed_pixels > 50
    assert region.mean_delta > 100.0
    assert set(region.annotation_kinds) == {"Square", "FreeText"}
    # Diff region sits squarely on line 3 (PRT-BRG-608ZZ) QTY cell.
    qty_cell = _bbox(GEN.cell_rect(3, "QTY"))
    assert region.bbox.overlaps(qty_cell)


def test_ingest_quadrant_fallback_on_gridless_pdf() -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)
    page.insert_text(pymupdf.Point(750, 740), "ASM-FALLBACK REV A.1", fontsize=12)
    pdf_bytes = doc.tobytes()
    doc.close()

    packet = ingest_pdf(pdf_bytes, source_name="gridless.pdf")
    tb_roi = packet.roi(RoiName.TITLE_BLOCK)
    bom_roi = packet.roi(RoiName.BOM_TABLE)
    assert tb_roi is not None and tb_roi.strategy == "quadrant_fallback"
    assert bom_roi is not None and bom_roi.strategy == "quadrant_fallback"
    assert tb_roi.bbox.x0 >= 0.5 and tb_roi.bbox.y0 >= 0.7
    assert bom_roi.bbox.x0 >= 0.45 and bom_roi.bbox.y1 <= 0.7


def test_deskew_corrects_rotated_sheet() -> None:
    img = np.full((600, 900, 3), 255, dtype=np.uint8)
    for y in range(100, 501, 100):
        cv2.line(img, (80, y), (820, y), (0, 0, 0), 2)
    rot = cv2.getRotationMatrix2D((450.0, 300.0), -3.5, 1.0)
    skewed = cv2.warpAffine(img, rot, (900, 600), borderValue=(255, 255, 255))

    _, angle, inv = deskew_image(skewed)
    assert 2.0 <= abs(angle) <= 5.0
    assert inv != (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)


# --------------------------------------------------------------------------- extractor & caching
def test_extractor_sends_only_rois_and_replays_from_cache(session: Session) -> None:
    packet = ingest_pdf(CLEAN_PDF)
    extraction = _clean_extraction()
    provider = MockVlmProvider(
        lambda _: ModelResponse(
            payload=extraction.model_dump_json(), input_tokens=200, output_tokens=90
        )
    )
    cache = InferenceCache(session)
    extractor = BlueprintExtractor(provider, cache)

    first = extractor.extract(packet)
    assert first.cache_hit is False and first.tokens_spent == 290
    assert len(provider.calls) == 1
    assert provider.calls[0].attachments == tuple(roi.png_bytes for roi in packet.rois)

    # Identical call replays at zero token cost.
    second = extractor.extract(packet)
    assert second.cache_hit is True and second.tokens_spent == 0
    assert len(provider.calls) == 1

    # Supplying extra_prompt injects retry_guidance and misses cache.
    third = extractor.extract(packet, extra_prompt="Fix qty on find_no 20.")
    assert third.cache_hit is False
    assert len(provider.calls) == 2
    assert "Fix qty on find_no 20." in provider.calls[1].user_prompt


# --------------------------------------------------------------------------- deterministic guard
def test_deterministic_guard_all_4_rules_on_trap_pdf(demo_bom: BomService) -> None:
    packet = ingest_pdf(TRAP_PDF)
    guard = DeterministicBlueprintGuard(demo_bom)
    report = guard.evaluate(packet, _trap_extraction())

    assert report.checked_rules == list(ALL_RULES)

    # Rule 1: both continuation line (ASM-EXO-KNEE) and right-overflow note (PRT-BRG-608ZZ) stitched
    by_child = {r.child_item_id: r for r in report.stitched_rows}
    assert len(report.stitched_rows) == 4  # 5 raw lines -> 4 stitched rows
    assert by_child["ASM-EXO-KNEE"].stitched_from_overflow is True
    assert "W/ CARBON STRUT OPTION" in (by_child["ASM-EXO-KNEE"].name or "")
    assert by_child["PRT-BRG-608ZZ"].stitched_from_overflow is True
    assert by_child["PRT-BRG-608ZZ"].name == "DEEP GROOVE BALL BEARING 8X22X7"
    assert by_child["PRT-BRG-608ZZ"].notes is None
    assert len(report.issues_for(RULE_OVERFLOW_STITCH)) == 2

    # Rule 2: find_no gap (10, 20, 40, 50 -> missing 30)
    seq_issues = report.issues_for(RULE_SEQUENCE_QTY_UNIT)
    assert any("missing 30" in i.message for i in seq_issues)

    # Rule 3: covered red-pen annotation conflict on PRT-BRG-608ZZ (BLOCKER)
    annot_issues = report.issues_for(RULE_ANNOTATION_CONFLICT)
    assert any(
        i.severity == ReviewSeverity.BLOCKER and i.node_ref == "PRT-BRG-608ZZ"
        for i in annot_issues
    )

    # Rule 4: shared part warning on PRT-BRG-608ZZ & ACL ghost mask on ASM-SEC-FW
    plm_issues = report.issues_for(RULE_PLM_READONLY_AUDIT)
    assert any("Shared part" in i.message and i.node_ref == "PRT-BRG-608ZZ" for i in plm_issues)
    assert report.restricted_item_ids == ["ASM-SEC-FW"]

    masked_by_id = {r.child_item_id: r for r in report.masked_rows}
    assert masked_by_id["ASM-SEC-FW"].name == RESTRICTED_PLACEHOLDER_NAME
    assert masked_by_id["ASM-SEC-FW"].notes is None

    # Confidential string must NEVER appear in the ReviewTarget sent to downstream LLMs.
    target = build_review_target(packet, report)
    assert "SECRET TORQUE SENSOR PACK" not in target.subject
    assert all("SECRET TORQUE SENSOR PACK" not in f.statement for f in target.deterministic_facts)
    assert RESTRICTED_PLACEHOLDER_NAME in target.subject


def test_deterministic_guard_catches_unchanged_blueprint_sha256_trap(
    demo_bom: BomService, session: Session
) -> None:
    packet = ingest_pdf(CLEAN_PDF)
    # Seed PRT-LNK-UPPER A.1 with the exact SHA-256 of CLEAN_PDF to test the fingerprint trap.
    rev_a = demo_bom.get_revision("PRT-LNK-UPPER", "A", 1)
    rev_a.blueprint_sha256 = packet.source_sha256
    session.commit()

    extraction = RawExtractionResult(
        title_block=TitleBlockDraft(
            item_id="PRT-LNK-UPPER",
            major_rev="B",
            minor_seq=1,
            name="CNC Aluminum Upper Arm Link",
        ),
        bom_rows=[],
    )
    report = DeterministicBlueprintGuard(demo_bom).evaluate(packet, extraction)
    plm_issues = report.issues_for(RULE_PLM_READONLY_AUDIT)
    assert any(
        i.severity == ReviewSeverity.BLOCKER
        and "blueprint_sha256" in i.message
        and i.node_ref == "PRT-LNK-UPPER"
        for i in plm_issues
    )


def test_deterministic_guard_catches_duplicates_bad_qty_unit_and_layer_a_mismatch(
    demo_bom: BomService,
) -> None:
    packet = ingest_pdf(CLEAN_PDF)
    bad = RawExtractionResult(
        title_block=TitleBlockDraft(
            item_id="ASM-ARM-101", major_rev="A", minor_seq=1, bbox=_bbox(GEN.title_block_rect())
        ),
        bom_rows=[
            BomRowDraft(
                find_no=10,
                child_item_id="ASM-ARM-BASE",
                name="Base",
                qty=99,  # Layer A native text on line 0 says qty 1
                unit="EA",
                bbox=_bbox(GEN.line_rect(0)),
            ),
            BomRowDraft(
                find_no=10,  # duplicate find_no
                child_item_id="PRT-UNKNOWN-999",
                name="Unknown",
                qty=-2,  # invalid qty
                unit="BOGUS",  # invalid unit
            ),
        ],
    )
    report = DeterministicBlueprintGuard(demo_bom).evaluate(packet, bad)
    seq = report.issues_for(RULE_SEQUENCE_QTY_UNIT)
    assert any("Duplicate find_no 10" in i.message for i in seq)
    assert any("invalid qty" in i.message for i in seq)
    assert any("invalid or unsupported unit" in i.message for i in seq)
    assert any(
        "Layer A native text disagrees" in i.message
        for i in report.issues_for(RULE_ANNOTATION_CONFLICT)
    )
    assert any(
        "does not exist in PLM" in i.message for i in report.issues_for(RULE_PLM_READONLY_AUDIT)
    )


# --------------------------------------------------------------------------- end-to-end pipeline
def _make_orchestrator(
    session: Session,
    bom_service: BomService,
    vlm_handler: Callable[[ModelRequest], ModelResponse],
    reviewer_handler: Callable[[ModelRequest], ModelResponse],
) -> tuple[BlueprintOrchestrator, MockVlmProvider, MockReviewer]:
    cache = InferenceCache(session)
    vlm = MockVlmProvider(vlm_handler, family="google", model_id="gemini-vlm-t2", tier=2)
    reviewer_t3 = MockReviewer("anthropic", "claude-reason-t3", 3, reviewer_handler)
    google_t2 = MockReviewer(
        "google",
        "gemini-vlm-t2",
        2,
        lambda _: ModelResponse(payload=json.dumps({"findings": []})),
    )
    router = HeterogeneousRouter([google_t2, reviewer_t3], cache)
    review_engine = AdversarialReviewEngine(router, BLUEPRINT_PERSPECTIVES)
    orchestrator = BlueprintOrchestrator(
        extractor=BlueprintExtractor(vlm, cache),
        guard=DeterministicBlueprintGuard(bom_service),
        review_engine=review_engine,
    )
    return orchestrator, vlm, reviewer_t3


def test_e2e_pass_contested_reject_and_zero_plm_db_writes(
    session: Session, demo_bom: BomService
) -> None:
    baseline_db = _plm_db_snapshot(session)

    # 1. Clean PDF -> PASS (green)
    clean_json = _clean_extraction().model_dump_json()
    orch_pass, vlm_pass, rev_pass = _make_orchestrator(
        session,
        demo_bom,
        lambda _: ModelResponse(payload=clean_json, input_tokens=150, output_tokens=60),
        lambda _: ModelResponse(
            payload=json.dumps({"findings": []}), input_tokens=90, output_tokens=20
        ),
    )
    bundle_pass = orch_pass.verify(CLEAN_PDF)
    assert bundle_pass.verdict == VerdictStatus.PASS
    assert bundle_pass.light == "green"
    assert bundle_pass.escalate_to_human is False
    assert bundle_pass.circuit_breaker_tripped is False
    assert len(bundle_pass.attempts) == 1
    assert len(vlm_pass.calls) == 1
    assert len(rev_pass.calls) == 2  # ASSEMBLY tier -> Extraction Skeptic + PLM Config Guard

    # 2. Clean PDF with a failing 3rd lens (HIGH_RISK) -> CONTESTED (yellow), never silently skipped
    def failing_hallucination_lens(req: ModelRequest) -> ModelResponse:
        if req.params.get("perspective") == "Hallucination Guard":
            return ModelResponse(payload="NOT-JSON", input_tokens=20, output_tokens=5)
        return ModelResponse(payload=json.dumps({"findings": []}), input_tokens=20, output_tokens=5)

    orch_contested, _, _ = _make_orchestrator(
        session,
        demo_bom,
        lambda _: ModelResponse(payload=clean_json, input_tokens=100, output_tokens=40),
        failing_hallucination_lens,
    )
    # HIGH_RISK activates Hallucination Guard (uncached); first two lenses replay from cache!
    bundle_contested = orch_contested.verify(CLEAN_PDF, scale_tier=ScaleTier.HIGH_RISK)
    assert bundle_contested.verdict == VerdictStatus.CONTESTED
    assert bundle_contested.light == "yellow"
    assert bundle_contested.escalate_to_human is True
    assert bundle_contested.circuit_breaker_tripped is False
    failed = bundle_contested.final_verdict.failed_perspectives
    assert len(failed) == 1 and failed[0].perspective == "Hallucination Guard"

    # 3. Trap PDF -> 2 consecutive REJECTs -> Circuit Breaker tripped (red) + zero ACL leakage
    trap_json = _trap_extraction().model_dump_json()
    orch_reject, vlm_reject, rev_reject = _make_orchestrator(
        session,
        demo_bom,
        lambda _: ModelResponse(payload=trap_json, input_tokens=180, output_tokens=80),
        lambda _: ModelResponse(
            payload=json.dumps({"findings": []}), input_tokens=100, output_tokens=25
        ),
    )
    bundle_reject = orch_reject.verify(TRAP_PDF)
    assert bundle_reject.verdict == VerdictStatus.REJECT
    assert bundle_reject.light == "red"
    assert bundle_reject.circuit_breaker_tripped is True
    assert bundle_reject.escalate_to_human is True
    assert len(bundle_reject.attempts) == 2
    assert bundle_reject.attempts[0].extra_prompt is None
    retry_prompt = bundle_reject.attempts[1].extra_prompt
    assert retry_prompt is not None and len(retry_prompt) <= MAX_EXTRA_PROMPT_CHARS
    assert "PRT-BRG-608ZZ" in retry_prompt
    assert len(vlm_reject.calls) == 2
    # Restricted name MUST NEVER appear in any reviewer prompt!
    assert rev_reject.calls
    for call in rev_reject.calls:
        assert "SECRET TORQUE SENSOR PACK" not in call.user_prompt
        assert RESTRICTED_PLACEHOLDER_NAME in call.user_prompt

    # 4. Retry recovery: Attempt 1 REJECT (bad qty), Attempt 2 fixes via extra_prompt -> PASS
    bad_first = _clean_extraction()
    bad_first.bom_rows[0] = bad_first.bom_rows[0].model_copy(update={"qty": 0})
    attempt_counter = {"n": 0}

    def self_healing_vlm(req: ModelRequest) -> ModelResponse:
        attempt_counter["n"] += 1
        if "retry_guidance" in req.user_prompt:
            return ModelResponse(payload=clean_json, input_tokens=120, output_tokens=50)
        return ModelResponse(
            payload=bad_first.model_dump_json(), input_tokens=120, output_tokens=50
        )

    orch_heal, _, _ = _make_orchestrator(
        session,
        demo_bom,
        self_healing_vlm,
        lambda _: ModelResponse(
            payload=json.dumps({"findings": []}), input_tokens=50, output_tokens=10
        ),
    )
    # Give fresh bytes so cache doesn't replay bundle_pass's extraction call.
    clean_bytes_copy = CLEAN_PDF.read_bytes() + b"\n% test-retry-variant\n"
    bundle_healed = orch_heal.verify(clean_bytes_copy, source_name="retry_clean.pdf")
    assert bundle_healed.verdict == VerdictStatus.PASS
    assert bundle_healed.light == "green"
    assert bundle_healed.circuit_breaker_tripped is False
    assert len(bundle_healed.attempts) == 2
    assert bundle_healed.attempts[0].verdict.verdict == VerdictStatus.REJECT
    assert bundle_healed.attempts[1].verdict.verdict == VerdictStatus.PASS

    # 5. Strictly READ-ONLY guarantee: PLM BOM database tables had ZERO writes across all runs!
    assert _plm_db_snapshot(session) == baseline_db

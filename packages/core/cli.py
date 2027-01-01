"""Unified deterministic CLI gateway for OpenDatum (pure standard-library argparse).

Every subcommand supports ``--json`` structured output for thin-orchestration skills and
automation pipelines. Mutating BOM commands (``freeze``, ``revise``, ``pin``, ``release-tree``)
default to safe dry-run preview (rolling back after full deterministic validation) unless
``--confirm`` is explicitly passed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from opendatum.benchmark.charts import render_benchmark_markdown, render_benchmark_svg
from opendatum.benchmark.evaluator import DEFAULT_GOLDEN_PATH, run_full_benchmark
from opendatum.benchmark.naive_rag import DEFAULT_TOP_K
from opendatum.blueprint.deterministic_guard import DeterministicBlueprintGuard
from opendatum.blueprint.extractor import BlueprintExtractor
from opendatum.blueprint.ingest import DEFAULT_DPI, ingest_pdf
from opendatum.blueprint.orchestrator import BlueprintOrchestrator
from opendatum.blueprint.perspectives import BLUEPRINT_PERSPECTIVES
from opendatum.blueprint.schemas import (
    BBox,
    BlueprintPacket,
    BlueprintVerificationBundle,
    BomRowDraft,
    RawExtractionResult,
    RoiName,
    TitleBlockDraft,
)
from opendatum.bom import models as _bom_models  # noqa: F401
from opendatum.bom.enums import (
    BumpType,
    ChangeType,
    RevisionRule,
    SharedPartStrategy,
)
from opendatum.bom.exceptions import PlmDomainError, PlmValidationError
from opendatum.bom.models import Item
from opendatum.bom.service import BomService
from opendatum.cache import models as _cache_models  # noqa: F401
from opendatum.cache.store import InferenceCache, ModelRequest, ModelResponse
from opendatum.db import Base, create_db_engine
from opendatum.graphrag.impact import DEFAULT_LONG_LEAD_TIME_DAYS, EcnImpactAnalyzer
from opendatum.reporting.html_report import (
    render_blueprint_html,
    render_bom_ecn_html,
    write_html_report,
)
from opendatum.review.engine import AdversarialReviewEngine
from opendatum.review.routing import HeterogeneousRouter
from opendatum.review.schemas import ScaleTier

# Standard geometry matching examples/blueprints/ synthetic drawings for offline --mock-demo.
_DEMO_BOM_X0, _DEMO_BOM_X1, _DEMO_BOM_Y0, _DEMO_ROW_H = 0.56, 0.97, 0.05, 0.05
_DEMO_TB_BBOX = BBox(x0=0.62, y0=0.80, x1=0.97, y1=0.97)


def _demo_line_bbox(line_index: int) -> BBox:
    y0 = _DEMO_BOM_Y0 + (line_index + 1) * _DEMO_ROW_H
    return BBox(x0=_DEMO_BOM_X0, y0=y0, x1=_DEMO_BOM_X1, y1=y0 + _DEMO_ROW_H)


def _parse_revision_label(raw: str) -> tuple[str, int]:
    """Parse ``<MAJOR>.<MINOR>`` (e.g. ``A.1``, ``AA.2``)."""
    text = raw.strip()
    parts = text.split(".")
    if len(parts) != 2 or not parts[0].isalpha() or not parts[1].isdigit():
        raise PlmValidationError(
            f"Invalid revision {raw!r}; expected '<MAJOR>.<MINOR>' such as 'A.1'."
        )
    minor = int(parts[1])
    if minor < 1:
        raise PlmValidationError(f"Minor revision must be >= 1, got {minor}.")
    return parts[0].upper(), minor


class _MockDemoVlmProvider:
    family = "google"
    model_id = "mock-gemini-vlm-t2"
    tier = 2

    def __init__(self, packet: BlueprintPacket) -> None:
        self._packet = packet

    def extract(self, _request: ModelRequest) -> ModelResponse:
        draft = _build_mock_extraction(self._packet)
        return ModelResponse(
            payload=draft.model_dump_json(),
            input_tokens=180,
            output_tokens=85,
        )


class _MockDemoReviewer:
    def __init__(self, family: str, model_id: str, tier: int) -> None:
        self.family = family
        self.model_id = model_id
        self.tier = tier

    def complete(self, request: ModelRequest) -> ModelResponse:
        payload = json.loads(request.user_prompt)
        facts: list[dict[str, Any]] = payload.get("deterministic_facts", [])
        perspective = str(request.params.get("perspective", ""))
        findings: list[dict[str, Any]] = []

        if perspective == "Extraction Skeptic":
            for fact in facts:
                if fact.get("violated") and fact.get("severity") == "blocker":
                    findings.append(
                        {
                            "severity": "blocker",
                            "node_ref": fact.get("node_ref") or "title_block",
                            "violated_rule": "RULE_ANNOTATION_CONFLICT",
                            "message": (
                                "Red-pen overlay conflicts with Layer A native text; "
                                "blocking automated ingestion."
                            ),
                            "fix": (
                                "Reconcile base drawing vs annotation overlay and issue "
                                "a clean controlled revision."
                            ),
                            "fact_refs": [fact["fact_id"]],
                        }
                    )
                    break
        elif perspective == "PLM Config Guard":
            for fact in facts:
                stmt = str(fact.get("statement", ""))
                if fact.get("violated") and "Sequence gap" in stmt:
                    findings.append(
                        {
                            "severity": "warning",
                            "node_ref": fact.get("node_ref") or "find_no:30",
                            "violated_rule": "RULE_SEQUENCE_QTY_UNIT",
                            "message": "Balloon callout sequence gap detected in BOM table.",
                            "fix": "Audit missing balloon find_no before freezing BOM.",
                            "fact_refs": [fact["fact_id"]],
                        }
                    )
                elif fact.get("violated") and "Shared part" in stmt:
                    findings.append(
                        {
                            "severity": "warning",
                            "node_ref": fact.get("node_ref") or "PRT-BRG-608ZZ",
                            "violated_rule": "RULE_PLM_READONLY_AUDIT",
                            "message": (
                                "Shared component spans multiple product assemblies; "
                                "requires explicit notify_bump or fork_part decision."
                            ),
                            "fix": "Run ECN multi-level impact analysis before modifying.",
                            "fact_refs": [fact["fact_id"]],
                        }
                    )
        elif perspective == "Hallucination Guard" and any(f.get("violated") for f in facts):
            # Intentionally fabricate an ungrounded node reference so FactCheckingLeadJudge
            # demonstrates deterministic REJECT filtering in the Lead Judgment report.
            findings.append(
                {
                    "severity": "warning",
                    "node_ref": "PRT-PHANTOM-999",
                    "violated_rule": "UNGROUNDED_PART_SPECULATION",
                    "message": (
                        "Speculated hidden fastener PRT-PHANTOM-999 inside restricted assembly."
                    ),
                    "fix": "Verify phantom component.",
                    "fact_refs": [],
                }
            )

        return ModelResponse(
            payload=json.dumps({"findings": findings}),
            input_tokens=110,
            output_tokens=45,
        )


def _build_mock_extraction(packet: BlueprintPacket) -> RawExtractionResult:
    """Build deterministic mock VLM extraction for offline ``--mock-demo`` verification."""
    tokens = {w.text.upper() for w in packet.native_words}
    name_lower = packet.source_name.lower()

    if "asm_exo_100" in name_lower or ("ASM-EXO-100" in tokens and bool(packet.diff_regions)):
        return RawExtractionResult(
            title_block=TitleBlockDraft(
                item_id="ASM-EXO-100",
                major_rev="A",
                minor_seq=1,
                name="MODULAR ASSISTIVE EXOSKELETON UNIT",
                material="N/A ASSEMBLY",
                bbox=_DEMO_TB_BBOX,
            ),
            bom_rows=[
                BomRowDraft(
                    find_no=10,
                    child_item_id="ASM-EXO-HIP",
                    name="EXO HIP ACTUATOR MODULE",
                    qty=2.0,
                    unit="EA",
                    bbox=_demo_line_bbox(0),
                ),
                BomRowDraft(
                    find_no=20,
                    child_item_id="ASM-EXO-KNEE",
                    name="EXO KNEE LINKAGE MODULE",
                    qty=2.0,
                    unit="EA",
                    bbox=_demo_line_bbox(1),
                ),
                BomRowDraft(
                    find_no=None,
                    child_item_id=None,
                    name="W/ CARBON STRUT OPTION",
                    qty=None,
                    unit=None,
                    bbox=_demo_line_bbox(2),
                ),
                BomRowDraft(
                    find_no=40,
                    child_item_id="PRT-BRG-608ZZ",
                    name="DEEP GROOVE BALL",
                    qty=4.0,  # VLM reads red-pen overlay ("4") over base ("2")
                    unit="EA",
                    notes="BEARING 8X22X7",
                    bbox=_demo_line_bbox(3),
                ),
                BomRowDraft(
                    find_no=50,
                    child_item_id="ASM-SEC-FW",
                    name="SECRET TORQUE SENSOR PACK",
                    qty=1.0,
                    unit="EA",
                    bbox=_demo_line_bbox(4),
                ),
            ],
        )

    if "asm_arm_101" in name_lower or "ASM-ARM-101" in tokens:
        return RawExtractionResult(
            title_block=TitleBlockDraft(
                item_id="ASM-ARM-101",
                major_rev="A",
                minor_seq=1,
                name="OPEN 6-DOF DESKTOP ROBOTIC ARM",
                material="N/A ASSEMBLY",
                bbox=_DEMO_TB_BBOX,
            ),
            bom_rows=[
                BomRowDraft(
                    find_no=10,
                    child_item_id="ASM-ARM-BASE",
                    name="ARM BASE TURRET SUB-ASSY",
                    qty=1.0,
                    unit="EA",
                    bbox=_demo_line_bbox(0),
                ),
                BomRowDraft(
                    find_no=20,
                    child_item_id="ASM-ARM-JNT",
                    name="ROTARY ACTUATOR JOINT MODULE",
                    qty=3.0,
                    unit="EA",
                    bbox=_demo_line_bbox(1),
                ),
                BomRowDraft(
                    find_no=30,
                    child_item_id="PRT-LNK-UPPER",
                    name="CNC AL UPPER ARM LINK 220MM",
                    qty=2.0,
                    unit="EA",
                    bbox=_demo_line_bbox(2),
                ),
                BomRowDraft(
                    find_no=40,
                    child_item_id="ASM-ARM-GRIP",
                    name="PARALLEL TWO-FINGER GRIPPER",
                    qty=1.0,
                    unit="EA",
                    bbox=_demo_line_bbox(3),
                ),
            ],
        )

    # Generic fallback for arbitrary synthetic PDFs.
    tb_roi = packet.roi(RoiName.TITLE_BLOCK)
    stem_id = Path(packet.source_name).stem.upper()
    return RawExtractionResult(
        title_block=TitleBlockDraft(
            item_id=stem_id,
            major_rev="A",
            minor_seq=1,
            name=f"MOCK DRAFT {stem_id}",
            material="N/A",
            bbox=tb_roi.bbox if tb_roi else None,
        ),
        bom_rows=[],
    )


def run_mock_demo_blueprint_verification(
    pdf_path: Path,
    bom_service: BomService | None,
    *,
    page_index: int = 0,
    dpi: int = DEFAULT_DPI,
    scale_tier: ScaleTier | None = None,
) -> BlueprintVerificationBundle:
    """Run the full blueprint verification pipeline offline with zero PLM DB writes."""
    packet = ingest_pdf(pdf_path, page_index=page_index, dpi=dpi)

    # Use an isolated in-memory SQLite database for InferenceCache so PLM DB is never mutated.
    cache_engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=cache_engine)
    cache_factory = sessionmaker(bind=cache_engine, autoflush=False, expire_on_commit=False)
    try:
        with cache_factory() as cache_session:
            cache = InferenceCache(cache_session)
            vlm = _MockDemoVlmProvider(packet)
            google_t2 = _MockDemoReviewer("google", "mock-gemini-vlm-t2", 2)
            anthropic_t3 = _MockDemoReviewer("anthropic", "mock-claude-reason-t3", 3)
            router = HeterogeneousRouter([google_t2, anthropic_t3], cache)
            review_engine = AdversarialReviewEngine(router, BLUEPRINT_PERSPECTIVES)
            orchestrator = BlueprintOrchestrator(
                extractor=BlueprintExtractor(vlm, cache),
                guard=DeterministicBlueprintGuard(bom_service),
                review_engine=review_engine,
            )
            return orchestrator.verify_packet(packet, scale_tier=scale_tier)
    finally:
        cache_engine.dispose()


# --------------------------------------------------------------------------- DB session helpers
def _open_session(db_url: str | None) -> tuple[Any, Session]:
    engine = create_db_engine(database_url=db_url)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, factory()


def _open_demo_fallback_session(db_url: str | None) -> tuple[Any, Session]:
    """Open configured DB if populated; if no --db was given and DB is empty, seed in-memory."""
    if db_url is not None:
        return _open_session(db_url)
    engine, session = _open_session(None)
    count = session.scalar(select(func.count()).select_from(Item)) or 0
    if count > 0:
        return engine, session
    session.close()
    engine.dispose()

    mem_engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=mem_engine)
    factory = sessionmaker(bind=mem_engine, autoflush=False, expire_on_commit=False)
    mem_session = factory()
    BomService(mem_session).import_demo_dataset()
    mem_session.commit()
    return mem_engine, mem_session


# --------------------------------------------------------------------------- command handlers
def _cmd_bom_seed_demo(args: argparse.Namespace) -> dict[str, Any]:
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        created = svc.import_demo_dataset()
        session.commit()
        return {"ok": True, "command": "bom seed-demo", "created": created}
    finally:
        session.close()
        engine.dispose()


def _cmd_bom_where_used(args: argparse.Namespace) -> dict[str, Any]:
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        result = svc.get_where_used(args.item_id)
        return {"ok": True, "command": "bom where-used", "result": result.model_dump(mode="json")}
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def _cmd_bom_pin_diff(args: argparse.Namespace) -> dict[str, Any]:
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        report = svc.diff_pins(args.pin_a, args.pin_b)
        payload: dict[str, Any] = {
            "ok": True,
            "command": "bom pin-diff",
            "report": report.model_dump(mode="json"),
        }
        if args.out_html:
            out_path = Path(args.out_html)
            html_content = render_bom_ecn_html(pin_diff=report)
            write_html_report(html_content, out_path)
            payload["html_report_path"] = out_path.as_posix()
        return payload
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def _should_apply(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "confirm", False)) and not bool(getattr(args, "dry_run", False))


def _cmd_bom_freeze(args: argparse.Namespace) -> dict[str, Any]:
    major, minor = _parse_revision_label(args.rev)
    change_type = ChangeType(args.change_type) if args.change_type else None
    apply = _should_apply(args)
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        rev = svc.freeze_revision(
            args.item_id,
            major,
            minor,
            change_type=change_type,
            change_reason=args.reason,
        )
        data = {
            "item_id": rev.item_id,
            "revision": rev.label,
            "lifecycle_state": rev.lifecycle_state.value,
            "change_type": rev.change_type.value if rev.change_type else None,
            "change_reason": rev.change_reason,
        }
        if apply:
            session.commit()
        else:
            session.rollback()
        return {
            "ok": True,
            "command": "bom freeze",
            "applied": apply,
            "dry_run": not apply,
            "requires_confirm": not apply,
            "revision": data,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


def _cmd_bom_revise(args: argparse.Namespace) -> dict[str, Any]:
    source_major: str | None = None
    source_minor: int | None = None
    if args.source_rev:
        source_major, source_minor = _parse_revision_label(args.source_rev)

    kwargs: dict[str, Any] = {
        "source_major_rev": source_major,
        "source_minor_seq": source_minor,
        "bump_type": BumpType(args.bump_type),
        "change_type": ChangeType(args.change_type),
        "change_reason": args.reason,
        "strategy": SharedPartStrategy(args.strategy) if args.strategy else None,
        "new_item_id": args.new_item_id,
    }
    if args.blueprint_sha256 is not None:
        kwargs["blueprint_sha256"] = args.blueprint_sha256
    if args.description is not None:
        kwargs["description"] = args.description
    if args.unit_cost is not None:
        kwargs["unit_cost_usd"] = args.unit_cost

    apply = _should_apply(args)
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        result = svc.create_next_revision(args.item_id, **kwargs)
        data = {
            "item_id": result.revision.item_id,
            "revision": result.revision.label,
            "lifecycle_state": result.revision.lifecycle_state.value,
            "strategy": result.strategy.value if result.strategy else None,
            "affected_parents": [p.model_dump(mode="json") for p in result.affected_parents],
        }
        if apply:
            session.commit()
        else:
            session.rollback()
        return {
            "ok": True,
            "command": "bom revise",
            "applied": apply,
            "dry_run": not apply,
            "requires_confirm": not apply,
            "result": data,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


def _cmd_bom_pin(args: argparse.Namespace) -> dict[str, Any]:
    apply = _should_apply(args)
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        pin = svc.pin_configuration(
            args.item_id,
            revision_rule=RevisionRule(args.rule),
            actor=args.actor,
            reason=args.reason,
        )
        data = {
            "pin_code": pin.pin_code,
            "revision_rule": pin.revision_rule.value,
            "snapshot_hash": pin.snapshot_hash,
            "actor": pin.actor,
            "reason": pin.reason,
        }
        if apply:
            session.commit()
        else:
            session.rollback()
        return {
            "ok": True,
            "command": "bom pin",
            "applied": apply,
            "dry_run": not apply,
            "requires_confirm": not apply,
            "pin": data,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


def _cmd_bom_release_tree(args: argparse.Namespace) -> dict[str, Any]:
    apply = _should_apply(args)
    engine, session = _open_session(args.db)
    try:
        svc = BomService(session)
        result = svc.release_tree(args.pin_code, max_depth=args.max_depth)
        data = result.model_dump(mode="json")
        if apply:
            session.commit()
        else:
            session.rollback()
        return {
            "ok": True,
            "command": "bom release-tree",
            "applied": apply,
            "dry_run": not apply,
            "requires_confirm": not apply,
            "result": data,
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


def _cmd_blueprint_verify(args: argparse.Namespace) -> dict[str, Any]:
    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        raise FileNotFoundError(f"Blueprint PDF not found: {pdf_path}")
    if not args.mock_demo:
        raise PlmValidationError(
            "Live multimodal VLM provider is not configured in offline mode. "
            "Pass --mock-demo to run the complete offline verification pipeline."
        )

    scale_tier = ScaleTier(args.scale_tier) if args.scale_tier else None
    engine, session = _open_demo_fallback_session(args.db)
    try:
        bom_service = BomService(session)
        bundle = run_mock_demo_blueprint_verification(
            pdf_path,
            bom_service,
            page_index=args.page,
            dpi=args.dpi,
            scale_tier=scale_tier,
        )
    finally:
        session.rollback()
        session.close()
        engine.dispose()

    payload: dict[str, Any] = {
        "ok": True,
        "command": "blueprint verify",
        "mock_demo": True,
        "bundle": bundle.model_dump(mode="json"),
    }
    if args.out_html:
        out_path = Path(args.out_html)
        html_content = render_blueprint_html(bundle, pdf_source=pdf_path, dpi=args.dpi)
        write_html_report(html_content, out_path)
        payload["html_report_path"] = out_path.as_posix()
    return payload


def _cmd_ecn_impact(args: argparse.Namespace) -> dict[str, Any]:
    engine, session = _open_session(args.db)
    try:
        analyzer = EcnImpactAnalyzer(session, long_lead_time_days=args.long_lead_days)
        report = analyzer.analyze(
            args.item_id,
            role=args.role,
            revision_rule=RevisionRule(args.rule),
            unit_cost_delta_usd=args.cost_delta,
        )
        payload: dict[str, Any] = {
            "ok": True,
            "command": "ecn impact",
            "report": report.model_dump(mode="json"),
        }
        if args.out_html:
            out_path = Path(args.out_html)
            html_content = render_bom_ecn_html(ecn_impact=report)
            write_html_report(html_content, out_path)
            payload["html_report_path"] = out_path.as_posix()
        return payload
    finally:
        session.rollback()
        session.close()
        engine.dispose()


def _cmd_benchmark_run(args: argparse.Namespace) -> dict[str, Any]:
    golden_path = Path(args.golden) if args.golden else DEFAULT_GOLDEN_PATH
    if not golden_path.is_file():
        raise FileNotFoundError(f"Golden benchmark dataset not found: {golden_path}")
    summary = run_full_benchmark(golden_path=golden_path, top_k=args.top_k)
    payload: dict[str, Any] = {
        "ok": True,
        "command": "benchmark run",
        "summary": summary.model_dump(mode="json"),
    }
    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        summary_path = out_dir / "summary.json"
        md_path = out_dir / "benchmark_report.md"
        svg_path = out_dir / "rag_vs_graphrag.svg"
        summary_path.write_bytes(
            (json.dumps(summary.model_dump(mode="json"), indent=2) + "\n").encode("utf-8")
        )
        md_path.write_bytes(render_benchmark_markdown(summary).encode("utf-8"))
        svg_path.write_bytes(render_benchmark_svg(summary).encode("utf-8"))
        payload["artifacts"] = {
            "summary_json": summary_path.as_posix(),
            "benchmark_report_md": md_path.as_posix(),
            "chart_svg": svg_path.as_posix(),
        }
    return payload


# --------------------------------------------------------------------------- parser construction
def _add_common_flags(parser: argparse.ArgumentParser, *, is_root: bool) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        default=False if is_root else argparse.SUPPRESS,
        help="Emit structured JSON output.",
    )
    parser.add_argument(
        "--db",
        default=None if is_root else argparse.SUPPRESS,
        help="SQLAlchemy database URL (defaults to OPENDATUM_DATABASE_URL / local SQLite).",
    )


def _add_safe_mutation_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help=(
            "Validate deterministically and roll back without committing "
            "(default unless --confirm)."
        ),
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        default=False,
        help="Explicitly commit the validated PLM state transition to the database.",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the unified argparse CLI parser."""
    parser = argparse.ArgumentParser(
        prog="opendatum",
        description="OpenDatum deterministic PLM/BOM, blueprint verification, and ECN impact CLI.",
    )
    _add_common_flags(parser, is_root=True)
    top = parser.add_subparsers(dest="group", required=True)

    # ---- bom ----
    bom_parser = top.add_parser("bom", help="Deterministic PLM BOM configuration operations.")
    _add_common_flags(bom_parser, is_root=False)
    bom_sub = bom_parser.add_subparsers(dest="bom_cmd", required=True)

    p_seed = bom_sub.add_parser("seed-demo", help="Idempotently load the sanitized demo dataset.")
    _add_common_flags(p_seed, is_root=False)
    p_seed.set_defaults(handler=_cmd_bom_seed_demo)

    p_wu = bom_sub.add_parser("where-used", help="Read-only recursive Where-Used lookup.")
    _add_common_flags(p_wu, is_root=False)
    p_wu.add_argument("--item-id", required=True, help="Target item ID.")
    p_wu.set_defaults(handler=_cmd_bom_where_used)

    p_diff = bom_sub.add_parser("pin-diff", help="Read-only structural diff of two 1:1 PINs.")
    _add_common_flags(p_diff, is_root=False)
    p_diff.add_argument("--pin-a", required=True, help="Baseline PIN code.")
    p_diff.add_argument("--pin-b", required=True, help="Candidate PIN code.")
    p_diff.add_argument("--out-html", default=None, help="Optional offline HTML diff output path.")
    p_diff.set_defaults(handler=_cmd_bom_pin_diff)

    p_freeze = bom_sub.add_parser(
        "freeze", help="Validate/freeze an In-Work revision (dry-run unless --confirm)."
    )
    _add_common_flags(p_freeze, is_root=False)
    _add_safe_mutation_flags(p_freeze)
    p_freeze.add_argument("--item-id", required=True, help="Target item ID.")
    p_freeze.add_argument("--rev", required=True, help="Revision label, e.g. A.1.")
    p_freeze.add_argument(
        "--change-type",
        choices=[c.value for c in ChangeType],
        default=None,
        help="Optional change type override.",
    )
    p_freeze.add_argument("--reason", default=None, help="Change reason.")
    p_freeze.set_defaults(handler=_cmd_bom_freeze)

    p_revise = bom_sub.add_parser(
        "revise", help="Cut next In-Work revision (dry-run unless --confirm)."
    )
    _add_common_flags(p_revise, is_root=False)
    _add_safe_mutation_flags(p_revise)
    p_revise.add_argument("--item-id", required=True, help="Target item ID.")
    p_revise.add_argument("--source-rev", default=None, help="Source revision label, e.g. A.1.")
    p_revise.add_argument(
        "--bump-type",
        choices=[b.value for b in BumpType],
        default=BumpType.MINOR.value,
        help="MINOR or MAJOR bump.",
    )
    p_revise.add_argument(
        "--change-type",
        choices=[c.value for c in ChangeType],
        default=ChangeType.DRAWING_CHANGE.value,
        help="Change type classification.",
    )
    p_revise.add_argument("--reason", default=None, help="Change reason.")
    p_revise.add_argument("--blueprint-sha256", default=None, help="New blueprint SHA-256 digest.")
    p_revise.add_argument("--description", default=None, help="Updated description.")
    p_revise.add_argument("--unit-cost", type=float, default=None, help="Updated unit cost (USD).")
    p_revise.add_argument(
        "--strategy",
        choices=[s.value for s in SharedPartStrategy],
        default=None,
        help="Required for shared parts (where_used_count > 1): notify_bump or fork_part.",
    )
    p_revise.add_argument("--new-item-id", default=None, help="New item ID when using fork_part.")
    p_revise.set_defaults(handler=_cmd_bom_revise)

    p_pin = bom_sub.add_parser(
        "pin", help="Create immutable 1:1 PIN snapshot (dry-run unless --confirm)."
    )
    _add_common_flags(p_pin, is_root=False)
    _add_safe_mutation_flags(p_pin)
    p_pin.add_argument("--item-id", required=True, help="Root assembly item ID.")
    p_pin.add_argument(
        "--rule",
        choices=[r.value for r in RevisionRule],
        default=RevisionRule.LATEST_FROZEN.value,
        help="Revision resolution rule.",
    )
    p_pin.add_argument("--actor", default="cli", help="Actor recorded on the PIN ledger.")
    p_pin.add_argument("--reason", default=None, help="PIN creation rationale.")
    p_pin.set_defaults(handler=_cmd_bom_pin)

    p_rel = bom_sub.add_parser(
        "release-tree", help="PIN-driven cascade release (dry-run unless --confirm)."
    )
    _add_common_flags(p_rel, is_root=False)
    _add_safe_mutation_flags(p_rel)
    p_rel.add_argument("--pin-code", required=True, help="Existing 1:1 PIN code.")
    p_rel.add_argument("--max-depth", type=int, default=None, help="Optional max cascade depth.")
    p_rel.set_defaults(handler=_cmd_bom_release_tree)

    # ---- blueprint ----
    bp_parser = top.add_parser("blueprint", help="Dual-layer engineering blueprint verification.")
    _add_common_flags(bp_parser, is_root=False)
    bp_sub = bp_parser.add_subparsers(dest="blueprint_cmd", required=True)

    p_verify = bp_sub.add_parser("verify", help="Verify an engineering blueprint PDF (read-only).")
    _add_common_flags(p_verify, is_root=False)
    p_verify.add_argument("--pdf", required=True, help="Path to engineering blueprint PDF.")
    p_verify.add_argument("--out-html", default=None, help="Optional offline HTML report path.")
    p_verify.add_argument("--dpi", type=int, default=DEFAULT_DPI, help="Render DPI.")
    p_verify.add_argument("--page", type=int, default=0, help="0-based PDF page index.")
    p_verify.add_argument(
        "--scale-tier",
        choices=[t.value for t in ScaleTier],
        default=None,
        help="Optional explicit review scale tier.",
    )
    p_verify.add_argument(
        "--mock-demo",
        action="store_true",
        default=False,
        help="Run the complete verification pipeline offline with deterministic mock providers.",
    )
    p_verify.set_defaults(handler=_cmd_blueprint_verify)

    # ---- ecn ----
    ecn_parser = top.add_parser("ecn", help="Read-only deterministic ECN multi-level impact radar.")
    _add_common_flags(ecn_parser, is_root=False)
    ecn_sub = ecn_parser.add_subparsers(dest="ecn_cmd", required=True)

    p_impact = ecn_sub.add_parser(
        "impact", help="Analyze multi-level Where-Used blast radius, cost rollup, and risks."
    )
    _add_common_flags(p_impact, is_root=False)
    p_impact.add_argument("--item-id", required=True, help="Target item ID.")
    p_impact.add_argument(
        "--role",
        default="public",
        help="Viewer role for ACL enforcement (e.g. public, engineer, restricted, admin).",
    )
    p_impact.add_argument(
        "--rule",
        choices=[r.value for r in RevisionRule],
        default=RevisionRule.LATEST_WORKING.value,
        help="Revision resolution rule.",
    )
    p_impact.add_argument(
        "--cost-delta",
        type=float,
        default=None,
        help="Optional per-unit cost delta (USD) to propagate upward.",
    )
    p_impact.add_argument(
        "--long-lead-days",
        type=int,
        default=DEFAULT_LONG_LEAD_TIME_DAYS,
        help="Threshold (days) for flagging LONG_LEAD_TIME suppliers.",
    )
    p_impact.add_argument(
        "--out-html", default=None, help="Optional offline HTML impact report path."
    )
    p_impact.set_defaults(handler=_cmd_ecn_impact)

    # ---- benchmark ----
    bench_parser = top.add_parser(
        "benchmark", help="Offline 30-question PLM benchmark (Naive Chunk-RAG vs GraphRAG)."
    )
    _add_common_flags(bench_parser, is_root=False)
    bench_sub = bench_parser.add_subparsers(dest="benchmark_cmd", required=True)

    p_bench_run = bench_sub.add_parser(
        "run", help="Run the 30-question offline benchmark and optionally export artifacts."
    )
    _add_common_flags(p_bench_run, is_root=False)
    p_bench_run.add_argument(
        "--golden",
        default=None,
        help="Optional path to golden_30.json (defaults to benchmarks/golden_30.json).",
    )
    p_bench_run.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_TOP_K,
        help=f"Top-K chunks retrieved by Naive Chunk-RAG baseline (default {DEFAULT_TOP_K}).",
    )
    p_bench_run.add_argument(
        "--out-dir",
        default=None,
        help="Optional directory to write summary.json, benchmark_report.md, and SVG chart.",
    )
    p_bench_run.set_defaults(handler=_cmd_benchmark_run)

    return parser


def _print_result(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    command = payload.get("command", "opendatum")
    if not payload.get("ok", False):
        print(
            f"[ERROR] {payload.get('error_type', 'Error')}: {payload.get('error', '')}",
            file=sys.stderr,
        )
        return
    print(f"[OK] {command}")
    if "dry_run" in payload:
        mode = "APPLIED" if payload.get("applied") else "DRY-RUN (pass --confirm to commit)"
        print(f"  mode: {mode}")
    if "html_report_path" in payload:
        print(f"  html: {payload['html_report_path']}")
    if "bundle" in payload:
        b = payload["bundle"]
        print(
            f"  verdict: {b['verdict']} ({b['light']}) | "
            f"breaker_tripped={b['circuit_breaker_tripped']} | "
            f"attempts={len(b['attempts'])}"
        )
    elif "report" in payload:
        rep = payload["report"]
        if "cost_complete" in rep:
            print(
                f"  target={rep['target_item_id']} | where_used={rep['where_used_count']} | "
                f"top_products={len(rep['top_level_products'])} | "
                f"cost_complete={rep['cost_complete']} | "
                f"risks={len(rep['supplier_risks'])}"
            )
        elif "identical" in rep:
            print(
                f"  {rep['pin_a']} vs {rep['pin_b']} | "
                f"identical={rep['identical']} | diffs={len(rep['items'])}"
            )
    elif "summary" in payload:
        s = payload["summary"]
        nr = s["naive_rag"]
        gr = s["graphrag"]
        print(
            f"  Naive Chunk-RAG (Top-{s['top_k']}): recall={nr['multi_hop_recall']:.1%}, "
            f"exact={nr['exact_accuracy']:.1%}, acl={nr['acl_compliance_rate']:.1%}, "
            f"violation={nr['hallucination_or_violation_rate']:.1%}"
        )
        print(
            f"  OpenDatum GraphRAG:       recall={gr['multi_hop_recall']:.1%}, "
            f"exact={gr['exact_accuracy']:.1%}, acl={gr['acl_compliance_rate']:.1%}, "
            f"violation={gr['hallucination_or_violation_rate']:.1%}"
        )
    elif "result" in payload:
        print(f"  result: {json.dumps(payload['result'], ensure_ascii=False)}")
    else:
        print(f"  {json.dumps(payload, ensure_ascii=False)}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint registered as ``opendatum``."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    as_json = bool(getattr(args, "as_json", False))
    try:
        payload = args.handler(args)
    except (PlmDomainError, FileNotFoundError, ValueError) as exc:
        err_payload = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        if as_json:
            print(json.dumps(err_payload, indent=2, ensure_ascii=False))
        else:
            print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    _print_result(payload, as_json=as_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())

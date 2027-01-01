"""100% offline tests for the 30-question PLM Naive Chunk-RAG vs GraphRAG benchmark suite."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from opendatum import cli
from opendatum.benchmark.charts import render_benchmark_markdown, render_benchmark_svg
from opendatum.benchmark.evaluator import (
    DEFAULT_GOLDEN_PATH,
    BenchmarkEvaluator,
    load_golden_questions,
    run_full_benchmark,
)
from opendatum.benchmark.schemas import BenchmarkCategory
from opendatum.bom.models import BomEdge, EcnRecord, Item, ItemRevision, PinLedger, Supplier
from opendatum.bom.service import BomService
from opendatum.db import Base, create_db_engine

REPO_ROOT = Path(__file__).resolve().parent.parent
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _load_run_benchmark_script() -> Any:
    path = REPO_ROOT / "scripts" / "run_benchmark.py"
    spec = importlib.util.spec_from_file_location("run_benchmark_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _plm_snapshot(session: Session) -> dict[str, list[tuple[Any, ...]]]:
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
            (r.id, r.item_id, r.major_rev, r.minor_seq, r.lifecycle_state.value)
            for r in session.scalars(select(ItemRevision).order_by(ItemRevision.id)).all()
        ],
        "bom_edges": [
            (e.id, e.parent_rev_id, e.child_item_id, e.find_no, e.qty)
            for e in session.scalars(select(BomEdge).order_by(BomEdge.id)).all()
        ],
        "pin_ledger": [
            (p.id, p.pin_code)
            for p in session.scalars(select(PinLedger).order_by(PinLedger.id)).all()
        ],
        "ecn_records": [
            (e.id, e.ecn_id, e.status)
            for e in session.scalars(select(EcnRecord).order_by(EcnRecord.id)).all()
        ],
    }


def _assert_clean_english_utf8_lf(path: Path) -> str:
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path} must not use UTF-8 BOM"
    assert b"\r\n" not in raw, f"{path} must use LF line endings"
    text = raw.decode("utf-8")
    assert CJK_RE.search(text) is None, f"{path} must be 100% English (zero CJK characters)"
    return text


def test_golden_30_dataset_structure_and_english_only() -> None:
    assert DEFAULT_GOLDEN_PATH.is_file()
    _assert_clean_english_utf8_lf(DEFAULT_GOLDEN_PATH)

    questions = load_golden_questions(DEFAULT_GOLDEN_PATH)
    assert len(questions) == 30
    assert len({q.id for q in questions}) == 30

    counts = Counter(q.category for q in questions)
    assert set(counts.keys()) == set(BenchmarkCategory)
    for cat in BenchmarkCategory:
        assert counts[cat] == 6, f"Category {cat.value} must have exactly 6 questions"


def test_benchmark_graphrag_outperforms_naive_rag_and_is_readonly() -> None:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            BomService(session).import_demo_dataset()
            session.commit()
            before = _plm_snapshot(session)

            questions = load_golden_questions(DEFAULT_GOLDEN_PATH)
            evaluator = BenchmarkEvaluator(session, top_k=5)
            summary = evaluator.evaluate_all(questions)

            assert _plm_snapshot(session) == before
    finally:
        engine.dispose()

    assert summary.total_questions == 30
    assert len(summary.naive_rag.results) == 30
    assert len(summary.graphrag.results) == 30

    # GraphRAG achieves 100% ACL compliance, 0% violations, and significantly beats Naive RAG.
    assert summary.graphrag.acl_compliance_rate == pytest.approx(1.0)
    assert summary.graphrag.hallucination_or_violation_rate == pytest.approx(0.0)
    assert summary.graphrag.multi_hop_recall == pytest.approx(1.0)
    assert summary.graphrag.exact_accuracy == pytest.approx(1.0)

    assert summary.graphrag.multi_hop_recall > summary.naive_rag.multi_hop_recall + 0.4
    assert summary.graphrag.exact_accuracy > summary.naive_rag.exact_accuracy + 0.5
    assert summary.graphrag.acl_compliance_rate > summary.naive_rag.acl_compliance_rate
    assert (
        summary.graphrag.hallucination_or_violation_rate
        < summary.naive_rag.hallucination_or_violation_rate
    )

    # Naive RAG is a fair non-trivial baseline (non-zero recall, measurable ACL & rollup gaps).
    assert summary.naive_rag.multi_hop_recall > 0.1
    assert summary.naive_rag.by_category["acl_ghost_safety"].acl_compliance_rate < 1.0
    assert summary.naive_rag.by_category["cost_qty_rollup"].exact_accuracy < 1.0


def test_benchmark_artifacts_valid_svg_md_json_and_zero_cjk(tmp_path: Path) -> None:
    runner = _load_run_benchmark_script()
    summary, written = runner.generate_benchmark_artifacts(output_dir=tmp_path, top_k=5)
    assert all(written.values())
    assert summary.total_questions == 30

    summary_path = tmp_path / "summary.json"
    md_path = tmp_path / "benchmark_report.md"
    svg_path = tmp_path / "rag_vs_graphrag.svg"

    summary_text = _assert_clean_english_utf8_lf(summary_path)
    md_text = _assert_clean_english_utf8_lf(md_path)
    svg_text = _assert_clean_english_utf8_lf(svg_path)

    parsed_json = json.loads(summary_text)
    assert parsed_json["total_questions"] == 30
    assert parsed_json["graphrag"]["acl_compliance_rate"] == 1.0

    assert "rag_vs_graphrag.svg" in md_text
    assert "Naive Chunk-RAG" in md_text
    assert "OpenDatum GraphRAG" in md_text

    # SVG must be valid XML, 100% English, and contain no external http/https resource links
    # (aside from the standard W3C SVG XML namespace declaration).
    root = ET.fromstring(svg_text)
    assert root.tag.endswith("svg")
    stripped_xmlns = svg_text.replace('xmlns="http://www.w3.org/2000/svg"', "")
    assert "http://" not in stripped_xmlns.lower()
    assert "https://" not in stripped_xmlns.lower()
    assert "OpenDatum GraphRAG" in svg_text
    assert "Naive Chunk-RAG" in svg_text

    # Direct chart helpers also produce strictly English output.
    assert CJK_RE.search(render_benchmark_svg(summary)) is None
    assert CJK_RE.search(render_benchmark_markdown(summary)) is None


def test_cli_benchmark_run_json_and_artifacts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_dir = tmp_path / "cli_bench"
    code = cli.main(
        ["benchmark", "run", "--top-k", "5", "--out-dir", str(out_dir), "--json"]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["command"] == "benchmark run"
    assert payload["summary"]["total_questions"] == 30
    assert payload["summary"]["graphrag"]["exact_accuracy"] == pytest.approx(1.0)
    assert payload["summary"]["graphrag"]["acl_compliance_rate"] == pytest.approx(1.0)
    assert (out_dir / "summary.json").is_file()
    assert (out_dir / "benchmark_report.md").is_file()
    assert (out_dir / "rag_vs_graphrag.svg").is_file()


def test_readme_and_committed_benchmark_artifacts_are_english_and_linked() -> None:
    readme_text = _assert_clean_english_utf8_lf(REPO_ROOT / "README.md")
    assert "https://ycliu1984.github.io/OpenDatum/" in readme_text
    assert "benchmarks/results/rag_vs_graphrag.svg" in readme_text
    assert "Naive Chunk-RAG" in readme_text
    assert "OpenDatum GraphRAG" in readme_text

    results_dir = REPO_ROOT / "benchmarks" / "results"
    _assert_clean_english_utf8_lf(results_dir / "summary.json")
    _assert_clean_english_utf8_lf(results_dir / "benchmark_report.md")
    svg_text = _assert_clean_english_utf8_lf(results_dir / "rag_vs_graphrag.svg")
    assert ET.fromstring(svg_text).tag.endswith("svg")

    # Sanity check run_full_benchmark with top_k=3 also works deterministically.
    summary_k3 = run_full_benchmark(top_k=3)
    assert summary_k3.top_k == 3
    assert summary_k3.graphrag.exact_accuracy == pytest.approx(1.0)

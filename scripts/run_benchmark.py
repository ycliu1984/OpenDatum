#!/usr/bin/env python3
"""Run the 100% offline 30-question PLM benchmark and write reproducible artifacts.

Outputs (UTF-8 without BOM, LF line endings, strictly English):
* ``benchmarks/results/summary.json``
* ``benchmarks/results/benchmark_report.md``
* ``benchmarks/results/rag_vs_graphrag.svg``
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from opendatum.benchmark.charts import render_benchmark_markdown, render_benchmark_svg
from opendatum.benchmark.evaluator import DEFAULT_GOLDEN_PATH, run_full_benchmark
from opendatum.benchmark.naive_rag import DEFAULT_TOP_K
from opendatum.benchmark.schemas import BenchmarkSummary

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "benchmarks" / "results"


def _write_if_changed(path: Path, text: str) -> bool:
    data = text.replace("\r\n", "\n").encode("utf-8")
    if (
        path.exists()
        and hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(data).digest()
    ):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def generate_benchmark_artifacts(
    *,
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    output_dir: Path = DEFAULT_OUT_DIR,
    top_k: int = DEFAULT_TOP_K,
) -> tuple[BenchmarkSummary, dict[str, bool]]:
    """Run the 30-question benchmark and write summary.json, report MD, and SVG chart."""
    summary = run_full_benchmark(golden_path=golden_path, top_k=top_k)

    summary_text = json.dumps(summary.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    report_md = render_benchmark_markdown(summary)
    chart_svg = render_benchmark_svg(summary)

    written = {
        "summary.json": _write_if_changed(output_dir / "summary.json", summary_text),
        "benchmark_report.md": _write_if_changed(output_dir / "benchmark_report.md", report_md),
        "rag_vs_graphrag.svg": _write_if_changed(output_dir / "rag_vs_graphrag.svg", chart_svg),
    }
    return summary, written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run OpenDatum 30-question offline PLM benchmark and emit report artifacts."
    )
    parser.add_argument(
        "--golden",
        type=Path,
        default=DEFAULT_GOLDEN_PATH,
        help="Path to golden_30.json dataset.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for summary.json, benchmark_report.md, and rag_vs_graphrag.svg.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=DEFAULT_TOP_K,
        help=f"Top-K chunks retrieved by Naive Chunk-RAG baseline (default {DEFAULT_TOP_K}).",
    )
    args = parser.parse_args(argv)

    summary, written = generate_benchmark_artifacts(
        golden_path=args.golden,
        output_dir=args.out_dir,
        top_k=args.top_k,
    )
    for name, did_write in written.items():
        tag = "WROTE" if did_write else "OK   "
        print(f"[{tag}] {args.out_dir / name}")

    nr = summary.naive_rag
    gr = summary.graphrag
    print(
        f"[BENCHMARK] Naive Chunk-RAG (Top-{summary.top_k}): "
        f"recall={nr.multi_hop_recall:.1%}, exact={nr.exact_accuracy:.1%}, "
        f"acl={nr.acl_compliance_rate:.1%}, violation={nr.hallucination_or_violation_rate:.1%}"
    )
    print(
        f"[BENCHMARK] OpenDatum GraphRAG:       "
        f"recall={gr.multi_hop_recall:.1%}, exact={gr.exact_accuracy:.1%}, "
        f"acl={gr.acl_compliance_rate:.1%}, violation={gr.hallucination_or_violation_rate:.1%}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

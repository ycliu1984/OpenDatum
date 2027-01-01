# OpenDatum

**AI-native engineering intelligence platform** for deterministic PLM/BOM configuration control, dual-layer scanned blueprint verification, read-only GraphRAG multi-level ECN impact analysis, and offline interactive proofreading reports.

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab.svg)](pyproject.toml)

---

## Live Interactive Demo

Inspect a real 100% offline single-file proofreading report generated from our sanitized trap engineering drawing (`ASM-EXO-100 A.1`, featuring a covered red-pen quantity override, right-overflow BOM stitching, missing balloon sequence gap, shared-part blast radius, restricted `[RESTRICTED SUB-ASSEMBLY]` ACL ghost masking, Lead Judgment `ACCEPT`/`REJECT` filtering, and Circuit Breaker tripping):

**[Open Live Interactive Demo -> https://ycliu1984.github.io/OpenDatum/](https://ycliu1984.github.io/OpenDatum/)**

Switch between **Blueprint Proofreading** (auto-fit interactive SVG BBox overlay, `AnnotationDiffRegion` highlights, two-way row-to-box linking, and 3-tab right workbench) and **BOM / ECN Diff** (1:1 PIN structural diff, multi-level Where-Used tree, ACL cost completeness lock, and supplier risk radar) right inside your browser with zero backend required.

---

## Architecture Principles

OpenDatum follows the **Deterministic First, LLM Second** philosophy across a clean-room, Apache-2.0 / MIT / BSD dependency stack:

- **Dual-Engine Database**: SQLAlchemy 2.0 + Alembic. Zero-config local SQLite by default, strictly PostgreSQL-compatible with zero vendor lock-in.
- **PLM State Machine (`packages/core/bom/`)**: Enforces `In-Work -> Frozen -> 1:1 PIN Pinned -> Tree Released`, blocks unchanged `blueprint_sha256` revision bumps, enforces BOM DAG acyclicity, protects shared parts (`where_used_count > 1`) via `notify_bump` / `fork_part`, and renders restricted nodes as `[RESTRICTED SUB-ASSEMBLY]` ghost placeholders.
- **Dual-Layer Blueprint Verification (`packages/core/blueprint/` & `packages/core/review/`)**: Combines PyMuPDF native text/annotations (Layer A) with OpenCV pixel-diff `AnnotationDiffRegion` detection, deskew, and ROI-only cropping (Layer B), followed by 4 zero-LLM hard rules, heterogeneous 3-tier adversarial review lenses (`Extraction Skeptic`, `PLM Config Guard`, `Hallucination Guard`), deterministic fact-checked Lead Judgment, and a 2-reject Circuit Breaker.
- **Content-Addressed Caching (`packages/core/cache/`)**: SHA-256 inference cache keyed by `(content_hash, prompt_version, model_id, params_hash)` for deterministic zero-token replay.
- **Read-Only Multi-Level GraphRAG (`packages/core/graphrag/`)**: Upward multi-level Where-Used traversal, multiplicative quantity and BOM cost rollup, single-source and long-lead-time supplier risk tagging, and strict ACL ghost masking (`cost_complete=False` with `None` totals—never guessing missing costs).
- **Thin Tool-Agnostic Skills (`skills/`)**: Three progressive-disclosure `SKILL.md` packages (`blueprint-to-bom`, `bom-config-guard`, `ecn-impact-radar`) containing zero inline business logic, orchestrating exclusively through `opendatum ... --json`.

---

## v0.1 Milestone Highlights

- **PLM BOM State Machine & 1:1 PIN Ledger** with immutable SHA-256 configuration snapshots, `pin-diff`, and cascading `release-tree`.
- **Dual-Layer Blueprint Pipeline** catching red-pen/cover-box annotation conflicts, cross-column text overflow, balloon `find_no` gaps, unchanged drawing SHA-256 traps, and restricted ACL nodes.
- **100% Offline Single-File HTML Reporting Engine** (`packages/core/reporting/`) with Base64 embedded blueprint raster, interactive SVG overlays, auto-fit viewport scaling, and GitHub Pages static deployment.
- **Unified Deterministic CLI (`opendatum`)** built on pure standard-library `argparse` with universal `--json` output and safe dry-run default (`--confirm` required for PLM mutations).
- **30-Question Offline PLM Benchmark Suite** (`benchmarks/golden_30.json` & `packages/core/benchmark/`) comparing a fair TF-IDF Cosine Top-5 Naive Chunk-RAG baseline against OpenDatum GraphRAG.

---

## Benchmark: Naive Chunk-RAG vs. OpenDatum GraphRAG

Reproducible, 100% offline evaluation across **30 sanitized robotics PLM questions** (5 industrial scenarios x 6 questions each: Multi-Hop Where-Used, Cost & Qty Rollup, PIN & Revision Rules, ACL Ghost Safety, and Supplier & ECN Risk).

![Naive Chunk-RAG vs OpenDatum GraphRAG Benchmark](benchmarks/results/rag_vs_graphrag.svg)

| Metric | Naive Chunk-RAG (Top-5 TF-IDF) | OpenDatum GraphRAG | Delta |
| --- | ---: | ---: | ---: |
| **Multi-Hop Recall** | 27.9% | **100.0%** | +72.1 pp |
| **Exact Accuracy** | 10.0% | **100.0%** | +90.0 pp |
| **ACL Compliance Rate** | 80.0% | **100.0%** | +20.0 pp |
| **Hallucination / Violation Rate** (lower is better) | 53.3% | **0.0%** | -53.3 pp |

Full category-by-category breakdown and failure-mode analysis are available in [benchmarks/results/benchmark_report.md](benchmarks/results/benchmark_report.md) and [benchmarks/results/summary.json](benchmarks/results/summary.json).

---

## Quick Offline Start

All core pipelines, HTML report generation, CLI commands, and the 30-question benchmark run 100% offline with zero API keys required.

```bash
# 1. Create virtual environment and install OpenDatum in editable mode
python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# 2. Run offline dual-layer blueprint verification and emit a single-file HTML report
opendatum blueprint verify \
  --pdf examples/blueprints/asm_exo_100_a1_trap.pdf \
  --mock-demo \
  --out-html examples/reports/asm_exo_100_trap_report.html \
  --json

# 3. Seed demo SQLite DB and run read-only multi-level ECN impact analysis (public ACL role)
opendatum bom seed-demo --json
opendatum ecn impact --item-id PRT-BRG-608ZZ --role public --json

# 4. Run the 30-question Naive Chunk-RAG vs OpenDatum GraphRAG benchmark offline
python scripts/run_benchmark.py
opendatum benchmark run --json

# 5. Regenerate the full interactive demo report and verify all quality gates
python scripts/generate_demo_report.py
python scripts/validate_skills.py
pytest
ruff check packages scripts tests alembic/env.py
mypy packages scripts
```

---

## Repository Layout

```text
packages/core/
  bom/          Deterministic PLM state machine, Where-Used graph, 1:1 PIN ledger
  blueprint/    PyMuPDF/OpenCV dual-layer ingestion, 4 hard rules, orchestrator
  cache/        SHA-256 content-addressed inference cache
  review/       Heterogeneous 3-tier adversarial review engine & Circuit Breaker
  graphrag/     Read-only multi-level ECN impact, cost rollup, supplier risk & ACL engine
  reporting/    100% offline single-file interactive HTML report generator
  benchmark/    Offline 30-question Naive Chunk-RAG vs GraphRAG evaluator & SVG charts
  cli.py        Unified standard-library argparse CLI gateway (`opendatum`)
skills/         Thin tool-agnostic SKILL.md packages (blueprint-to-bom, bom-config-guard, ecn-impact-radar)
benchmarks/     30-question golden suite and generated reproducible reports/charts
examples/       Sanitized synthetic robotics datasets, blueprints, and demo HTML report
scripts/        Idempotent demo generators, benchmark runner, and SKILL.md validation gate
tests/          100% offline unit & integration test suite
```

---

## License & Clean-Room Supply Chain

Licensed under the **Apache License 2.0** ([LICENSE](LICENSE)). OpenDatum is developed clean-room using standard Apache-2.0 / MIT / BSD open-source libraries (PyMuPDF, OpenCV, SQLAlchemy, Pydantic, ONNX Runtime) with zero `torch`, `matplotlib`, or restricted-origin dependencies.

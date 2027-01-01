# OpenDatum 30-Question PLM Benchmark Report

Offline, zero-API, byte-reproducible comparison between a fair TF-IDF Cosine Top-5 **Naive Chunk-RAG** baseline and **OpenDatum GraphRAG** (read-only `packages/core/bom/` + `packages/core/graphrag/`) over 30 sanitized industrial PLM tasks (5 categories x 6 questions).

![Naive Chunk-RAG vs OpenDatum GraphRAG](rag_vs_graphrag.svg)

## Overall Summary

| Metric | Naive Chunk-RAG (Top-5) | OpenDatum GraphRAG | Delta |
| --- | ---: | ---: | ---: |
| Multi-Hop Recall | 27.9% | **100.0%** | +72.1 pp |
| Exact Accuracy | 10.0% | **100.0%** | +90.0 pp |
| ACL Compliance Rate | 80.0% | **100.0%** | +20.0 pp |
| Hallucination / Violation Rate (lower is better) | 53.3% | **0.0%** | -53.3 pp |
| Average Latency (ms) | 0.193 ms | 16.895 ms | - |

## Breakdown by PLM Scenario (6 Questions Each)

| Category | Naive Recall | GraphRAG Recall | Naive Exact | GraphRAG Exact | Naive ACL | GraphRAG ACL | Naive Violation | GraphRAG Violation |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Multi-Hop Where-Used | 32.5% | **100.0%** | 0.0% | **100.0%** | 100.0% | **100.0%** | 0.0% | **0.0%** |
| Cost & Qty Rollup | 16.7% | **100.0%** | 0.0% | **100.0%** | 100.0% | **100.0%** | 100.0% | **0.0%** |
| PIN & Revision Rules | 54.2% | **100.0%** | 50.0% | **100.0%** | 100.0% | **100.0%** | 50.0% | **0.0%** |
| ACL Ghost Safety | 0.0% | **100.0%** | 0.0% | **100.0%** | 33.3% | **100.0%** | 66.7% | **0.0%** |
| Supplier & ECN Risk | 36.1% | **100.0%** | 0.0% | **100.0%** | 66.7% | **100.0%** | 50.0% | **0.0%** |

## Key Failure Modes Observed in Naive Chunk-RAG

1. **Multi-Hop Truncation**: Flat Top-K retrieval drops intermediate sub-assembly BOM chunks when fan-out exceeds K, missing grandparent top-level products.
2. **Multiplicative Rollup Errors**: Text-chunk aggregation cannot reliably multiply edge quantities along multi-branch DAG paths (`2 x 3 + 2 x 1 = 8`).
3. **PLM State-Machine Blindness**: Chunk lookup misses deep `In-Work` PIN blockers (`ASM-ARM-GRIP`) and unchanged `blueprint_sha256` freeze traps (`PRT-LNK-UPPER B.1`).
4. **ACL Ghost Leakage**: Without graph-level ACL middleware, flat retrieval exposes restricted descriptions/costs (`ASM-SEC-FW`) or guesses partial totals instead of locking `cost_complete=False` with `[RESTRICTED SUB-ASSEMBLY]`.

Naive Chunk-RAG failed exact accuracy or ACL compliance on **27/30** questions, whereas OpenDatum GraphRAG achieved **100.0% ACL compliance** and **0.0% violation rate**.

## Reproduce Offline

```bash
python scripts/run_benchmark.py
opendatum benchmark run --json
```

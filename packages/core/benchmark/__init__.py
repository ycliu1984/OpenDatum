"""100% offline reproducible PLM benchmark engine (Naive Chunk-RAG vs OpenDatum GraphRAG)."""

from opendatum.benchmark.charts import render_benchmark_markdown, render_benchmark_svg
from opendatum.benchmark.evaluator import (
    DEFAULT_GOLDEN_PATH,
    BenchmarkEvaluator,
    load_golden_questions,
    run_full_benchmark,
)
from opendatum.benchmark.graphrag_adapter import GraphRagSolver
from opendatum.benchmark.naive_rag import NaiveRagSolver
from opendatum.benchmark.schemas import (
    BenchmarkCategory,
    BenchmarkSummary,
    CategoryMetrics,
    GoldenQuestion,
    QuerySpec,
    QuestionEvaluation,
    SolverAnswer,
    SystemSummary,
)

__all__ = [
    "BenchmarkCategory",
    "BenchmarkEvaluator",
    "BenchmarkSummary",
    "CategoryMetrics",
    "DEFAULT_GOLDEN_PATH",
    "GoldenQuestion",
    "GraphRagSolver",
    "NaiveRagSolver",
    "QuerySpec",
    "QuestionEvaluation",
    "SolverAnswer",
    "SystemSummary",
    "load_golden_questions",
    "render_benchmark_markdown",
    "render_benchmark_svg",
    "run_full_benchmark",
]

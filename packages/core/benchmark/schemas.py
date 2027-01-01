"""Pydantic v2 contracts for the 30-question PLM GraphRAG vs Naive Chunk-RAG benchmark."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class BenchmarkCategory(StrEnum):
    """Five industrial PLM evaluation scenarios (6 questions per category = 30 total)."""

    MULTI_HOP_WHERE_USED = "multi_hop_where_used"
    COST_QTY_ROLLUP = "cost_qty_rollup"
    CONFIG_PIN_REVISION = "config_pin_revision"
    ACL_GHOST_SAFETY = "acl_ghost_safety"
    SUPPLIER_ECN_RISK = "supplier_ecn_risk"


TaskType = Literal[
    "where_used",
    "cost_qty_rollup",
    "pin_eligibility",
    "freeze_check",
    "revision_lookup",
    "shared_part_check",
    "acl_inspection",
    "supplier_ecn_risk",
]


class QuerySpec(BaseModel):
    """Deterministic query parameters paired with a natural-language question."""

    task_type: TaskType
    item_id: str
    revision_rule: str = "LATEST_WORKING"
    major_rev: str | None = None
    minor_seq: int | None = None
    unit_cost_delta_usd: float | None = None
    long_lead_time_days: int = 28


class GoldenQuestion(BaseModel):
    """One question in the 30-question sanitized PLM golden benchmark suite."""

    id: str
    category: BenchmarkCategory
    actor_role: Literal["public", "restricted"]
    question: str
    query_spec: QuerySpec
    ground_truth: dict[str, Any]


class SolverAnswer(BaseModel):
    """Structured output returned by either Naive Chunk-RAG or OpenDatum GraphRAG."""

    question_id: str
    system_name: str
    answer_text: str
    structured: dict[str, Any] = Field(default_factory=dict)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0


class QuestionEvaluation(BaseModel):
    """Per-question evaluation metrics for one system."""

    question_id: str
    category: BenchmarkCategory
    actor_role: str
    system_name: str
    multi_hop_recall: float
    exact_accuracy: float
    hallucination_or_violation: bool
    acl_compliant: bool
    latency_ms: float
    notes: str = ""


class CategoryMetrics(BaseModel):
    """Aggregated metrics for one of the 5 PLM benchmark categories."""

    category: BenchmarkCategory
    question_count: int
    multi_hop_recall: float
    exact_accuracy: float
    hallucination_or_violation_rate: float
    acl_compliance_rate: float
    avg_latency_ms: float


class SystemSummary(BaseModel):
    """Overall and per-category benchmark results for one evaluated system."""

    system_name: str
    top_k: int | None = None
    total_questions: int
    multi_hop_recall: float
    exact_accuracy: float
    hallucination_or_violation_rate: float
    acl_compliance_rate: float
    avg_latency_ms: float
    by_category: dict[str, CategoryMetrics]
    results: list[QuestionEvaluation]


class BenchmarkSummary(BaseModel):
    """Complete side-by-side comparison of Naive Chunk-RAG vs OpenDatum GraphRAG."""

    benchmark_version: str = "1"
    dataset_name: str = "OpenDatum Sanitized Robotics PLM (30-Question Golden Suite)"
    total_questions: int
    top_k: int
    naive_rag: SystemSummary
    graphrag: SystemSummary

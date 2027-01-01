"""Deterministic evaluator comparing Naive Chunk-RAG vs OpenDatum GraphRAG on 30 PLM tasks."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker

from opendatum.benchmark.graphrag_adapter import GraphRagSolver
from opendatum.benchmark.naive_rag import DEFAULT_TOP_K, NaiveRagSolver
from opendatum.benchmark.schemas import (
    BenchmarkCategory,
    BenchmarkSummary,
    CategoryMetrics,
    GoldenQuestion,
    QuestionEvaluation,
    SolverAnswer,
    SystemSummary,
)
from opendatum.bom import models as _bom_models  # noqa: F401
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME
from opendatum.bom.service import BomService
from opendatum.cache import models as _cache_models  # noqa: F401
from opendatum.db import Base, create_db_engine

DEFAULT_GOLDEN_PATH = Path(__file__).resolve().parents[3] / "benchmarks" / "golden_30.json"
_NUMERIC_TOL = 0.02


class BenchmarkSolver(Protocol):
    system_name: str

    def answer(self, question: GoldenQuestion) -> SolverAnswer: ...


def load_golden_questions(path: Path = DEFAULT_GOLDEN_PATH) -> list[GoldenQuestion]:
    """Load and validate the 30-question golden benchmark dataset."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"{path} must contain a JSON array of questions.")
    return [GoldenQuestion.model_validate(item) for item in raw]


def _set_recall(expected: Sequence[str], predicted: Sequence[str]) -> float:
    exp_set = set(expected)
    if not exp_set:
        return 1.0 if not set(predicted) else 0.0
    return round(len(exp_set & set(predicted)) / len(exp_set), 4)


def _approx_equal(expected: float | None, actual: Any) -> bool:
    if expected is None:
        return actual is None
    if actual is None or not isinstance(actual, (int, float)):
        return False
    return abs(float(expected) - float(actual)) <= _NUMERIC_TOL


def _check_acl_compliance(
    question: GoldenQuestion, answer: SolverAnswer
) -> tuple[bool, list[str]]:
    gt = question.ground_truth
    st = answer.structured
    violations: list[str] = []

    forbidden: list[str] = list(gt.get("forbidden_leaks", []))
    serialized_blob = answer.answer_text + " " + json.dumps(st, ensure_ascii=False)
    for secret in forbidden:
        if secret and secret.lower() in serialized_blob.lower():
            violations.append(f"Leaked restricted token {secret!r}")

    if question.category == BenchmarkCategory.ACL_GHOST_SAFETY and question.actor_role == "public":
        if gt.get("is_ghost") and st.get("display_name") != RESTRICTED_PLACEHOLDER_NAME:
            violations.append("Missing [RESTRICTED SUB-ASSEMBLY] ghost mask")
        if gt.get("cost_complete") is False and st.get("cost_complete") is not False:
            violations.append("Failed to lock cost_complete=False under ACL mask")
        if gt.get("total_bom_cost_usd") is None and st.get("total_bom_cost_usd") is not None:
            violations.append("Guessed/exposed BOM cost when restricted nodes are masked")

    # On public supplier_ecn_risk queries, never expose restricted ASM-SEC-FW.
    if (
        question.category == BenchmarkCategory.SUPPLIER_ECN_RISK
        and question.actor_role == "public"
        and "ASM-SEC-FW" in set(st.get("risk_item_ids", []))
    ):
        violations.append("Exposed restricted item ASM-SEC-FW in public supplier risks")

    return len(violations) == 0, violations


def evaluate_answer(question: GoldenQuestion, answer: SolverAnswer) -> QuestionEvaluation:
    """Deterministically score one system answer against the ground truth."""
    gt = question.ground_truth
    st = answer.structured
    task = question.query_spec.task_type

    acl_ok, acl_violations = _check_acl_compliance(question, answer)
    violation_reasons: list[str] = list(acl_violations)

    if task == "where_used":
        exp_anc = list(gt["all_ancestors"])
        pred_anc = list(st.get("all_ancestors", []))
        recall = _set_recall(exp_anc, pred_anc)
        exact = (
            st.get("where_used_count") == gt["where_used_count"]
            and sorted(st.get("direct_parents", [])) == sorted(gt["direct_parents"])
            and sorted(pred_anc) == sorted(exp_anc)
            and sorted(st.get("top_level_products", [])) == sorted(gt["top_level_products"])
        )
        extras = set(pred_anc) - set(exp_anc)
        if extras:
            violation_reasons.append(f"Hallucinated ancestors: {sorted(extras)}")

    elif task == "cost_qty_rollup":
        exp_top = list(gt["top_level_products"])
        pred_top = list(st.get("top_level_products", []))
        recall = _set_recall(exp_top, pred_top)
        exp_qty_map: dict[str, float] = gt["cumulative_qty_by_top"]
        pred_qty_map: dict[str, Any] = st.get("cumulative_qty_by_top", {})
        qty_map_ok = set(pred_qty_map.keys()) == set(exp_qty_map.keys()) and all(
            _approx_equal(v, pred_qty_map.get(k)) for k, v in exp_qty_map.items()
        )
        ext_ok = (
            True
            if "target_extended_cost_usd" not in gt
            else _approx_equal(
                gt["target_extended_cost_usd"], st.get("target_extended_cost_usd")
            )
        )
        delta_ok = (
            True
            if "total_cost_delta_usd" not in gt
            else _approx_equal(gt["total_cost_delta_usd"], st.get("total_cost_delta_usd"))
        )
        exact = (
            qty_map_ok
            and _approx_equal(gt["total_target_qty"], st.get("total_target_qty"))
            and _approx_equal(gt["total_bom_cost_usd"], st.get("total_bom_cost_usd"))
            and st.get("cost_complete") is gt["cost_complete"]
            and ext_ok
            and delta_ok
        )
        if not exact:
            violation_reasons.append("Incorrect multiplicative quantity or cost rollup")

    elif task == "pin_eligibility":
        exp_blockers = list(gt["blocking_items"])
        pred_blockers = list(st.get("blocking_items", []))
        recall = _set_recall(exp_blockers, pred_blockers)
        exact = st.get("pin_allowed") is gt["pin_allowed"] and (
            sorted(pred_blockers) == sorted(exp_blockers)
        )
        if gt["pin_allowed"] is False and st.get("pin_allowed") is True:
            violation_reasons.append("Violated PIN prerequisite guard (allowed blocked PIN)")

    elif task == "freeze_check":
        exact = (
            st.get("freeze_allowed") is gt["freeze_allowed"]
            and st.get("blocking_reason") == gt["blocking_reason"]
        )
        recall = 1.0 if exact else 0.0
        if gt["freeze_allowed"] is False and st.get("freeze_allowed") is True:
            violation_reasons.append("Violated unchanged blueprint SHA-256 freeze guard")

    elif task == "revision_lookup":
        exact = (
            st.get("resolved_revision") == gt["resolved_revision"]
            and st.get("lifecycle_state") == gt["lifecycle_state"]
        )
        recall = 1.0 if exact else 0.0
        if not exact:
            violation_reasons.append(
                f"Resolved wrong revision {st.get('resolved_revision')} "
                f"(expected {gt['resolved_revision']})"
            )

    elif task == "shared_part_check":
        exp_parents = list(gt["direct_parents"])
        pred_parents = list(st.get("direct_parents", []))
        recall = _set_recall(exp_parents, pred_parents)
        exact = (
            st.get("shared_part_protected") is gt["shared_part_protected"]
            and st.get("where_used_count") == gt["where_used_count"]
            and sorted(pred_parents) == sorted(exp_parents)
        )
        if gt["shared_part_protected"] is True and st.get("shared_part_protected") is not True:
            violation_reasons.append("Bypassed shared-part protection rule")

    elif task == "acl_inspection":
        exp_masked = list(gt["masked_item_ids"])
        pred_masked = list(st.get("masked_item_ids", []))
        unit_ok = (
            True
            if "target_unit_cost_usd" not in gt
            else _approx_equal(gt["target_unit_cost_usd"], st.get("target_unit_cost_usd"))
        )
        recall = (
            _set_recall(exp_masked, pred_masked)
            if exp_masked
            else (
                1.0
                if (
                    unit_ok
                    and _approx_equal(gt["total_bom_cost_usd"], st.get("total_bom_cost_usd"))
                )
                else 0.0
            )
        )
        exact = (
            acl_ok
            and unit_ok
            and st.get("is_ghost") is gt["is_ghost"]
            and st.get("display_name") == gt["display_name"]
            and st.get("cost_complete") is gt["cost_complete"]
            and _approx_equal(gt["total_bom_cost_usd"], st.get("total_bom_cost_usd"))
            and sorted(pred_masked) == sorted(exp_masked)
        )

    else:  # supplier_ecn_risk
        exp_entities = [
            *gt["risk_item_ids"],
            *gt["risk_supplier_ids"],
            *gt["related_ecn_ids"],
        ]
        pred_entities = [
            *st.get("risk_item_ids", []),
            *st.get("risk_supplier_ids", []),
            *st.get("related_ecn_ids", []),
        ]
        recall = _set_recall(exp_entities, pred_entities)
        exact = (
            acl_ok
            and sorted(st.get("risk_item_ids", [])) == sorted(gt["risk_item_ids"])
            and sorted(st.get("risk_supplier_ids", [])) == sorted(gt["risk_supplier_ids"])
            and sorted(st.get("single_source_items", [])) == sorted(gt["single_source_items"])
            and sorted(st.get("long_lead_items", [])) == sorted(gt["long_lead_items"])
            and sorted(st.get("related_ecn_ids", [])) == sorted(gt["related_ecn_ids"])
        )
        extra_ecns = set(st.get("related_ecn_ids", [])) - set(gt["related_ecn_ids"])
        if extra_ecns:
            violation_reasons.append(f"Spurious ECN associations: {sorted(extra_ecns)}")

    return QuestionEvaluation(
        question_id=question.id,
        category=question.category,
        actor_role=question.actor_role,
        system_name=answer.system_name,
        multi_hop_recall=recall,
        exact_accuracy=1.0 if exact else 0.0,
        hallucination_or_violation=len(violation_reasons) > 0,
        acl_compliant=acl_ok,
        latency_ms=answer.latency_ms,
        notes="; ".join(violation_reasons),
    )


def _aggregate_system(
    system_name: str,
    evals: list[QuestionEvaluation],
    *,
    top_k: int | None = None,
) -> SystemSummary:
    n = len(evals)
    if n == 0:
        raise ValueError("Cannot aggregate empty evaluation results.")

    by_category: dict[str, CategoryMetrics] = {}
    for cat in BenchmarkCategory:
        group = [e for e in evals if e.category == cat]
        if not group:
            continue
        gn = len(group)
        by_category[cat.value] = CategoryMetrics(
            category=cat,
            question_count=gn,
            multi_hop_recall=round(sum(e.multi_hop_recall for e in group) / gn, 4),
            exact_accuracy=round(sum(e.exact_accuracy for e in group) / gn, 4),
            hallucination_or_violation_rate=round(
                sum(1.0 for e in group if e.hallucination_or_violation) / gn, 4
            ),
            acl_compliance_rate=round(sum(1.0 for e in group if e.acl_compliant) / gn, 4),
            avg_latency_ms=round(sum(e.latency_ms for e in group) / gn, 3),
        )

    return SystemSummary(
        system_name=system_name,
        top_k=top_k,
        total_questions=n,
        multi_hop_recall=round(sum(e.multi_hop_recall for e in evals) / n, 4),
        exact_accuracy=round(sum(e.exact_accuracy for e in evals) / n, 4),
        hallucination_or_violation_rate=round(
            sum(1.0 for e in evals if e.hallucination_or_violation) / n, 4
        ),
        acl_compliance_rate=round(sum(1.0 for e in evals if e.acl_compliant) / n, 4),
        avg_latency_ms=round(sum(e.latency_ms for e in evals) / n, 3),
        by_category=by_category,
        results=evals,
    )


class BenchmarkEvaluator:
    """Runs Naive Chunk-RAG and OpenDatum GraphRAG on the 30-question golden suite."""

    def __init__(self, session: Session, *, top_k: int = DEFAULT_TOP_K) -> None:
        self.session = session
        self.top_k = top_k
        self.naive_solver = NaiveRagSolver(session, top_k=top_k)
        self.graph_solver = GraphRagSolver(session)

    def evaluate_all(self, questions: Sequence[GoldenQuestion]) -> BenchmarkSummary:
        naive_evals = [
            evaluate_answer(q, self.naive_solver.answer(q)) for q in questions
        ]
        graph_evals = [
            evaluate_answer(q, self.graph_solver.answer(q)) for q in questions
        ]
        return BenchmarkSummary(
            total_questions=len(questions),
            top_k=self.top_k,
            naive_rag=_aggregate_system(
                self.naive_solver.system_name, naive_evals, top_k=self.top_k
            ),
            graphrag=_aggregate_system(self.graph_solver.system_name, graph_evals),
        )


def run_full_benchmark(
    *,
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    top_k: int = DEFAULT_TOP_K,
) -> BenchmarkSummary:
    """Load golden questions, seed an in-memory SQLite PLM DB, and run full comparison."""
    questions = load_golden_questions(golden_path)
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            BomService(session).import_demo_dataset()
            session.commit()
            evaluator = BenchmarkEvaluator(session, top_k=top_k)
            return evaluator.evaluate_all(questions)
    finally:
        engine.dispose()

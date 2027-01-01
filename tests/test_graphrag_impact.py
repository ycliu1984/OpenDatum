"""100% offline tests for the deterministic read-only multi-level ECN impact engine."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from opendatum.bom.enums import AclLevel, RevisionRule
from opendatum.bom.models import BomEdge, EcnRecord, Item, ItemRevision, PinLedger, Supplier
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME
from opendatum.bom.service import BomService
from opendatum.db import Base, create_db_engine
from opendatum.graphrag.impact import EcnImpactAnalyzer, resolve_clearance


def _plm_snapshot(session: Session) -> dict[str, list[tuple[Any, ...]]]:
    return {
        "suppliers": [
            (s.supplier_id, s.name, s.lead_time_days, s.is_single_source)
            for s in session.scalars(select(Supplier).order_by(Supplier.supplier_id)).all()
        ],
        "items": [
            (i.item_id, i.name, i.acl_level.value)
            for i in session.scalars(select(Item).order_by(Item.item_id)).all()
        ],
        "item_revisions": [
            (r.id, r.item_id, r.major_rev, r.minor_seq, r.lifecycle_state.value, r.unit_cost_usd)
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
def demo_session(session: Session) -> Session:
    svc = BomService(session)
    svc.import_demo_dataset()
    session.commit()
    return session


def test_resolve_clearance_fail_closed() -> None:
    assert resolve_clearance("public") == AclLevel.PUBLIC
    assert resolve_clearance("engineer") == AclLevel.PUBLIC
    assert resolve_clearance("unknown_partner_role") == AclLevel.PUBLIC
    assert resolve_clearance("restricted") == AclLevel.RESTRICTED
    assert resolve_clearance("admin") == AclLevel.RESTRICTED
    assert resolve_clearance(AclLevel.RESTRICTED) == AclLevel.RESTRICTED


def test_multilevel_where_used_qty_multiplication_and_acl_lock_public(
    demo_session: Session,
) -> None:
    before = _plm_snapshot(demo_session)
    analyzer = EcnImpactAnalyzer(demo_session)
    report = analyzer.analyze(
        "PRT-BRG-608ZZ",
        role="public",
        revision_rule=RevisionRule.LATEST_WORKING,
        unit_cost_delta_usd=-0.15,
    )

    assert report.target_item_id == "PRT-BRG-608ZZ"
    assert report.target_is_ghost is False
    assert report.viewer_clearance == AclLevel.PUBLIC
    assert report.where_used_count == 4

    top_by_id = {n.item_id: n for n in report.top_level_products}
    assert sorted(top_by_id) == ["ASM-ARM-101", "ASM-EXO-100"]

    # ASM-ARM-101: ASM-ARM-BASE (2*1=2) + ASM-ARM-JNT (2*3=6) = 8 bearings
    arm = top_by_id["ASM-ARM-101"]
    assert arm.cumulative_qty == pytest.approx(8.0)
    assert arm.target_extended_cost_usd == pytest.approx(8.0 * 1.85)
    assert arm.cost_delta_usd == pytest.approx(8.0 * -0.15)
    assert arm.cost_complete is True
    assert arm.total_bom_cost_usd == pytest.approx(285.40)

    # ASM-EXO-100: ASM-EXO-HIP (2*2=4) + ASM-EXO-KNEE (2*2=4) = 8 bearings,
    # BUT contains restricted ASM-SEC-FW -> cost_complete MUST be locked False!
    exo = top_by_id["ASM-EXO-100"]
    assert exo.cumulative_qty == pytest.approx(8.0)
    assert exo.target_extended_cost_usd == pytest.approx(8.0 * 1.85)
    assert exo.cost_complete is False
    assert exo.total_bom_cost_usd is None
    assert exo.restricted_descendants == ["ASM-SEC-FW"]

    # Overall report MUST lock cost_complete=False and NEVER guess missing BOM cost.
    assert report.total_target_qty_across_top_products == pytest.approx(16.0)
    assert report.cost_complete is False
    assert report.total_impacted_bom_cost_usd is None
    assert report.restricted_nodes_masked == ["ASM-SEC-FW"]
    assert any(RESTRICTED_PLACEHOLDER_NAME in r for r in report.cost_incomplete_reasons)

    # Supplier risks surface single-source & long-lead-time components without leaking restricted.
    risk_items = {r.item_id: r for r in report.supplier_risks}
    assert "PRT-SRV-BUS01" in risk_items
    assert risk_items["PRT-SRV-BUS01"].is_single_source is True
    assert risk_items["PRT-SRV-BUS01"].is_long_lead_time is True
    assert "SINGLE_SOURCE" in risk_items["PRT-SRV-BUS01"].risk_tags
    assert "LONG_LEAD_TIME" in risk_items["PRT-SRV-BUS01"].risk_tags
    assert "PRT-MCU-CTRL" in risk_items
    assert "ASM-SEC-FW" not in risk_items

    # Zero leakage of restricted name or unit cost (145.0) in serialized JSON.
    dumped = report.model_dump_json()
    assert "Restricted Torque-Control Sensor Pack" not in dumped
    assert "145.0" not in dumped

    # Strictly read-only: zero DB mutations.
    assert _plm_snapshot(demo_session) == before


def test_restricted_role_computes_exact_complete_bom_cost(demo_session: Session) -> None:
    analyzer = EcnImpactAnalyzer(demo_session)
    report = analyzer.analyze(
        "PRT-BRG-608ZZ",
        role="restricted",
        revision_rule=RevisionRule.LATEST_WORKING,
    )

    assert report.viewer_clearance == AclLevel.RESTRICTED
    assert report.cost_complete is True
    assert report.restricted_nodes_masked == []

    top_by_id = {n.item_id: n for n in report.top_level_products}
    assert top_by_id["ASM-ARM-101"].cost_complete is True
    assert top_by_id["ASM-ARM-101"].total_bom_cost_usd == pytest.approx(285.40)
    assert top_by_id["ASM-EXO-100"].cost_complete is True
    assert top_by_id["ASM-EXO-100"].total_bom_cost_usd == pytest.approx(307.32)
    assert report.total_impacted_bom_cost_usd == pytest.approx(592.72)


def test_restricted_target_item_masked_and_locked_for_public(demo_session: Session) -> None:
    analyzer = EcnImpactAnalyzer(demo_session)
    report = analyzer.analyze("ASM-SEC-FW", role="public", unit_cost_delta_usd=5.0)

    assert report.target_is_ghost is True
    assert report.target_name == RESTRICTED_PLACEHOLDER_NAME
    assert report.target_unit_cost_usd is None
    assert report.unit_cost_delta_usd is None
    assert report.cost_complete is False
    assert report.total_impacted_bom_cost_usd is None
    assert report.total_target_extended_cost_usd is None
    assert report.total_cost_delta_usd is None
    assert "ASM-SEC-FW" in report.restricted_nodes_masked
    assert all(r.item_id != "ASM-SEC-FW" for r in report.supplier_risks)

    dumped = report.model_dump_json()
    assert "Restricted Torque-Control Sensor Pack" not in dumped
    assert "145.0" not in dumped


def test_restricted_intermediate_node_in_upward_path_masks_and_locks_cost(
    session: Session,
) -> None:
    svc = BomService(session)
    svc.create_item("PRT-LEAF", "Public Leaf Resistor", acl_level=AclLevel.PUBLIC)
    svc.create_initial_revision("PRT-LEAF", unit_cost_usd=2.5)
    svc.freeze_revision("PRT-LEAF", "A", 1)

    svc.create_item("ASM-MID-SECRET", "Classified Crypto Board", acl_level=AclLevel.RESTRICTED)
    svc.create_initial_revision("ASM-MID-SECRET", unit_cost_usd=50.0)
    svc.add_bom_edge("ASM-MID-SECRET", "A", 1, "PRT-LEAF", find_no=10, qty=3.0)
    svc.freeze_revision("ASM-MID-SECRET", "A", 1)

    svc.create_item("ASM-TOP-PROD", "Public Top Product", acl_level=AclLevel.PUBLIC)
    svc.create_initial_revision("ASM-TOP-PROD", unit_cost_usd=10.0)
    svc.add_bom_edge("ASM-TOP-PROD", "A", 1, "ASM-MID-SECRET", find_no=10, qty=2.0)
    svc.freeze_revision("ASM-TOP-PROD", "A", 1)
    session.commit()

    analyzer = EcnImpactAnalyzer(session)
    pub = analyzer.analyze("PRT-LEAF", role="public", unit_cost_delta_usd=1.0)
    by_id = {n.item_id: n for n in pub.impacted_parents}

    mid = by_id["ASM-MID-SECRET"]
    assert mid.is_ghost is True
    assert mid.name == RESTRICTED_PLACEHOLDER_NAME
    assert mid.unit_cost_usd is None
    assert mid.cost_complete is False
    assert mid.total_bom_cost_usd is None
    assert mid.target_extended_cost_usd is None

    top = by_id["ASM-TOP-PROD"]
    assert top.cumulative_qty == pytest.approx(6.0)
    assert top.cost_complete is False
    assert top.total_bom_cost_usd is None
    assert top.target_extended_cost_usd is None
    assert top.cost_delta_usd is None
    assert top.paths[0].has_restricted_node is True
    assert RESTRICTED_PLACEHOLDER_NAME in top.paths[0].display_names

    assert pub.cost_complete is False
    assert pub.total_impacted_bom_cost_usd is None
    assert "Classified Crypto Board" not in pub.model_dump_json()

    # With restricted clearance, full rollup succeeds deterministically:
    # ASM-MID-SECRET = 50 + 3*2.5 = 57.5; ASM-TOP-PROD = 10 + 2*57.5 = 125.0
    priv = analyzer.analyze("PRT-LEAF", role="admin", unit_cost_delta_usd=1.0)
    assert priv.cost_complete is True
    assert priv.total_impacted_bom_cost_usd == pytest.approx(125.0)
    assert priv.total_target_extended_cost_usd == pytest.approx(15.0)
    assert priv.total_cost_delta_usd == pytest.approx(6.0)


def test_single_source_and_long_lead_time_supplier_risks(demo_session: Session) -> None:
    analyzer = EcnImpactAnalyzer(demo_session, long_lead_time_days=28)
    report = analyzer.analyze("PRT-SRV-BUS01", role="public")

    assert report.where_used_count == 2  # ASM-ARM-JNT, ASM-ARM-GRIP
    top_ids = [n.item_id for n in report.top_level_products]
    assert top_ids == ["ASM-ARM-101"]
    # ASM-ARM-JNT (1*3=3) + ASM-ARM-GRIP (1*1=1) = 4 servos per arm
    assert report.top_level_products[0].cumulative_qty == pytest.approx(4.0)
    assert report.cost_complete is True

    srv_risk = next(r for r in report.supplier_risks if r.item_id == "PRT-SRV-BUS01")
    assert srv_risk.supplier_id == "SUP-003"
    assert srv_risk.lead_time_days == 42
    assert srv_risk.is_single_source is True
    assert srv_risk.is_long_lead_time is True
    assert srv_risk.severity == "high"

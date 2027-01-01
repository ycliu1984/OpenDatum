"""Tests for interactive process-plan HTML reporting and ebom-to-mbom CLI selector integration."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from opendatum.mbom import (
    EBOMItem,
    MBOMItem,
    ProcessPlan,
    RoutingOperation,
    draft_routing_and_op_bom,
    flatten_ebom_to_mbom,
    recommend_process_plans,
    render_mbom_sync_report_html,
    switch_to_backup_plan,
    sync_ebom_to_mbom,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_JSON = REPO_ROOT / "examples" / "openexo" / "asm_exo_100_mbom_demo.json"
SKILL_SCRIPT = REPO_ROOT / "skills" / "ebom-to-mbom" / "scripts" / "run_mbom_sync.py"


def _build_synced_demo_view():
    demo = json.loads(DEMO_JSON.read_text(encoding="utf-8"))
    v1_view, _ = flatten_ebom_to_mbom(
        [EBOMItem(**row) for row in demo["ebom_v1"]],
        root_part_number=demo["root_part_number"],
        view_name=demo["view_name"],
        mfg_part_map=demo["mfg_part_map"],
    )
    v1_view.items.extend(MBOMItem(**row) for row in demo["manufacturing_items"])
    v1_routed = draft_routing_and_op_bom(v1_view)
    synced_view, diff = sync_ebom_to_mbom(
        v1_routed,
        [EBOMItem(**row) for row in demo["ebom_v2"]],
        mfg_part_map=demo["mfg_part_map"],
    )
    final_view = draft_routing_and_op_bom(synced_view)
    plans = [
        ProcessPlan(
            plan_id=p["plan_id"],
            mbom_part_number=p["mbom_part_number"],
            plan_name=p["plan_name"],
            config_tags=p["config_tags"],
            priority=p["priority"],
            is_active=p["is_active"],
            operations=[RoutingOperation(**op) for op in p.get("operations", [])],
            notes=p.get("notes", ""),
        )
        for p in demo["process_plans"]
    ]
    return demo, final_view, diff, plans


def test_render_mbom_report_backward_compatible_without_routing_decision(tmp_path: Path) -> None:
    _, final_view, diff, _ = _build_synced_demo_view()
    out_html = tmp_path / "mbom_no_selector.html"

    written = render_mbom_sync_report_html(final_view, out_html, sync_diff=diff)
    assert written == out_html
    html_text = out_html.read_text(encoding="utf-8")

    assert 'id="summary-metrics"' in html_text
    assert 'id="sync-diff-panel"' in html_text
    assert 'id="mbom-items-table"' in html_text
    assert 'id="routing-op-bom-table"' in html_text
    assert 'id="process-plan-panel"' not in html_text
    assert "<script" not in html_text
    assert "http://" not in html_text
    assert "https://" not in html_text


def test_render_mbom_report_with_routing_decision_and_backup_controls(tmp_path: Path) -> None:
    demo, final_view, diff, plans = _build_synced_demo_view()
    dispatch_req = demo["dispatch_request"]

    decision = recommend_process_plans(
        plans,
        mbom_part_number=final_view.root_part_number,
        requested_tags=dispatch_req["requested_tags"],
        required_tags=dispatch_req["required_tags"],
        work_order_id=dispatch_req["work_order_id"],
    )
    switched = switch_to_backup_plan(
        decision,
        backup_plan_id="PLAN-EXO-BACKUP",
        operator="eng.<lin>",
        reason="Autoclave #1 & #2 PM",
    )

    out_html = tmp_path / "mbom_with_selector.html"
    render_mbom_sync_report_html(
        final_view,
        out_html,
        sync_diff=diff,
        routing_decision=switched,
        process_plans=plans,
    )

    html_text = out_html.read_text(encoding="utf-8")

    # Zero external CDN or stylesheet/script URLs
    assert "http://" not in html_text
    assert "https://" not in html_text

    # Process plan panel, ranked candidate table, interactive backup controls, inline JS
    assert 'id="process-plan-panel"' in html_text
    assert "Process Plan Recommendation &amp; Backup Switch" in html_text
    assert 'id="routing-candidates-table"' in html_text
    assert 'id="selected-plan-ops-preview"' in html_text
    assert 'id="manual-override-banner"' in html_text
    assert 'id="restore-recommended-btn"' in html_text
    assert "Switch to Backup" in html_text
    assert "Restore Recommended" in html_text
    assert 'id="opendatum-routing-decision-data"' in html_text
    assert 'id="opendatum-process-plans-data"' in html_text
    assert "<script>" in html_text

    # Proper HTML escaping for operator and override reason
    assert "eng.&lt;lin&gt;" in html_text
    assert "Autoclave #1 &amp; #2 PM" in html_text

    # All 3 plans and selected backup work center appear in report
    assert "PLAN-EXO-PRIMARY" in html_text
    assert "PLAN-EXO-BACKUP" in html_text
    assert "PLAN-EXO-LEGACY" in html_text
    assert "WC-OVEN-B" in html_text


def test_ebom_to_mbom_cli_auto_recommend_and_backup_override(tmp_path: Path) -> None:
    # 1. Auto-recommendation run
    auto_json = tmp_path / "auto_sync.json"
    auto_html = tmp_path / "auto_report.html"
    proc_auto = subprocess.run(
        [
            sys.executable,
            str(SKILL_SCRIPT),
            "--demo-json",
            str(DEMO_JSON),
            "--out-json",
            str(auto_json),
            "--out-html",
            str(auto_html),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_auto.returncode == 0, f"Auto run failed: {proc_auto.stderr}"
    auto_payload = json.loads(auto_json.read_text(encoding="utf-8"))
    auto_decision = auto_payload["routing_decision"]

    assert auto_decision["work_order_id"] == "WO-EXO-2026-001"
    assert auto_decision["recommended_plan_id"] == "PLAN-EXO-PRIMARY"
    assert auto_decision["selected_plan_id"] == "PLAN-EXO-PRIMARY"
    assert auto_decision["is_manual_override"] is False
    assert [c["plan_id"] for c in auto_decision["candidates"]] == [
        "PLAN-EXO-PRIMARY",
        "PLAN-EXO-BACKUP",
        "PLAN-EXO-LEGACY",
    ]
    assert auto_decision["candidates"][2]["eligible"] is False

    auto_html_text = auto_html.read_text(encoding="utf-8")
    assert 'id="process-plan-panel"' in auto_html_text
    assert "WC-AUTOCLAVE-01" in auto_html_text
    assert "http://" not in auto_html_text
    assert "https://" not in auto_html_text

    # 2. Backup override run with explicit CLI flags
    override_json = tmp_path / "override_sync.json"
    override_html = tmp_path / "override_report.html"
    proc_override = subprocess.run(
        [
            sys.executable,
            str(SKILL_SCRIPT),
            "--demo-json",
            str(DEMO_JSON),
            "--requested-tags",
            "plant-tw,autoclave",
            "--required-tags",
            "plant-tw,iso-13485",
            "--backup-plan-id",
            "PLAN-EXO-BACKUP",
            "--operator",
            "eng.chen",
            "--override-reason",
            "Autoclave scheduled maintenance",
            "--out-json",
            str(override_json),
            "--out-html",
            str(override_html),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_override.returncode == 0, f"Override run failed: {proc_override.stderr}"
    override_payload = json.loads(override_json.read_text(encoding="utf-8"))
    override_decision = override_payload["routing_decision"]

    assert override_decision["recommended_plan_id"] == "PLAN-EXO-PRIMARY"
    assert override_decision["selected_plan_id"] == "PLAN-EXO-BACKUP"
    assert override_decision["is_manual_override"] is True
    assert override_decision["override_by"] == "eng.chen"
    assert override_decision["override_reason"] == "Autoclave scheduled maintenance"

    override_html_text = override_html.read_text(encoding="utf-8")
    assert "eng.chen" in override_html_text
    assert "Autoclave scheduled maintenance" in override_html_text
    assert "WC-OVEN-B" in override_html_text
    assert "http://" not in override_html_text
    assert "https://" not in override_html_text

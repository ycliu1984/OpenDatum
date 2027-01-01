"""End-to-end tests for the offline MBOM sync/routing HTML report and ebom-to-mbom skill."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from opendatum.mbom import (
    EBOMItem,
    MBOMItem,
    draft_routing_and_op_bom,
    flatten_ebom_to_mbom,
    render_mbom_sync_report_html,
    sync_ebom_to_mbom,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_JSON = REPO_ROOT / "examples" / "openexo" / "asm_exo_100_mbom_demo.json"
SKILL_DIR = REPO_ROOT / "skills" / "ebom-to-mbom"
SKILL_MD = SKILL_DIR / "SKILL.md"
SKILL_SCRIPT = SKILL_DIR / "scripts" / "run_mbom_sync.py"


def test_end_to_end_demo_json_sync_routing_and_offline_html(tmp_path: Path) -> None:
    assert DEMO_JSON.is_file()
    demo = json.loads(DEMO_JSON.read_text(encoding="utf-8"))

    ebom_v1 = [EBOMItem(**row) for row in demo["ebom_v1"]]
    ebom_v2 = [EBOMItem(**row) for row in demo["ebom_v2"]]
    mfg_items = [MBOMItem(**row) for row in demo["manufacturing_items"]]

    v1_view, phantoms = flatten_ebom_to_mbom(
        ebom_v1,
        root_part_number=demo["root_part_number"],
        view_name=demo["view_name"],
        mfg_part_map=demo["mfg_part_map"],
    )
    assert phantoms == ["PH-EXO-LEG-KIT"]

    v1_by_mfg = {item.mfg_part_number: item for item in v1_view.items}
    assert "PH-EXO-LEG-KIT" not in v1_by_mfg
    assert v1_by_mfg["MFG-TW-STR-CARBON-01"].quantity == 4.0
    assert v1_by_mfg["MFG-TW-STR-CARBON-01"].flattened_from == ["PH-EXO-LEG-KIT"]
    assert v1_by_mfg["PRT-FST-M3X12"].quantity == 8.0

    # Attach manufacturing fixtures/tooling and draft initial routing
    v1_view.items.extend(mfg_items)
    v1_routed = draft_routing_and_op_bom(v1_view)

    # Re-sync with EBOM v2 and refresh routing without overwriting assigned ops
    synced_view, diff = sync_ebom_to_mbom(
        v1_routed,
        ebom_v2,
        mfg_part_map=demo["mfg_part_map"],
    )
    final_view = draft_routing_and_op_bom(synced_view)

    assert diff.added_from_ebom == ["PRT-CBL-HARN-SHLD"]
    assert diff.updated_from_ebom == ["PRT-FST-M3X12"]
    assert diff.removed_ebom_items == ["PRT-CBL-HARN"]
    assert diff.flattened_phantoms == ["PH-EXO-LEG-KIT"]
    assert diff.preserved_mfg_items == [
        "TOOL-CARBON-LAYUP-01",
        "FIX-HIP-ALIGN-JIG-01",
        "FIX-FINAL-TORQUE-GAUGE",
    ]
    assert diff.orphaned_operation_links == ["OP30:PRT-CBL-HARN"]

    final_by_mfg = {item.mfg_part_number: item for item in final_view.items}
    assert final_by_mfg["PRT-FST-M3X12"].quantity == 12.0
    assert final_by_mfg["TOOL-CARBON-LAYUP-01"].locked_by_mfg is True
    assert final_by_mfg["TOOL-CARBON-LAYUP-01"].operation_code == "OP10"
    assert final_by_mfg["FIX-HIP-ALIGN-JIG-01"].operation_code == "OP20"
    assert final_by_mfg["FIX-FINAL-TORQUE-GAUGE"].operation_code == "OP40"

    ops_by_code = {op.op_code: op for op in final_view.operations}
    assert list(ops_by_code) == ["OP10", "OP20", "OP30", "OP40"]
    assert "TOOL-CARBON-LAYUP-01" in ops_by_code["OP10"].assigned_fixtures
    assert "FIX-HIP-ALIGN-JIG-01" in ops_by_code["OP20"].assigned_fixtures
    assert "PRT-CBL-HARN-SHLD" in ops_by_code["OP30"].consumed_part_numbers
    assert "FIX-FINAL-TORQUE-GAUGE" in ops_by_code["OP40"].assigned_fixtures

    # Render 100% offline HTML report (including XSS escaping check via title)
    out_html = tmp_path / "asm_exo_100_mbom_report.html"
    written = render_mbom_sync_report_html(
        final_view,
        out_html,
        sync_diff=diff,
        title="ASM-EXO-100 <MBOM & Sync>",
    )
    assert written == out_html
    html_text = out_html.read_text(encoding="utf-8")

    # 100% offline: zero external CDN links
    assert "http://" not in html_text
    assert "https://" not in html_text
    assert "<style>" in html_text

    # Proper HTML escaping
    assert "ASM-EXO-100 &lt;MBOM &amp; Sync&gt;" in html_text

    # Summary cards, MBOM badges, Routing Op-BOM table, and Sync Diff panel
    assert 'id="summary-metrics"' in html_text
    assert 'id="mbom-items-table"' in html_text
    assert 'id="routing-op-bom-table"' in html_text
    assert 'id="sync-diff-panel"' in html_text
    assert "MANUFACTURING" in html_text
    assert "LOCKED BY MFG" in html_text
    assert "from: PH-EXO-LEG-KIT" in html_text
    assert "TOOL-CARBON-LAYUP-01" in html_text
    assert "FIX-HIP-ALIGN-JIG-01" in html_text
    assert "OP30:PRT-CBL-HARN" in html_text
    assert "PRT-CBL-HARN-SHLD" in html_text


def test_ebom_to_mbom_skill_entrypoint_and_conventions(tmp_path: Path) -> None:
    assert SKILL_MD.is_file()
    assert SKILL_SCRIPT.is_file()
    assert not (SKILL_DIR / "README.md").exists()
    assert not (SKILL_DIR / "CHANGELOG.md").exists()

    skill_text = SKILL_MD.read_text(encoding="utf-8")
    assert len(skill_text.splitlines()) <= 500
    assert "name: ebom-to-mbom" in skill_text

    out_json = tmp_path / "mbom_sync_out.json"
    out_html = tmp_path / "mbom_sync_report.html"

    proc = subprocess.run(
        [
            sys.executable,
            str(SKILL_SCRIPT),
            "--demo-json",
            str(DEMO_JSON),
            "--out-json",
            str(out_json),
            "--out-html",
            str(out_html),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode == 0, f"Skill script failed: {proc.stderr}"
    stdout_payload = json.loads(proc.stdout)
    file_payload = json.loads(out_json.read_text(encoding="utf-8"))

    assert stdout_payload == file_payload
    assert stdout_payload["root_part_number"] == "ASM-EXO-100"
    assert stdout_payload["v1_flattened_phantoms"] == ["PH-EXO-LEG-KIT"]
    assert stdout_payload["sync_diff"]["added_from_ebom"] == ["PRT-CBL-HARN-SHLD"]
    assert stdout_payload["sync_diff"]["removed_ebom_items"] == ["PRT-CBL-HARN"]
    assert stdout_payload["sync_diff"]["orphaned_operation_links"] == ["OP30:PRT-CBL-HARN"]
    assert len(stdout_payload["sync_diff"]["preserved_mfg_items"]) == 3

    assert out_html.is_file()
    html_text = out_html.read_text(encoding="utf-8")
    assert "http://" not in html_text
    assert "https://" not in html_text
    assert 'id="sync-diff-panel"' in html_text

"""100% offline tests for single-file interactive HTML reporting and unified opendatum CLI."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy.orm import sessionmaker

from opendatum import cli
from opendatum.bom.enums import RevisionRule
from opendatum.bom.service import BomService
from opendatum.db import Base, create_db_engine
from opendatum.graphrag.impact import EcnImpactAnalyzer
from opendatum.reporting.html_report import render_blueprint_html, render_bom_ecn_html

REPO_ROOT = Path(__file__).resolve().parent.parent
TRAP_PDF = REPO_ROOT / "examples" / "blueprints" / "asm_exo_100_a1_trap.pdf"
CLEAN_PDF = REPO_ROOT / "examples" / "blueprints" / "asm_arm_101_a1_clean.pdf"


def _load_demo_report_script() -> Any:
    path = REPO_ROOT / "scripts" / "generate_demo_report.py"
    spec = importlib.util.spec_from_file_location("demo_report_gen", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _assert_strictly_offline_html(html_text: str) -> None:
    lower = html_text.lower()
    assert "<!doctype html>" in lower
    assert "http://" not in lower
    assert "https://" not in lower
    assert "<style>" in lower
    assert "<script>" in lower
    assert CJK_RE.search(html_text) is None, "Rendered HTML must be strictly English (no CJK)."


def _run_cli_json(
    capsys: pytest.CaptureFixture[str], argv: list[str]
) -> tuple[int, dict[str, Any]]:
    code = cli.main(argv)
    captured = capsys.readouterr()
    payload: dict[str, Any] = json.loads(captured.out)
    return code, payload


# --------------------------------------------------------------------------- HTML reporting tests
def test_blueprint_html_report_is_offline_interactive_and_acl_safe() -> None:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            svc = BomService(session)
            svc.import_demo_dataset()
            session.commit()

            bundle = cli.run_mock_demo_blueprint_verification(TRAP_PDF, svc, dpi=120)
            impact = EcnImpactAnalyzer(session).analyze(
                "PRT-BRG-608ZZ", role="public", revision_rule=RevisionRule.LATEST_WORKING
            )
    finally:
        engine.dispose()

    html_text = render_blueprint_html(bundle, pdf_source=TRAP_PDF, ecn_impact=impact, dpi=120)
    _assert_strictly_offline_html(html_text)

    # Auto-Fit blueprint viewport + embedded Base64 raster + SVG BBox / layer controls.
    assert "data:image/png;base64," in html_text
    assert 'id="canvas-scroll"' in html_text
    assert 'data-aspect-ratio="' in html_text
    assert "fitBlueprintToViewport" in html_text
    assert 'data-layer="bom"' in html_text
    assert 'data-layer="diff"' in html_text
    assert 'data-layer-toggle="diff"' in html_text
    assert 'data-row-key="item:PRT-BRG-608ZZ"' in html_text
    assert 'data-bbox-key="item:PRT-BRG-608ZZ"' in html_text
    assert 'data-target-key="item:PRT-BRG-608ZZ"' in html_text
    assert "AnnotationDiffRegion" in html_text

    # Compact 2-tier Sticky Summary: verdict, breaker, title block spec strip, 3 English KPIs.
    assert 'data-section="sticky-summary"' in html_text
    assert 'class="summary-tier-1"' in html_text
    assert 'class="summary-tier-2"' in html_text
    assert "CIRCUIT BREAKER TRIPPED" in html_text
    assert 'class="tb-spec-strip"' in html_text
    assert "ASM-EXO-100" in html_text
    assert "A.1" in html_text
    assert "MODULAR ASSISTIVE EXOSKELETON UNIT" in html_text
    assert "N/A ASSEMBLY" in html_text
    assert 'data-jump-tab="bom"' in html_text
    assert 'data-jump-tab="guard"' in html_text
    assert 'data-jump-tab="review"' in html_text
    assert "BOM Rows" in html_text
    assert "Guard Issues" in html_text
    assert "Lead Accepted" in html_text

    # Standard ARIA tablist with 3 compact English single-line tabs + count badges + 3 tabpanels.
    assert 'role="tablist"' in html_text
    assert len(re.findall(r'<button[^>]+role="tab"', html_text)) == 3
    assert len(re.findall(r'<div[^>]+role="tabpanel"', html_text)) == 3
    assert "BOM &amp; Title" in html_text
    assert "Guard Checks" in html_text
    assert "AI Review" in html_text
    assert html_text.count('class="tab-badge"') == 3
    assert "white-space: nowrap;" in html_text
    assert "font-variant-numeric: tabular-nums;" in html_text

    # Trap PDF has blocker/warning issues -> Guard Checks tab is selected by default.
    assert 'id="subtab-guard" role="tab" aria-selected="true"' in html_text
    assert 'id="subtab-bom" role="tab" aria-selected="false"' in html_text
    assert 'id="subtab-review" role="tab" aria-selected="false"' in html_text

    # Guard Checks alerts are severity-ranked with 3px left accent classes.
    assert "sev-blocker" in html_text
    assert "sev-warning" in html_text
    assert "sev-info" in html_text
    blocker_pos = html_text.index('data-severity="blocker"')
    warning_pos = html_text.index('data-severity="warning"')
    info_pos = html_text.index('data-severity="info"')
    assert blocker_pos < warning_pos < info_pos

    # Adversarial Review: accepted cards expanded; rejected noise & perspectives in <details>.
    accepted_block = re.search(
        r'data-section="lead-accepted".*?(<details class="collapse-box" '
        r'data-collapse="rejected-findings">)',
        html_text,
        re.DOTALL,
    )
    assert accepted_block is not None
    assert "LEAD: ACCEPT" in accepted_block.group(0)
    assert "LEAD: REJECT" not in accepted_block.group(0)

    rejected_details = re.search(
        r'<details class="collapse-box" data-collapse="rejected-findings">(.*?)</details>',
        html_text,
        re.DOTALL,
    )
    assert rejected_details is not None
    assert "<summary>" in rejected_details.group(1)
    assert "LEAD: REJECT" in rejected_details.group(1)

    persp_details = re.search(
        r'<details class="collapse-box" data-collapse="perspective-details">(.*?)</details>',
        html_text,
        re.DOTALL,
    )
    assert persp_details is not None
    assert "<summary>" in persp_details.group(1)
    assert "Extraction Skeptic" in persp_details.group(1)

    # ACL Ghost placeholder enforced; restricted secrets MUST NEVER appear.
    assert "[RESTRICTED SUB-ASSEMBLY]" in html_text
    assert "COST COMPLETE = FALSE (LOCKED)" in html_text
    assert "SECRET TORQUE SENSOR PACK" not in html_text
    assert "Restricted Torque-Control Sensor Pack" not in html_text


def test_clean_blueprint_html_defaults_to_bom_tab() -> None:
    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            svc = BomService(session)
            svc.import_demo_dataset()
            session.commit()
            bundle = cli.run_mock_demo_blueprint_verification(CLEAN_PDF, svc, dpi=120)
    finally:
        engine.dispose()

    html_text = render_blueprint_html(bundle, pdf_source=CLEAN_PDF, dpi=120)
    _assert_strictly_offline_html(html_text)
    assert 'id="subtab-bom" role="tab" aria-selected="true"' in html_text
    assert 'id="subtab-guard" role="tab" aria-selected="false"' in html_text
    assert 'data-section="sticky-summary"' in html_text
    assert "GREEN / PASS" in html_text


def test_github_pages_workflow_is_valid_static_deployment() -> None:
    workflow_path = REPO_ROOT / ".github" / "workflows" / "pages.yml"
    raw = workflow_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in raw

    data = yaml.safe_load(raw.decode("utf-8"))
    # PyYAML parses unquoted 'on:' as boolean True.
    triggers = data.get(True) or data.get("on")
    assert "workflow_dispatch" in triggers
    assert triggers["push"]["branches"] == ["main"]
    assert "examples/reports/**" in triggers["push"]["paths"]
    assert "packages/core/reporting/**" in triggers["push"]["paths"]
    assert ".github/workflows/pages.yml" in triggers["push"]["paths"]

    assert data["permissions"] == {
        "contents": "read",
        "pages": "write",
        "id-token": "write",
    }
    assert data["concurrency"]["group"] == "pages"

    steps = data["jobs"]["deploy"]["steps"]
    uses_list = [step.get("uses", "") for step in steps]
    assert any(u.startswith("actions/configure-pages@") for u in uses_list)
    assert any(u.startswith("actions/upload-pages-artifact@") for u in uses_list)
    assert any(u.startswith("actions/deploy-pages@") for u in uses_list)
    run_text = "\n".join(step.get("run", "") for step in steps)
    assert "_site/index.html" in run_text
    assert "_site/asm_exo_100_trap_report.html" in run_text
    assert "pip install" not in run_text


def test_bom_ecn_standalone_html_report_is_offline() -> None:
    gen = _load_demo_report_script()
    pin_diff = gen._build_demo_pin_diff()

    engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        with factory() as session:
            svc = BomService(session)
            svc.import_demo_dataset()
            session.commit()
            impact = EcnImpactAnalyzer(session).analyze("PRT-BRG-608ZZ", role="public")
    finally:
        engine.dispose()

    html_text = render_bom_ecn_html(pin_diff=pin_diff, ecn_impact=impact)
    _assert_strictly_offline_html(html_text)
    assert "PIN 1:1 Structural Diff" in html_text
    assert "ECN Multi-Level Where-Used Impact" in html_text
    assert "[RESTRICTED SUB-ASSEMBLY]" in html_text
    assert "N/A (Locked)" in html_text
    assert "SINGLE_SOURCE" in html_text
    assert "LONG_LEAD_TIME" in html_text


# --------------------------------------------------------------------------- CLI tests
def test_cli_bom_commands_safe_dry_run_confirm_and_pin_diff(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_url = f"sqlite:///{(tmp_path / 'bom_cli.db').as_posix()}"

    code, seeded = _run_cli_json(capsys, ["bom", "seed-demo", "--db", db_url, "--json"])
    assert code == 0 and seeded["ok"] is True
    assert seeded["created"]["items"] > 0

    # Read-only where-used (--json placed before subcommand works too)
    code, wu = _run_cli_json(
        capsys, ["--json", "--db", db_url, "bom", "where-used", "--item-id", "PRT-BRG-608ZZ"]
    )
    assert code == 0 and wu["ok"] is True
    assert wu["result"]["where_used_count"] == 4
    assert wu["result"]["top_level_products"] == ["ASM-ARM-101", "ASM-EXO-100"]

    # Shared part protection without --strategy -> clean structured JSON error (exit 2)
    code, err = _run_cli_json(
        capsys,
        [
            "bom",
            "revise",
            "--item-id",
            "PRT-BRG-608ZZ",
            "--change-type",
            "METADATA_ONLY",
            "--reason",
            "Dual-source test",
            "--unit-cost",
            "1.70",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 2 and err["ok"] is False
    assert err["error_type"] == "SharedPartProtectionError"

    # Safe default dry-run for pin (no --confirm -> rolled back!)
    code, pin_dry = _run_cli_json(
        capsys,
        [
            "bom",
            "pin",
            "--item-id",
            "ASM-EXO-100",
            "--rule",
            "LATEST_FROZEN",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and pin_dry["ok"] is True
    assert pin_dry["dry_run"] is True and pin_dry["applied"] is False

    # Confirmed pin #1
    code, pin1 = _run_cli_json(
        capsys,
        [
            "bom",
            "pin",
            "--item-id",
            "ASM-EXO-100",
            "--rule",
            "LATEST_FROZEN",
            "--confirm",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and pin1["applied"] is True
    pin_code_1 = pin1["pin"]["pin_code"]

    # Confirmed revise + freeze on shared part PRT-BRG-608ZZ with explicit notify_bump
    code, rev_res = _run_cli_json(
        capsys,
        [
            "bom",
            "revise",
            "--item-id",
            "PRT-BRG-608ZZ",
            "--change-type",
            "METADATA_ONLY",
            "--reason",
            "ECN cost update",
            "--unit-cost",
            "1.70",
            "--strategy",
            "notify_bump",
            "--confirm",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and rev_res["applied"] is True
    assert rev_res["result"]["revision"] == "A.2"

    code, frz = _run_cli_json(
        capsys,
        [
            "bom",
            "freeze",
            "--item-id",
            "PRT-BRG-608ZZ",
            "--rev",
            "A.2",
            "--confirm",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and frz["applied"] is True
    assert frz["revision"]["lifecycle_state"] == "Frozen"

    # Confirmed pin #2 and pin-diff + offline HTML export
    code, pin2 = _run_cli_json(
        capsys,
        [
            "bom",
            "pin",
            "--item-id",
            "ASM-EXO-100",
            "--rule",
            "LATEST_FROZEN",
            "--confirm",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and pin2["applied"] is True
    pin_code_2 = pin2["pin"]["pin_code"]

    diff_html_path = tmp_path / "pin_diff.html"
    code, diff = _run_cli_json(
        capsys,
        [
            "bom",
            "pin-diff",
            "--pin-a",
            pin_code_1,
            "--pin-b",
            pin_code_2,
            "--out-html",
            str(diff_html_path),
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and diff["ok"] is True
    assert diff["report"]["identical"] is False
    assert any(
        item["kind"] == "revision_changed" and item["item_id"] == "PRT-BRG-608ZZ"
        for item in diff["report"]["items"]
    )
    assert diff_html_path.is_file()
    _assert_strictly_offline_html(diff_html_path.read_text(encoding="utf-8"))

    # Release-tree dry-run then confirm
    code, rel_dry = _run_cli_json(
        capsys,
        [
            "bom",
            "release-tree",
            "--pin-code",
            pin_code_2,
            "--max-depth",
            "1",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and rel_dry["dry_run"] is True and rel_dry["applied"] is False

    code, rel_ok = _run_cli_json(
        capsys,
        [
            "bom",
            "release-tree",
            "--pin-code",
            pin_code_2,
            "--max-depth",
            "1",
            "--confirm",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and rel_ok["applied"] is True
    assert len(rel_ok["result"]["released"]) >= 1


def test_cli_blueprint_verify_mock_demo_and_html(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_html = tmp_path / "trap_verify.html"
    code, res = _run_cli_json(
        capsys,
        [
            "blueprint",
            "verify",
            "--pdf",
            str(TRAP_PDF),
            "--mock-demo",
            "--out-html",
            str(out_html),
            "--dpi",
            "120",
            "--json",
        ],
    )
    assert code == 0 and res["ok"] is True
    assert res["bundle"]["verdict"] == "REJECT"
    assert res["bundle"]["light"] == "red"
    assert res["bundle"]["circuit_breaker_tripped"] is True
    assert out_html.is_file()

    html_text = out_html.read_text(encoding="utf-8")
    _assert_strictly_offline_html(html_text)
    assert "data:image/png;base64," in html_text
    assert "[RESTRICTED SUB-ASSEMBLY]" in html_text
    assert "SECRET TORQUE SENSOR PACK" not in html_text

    # Clean blueprint -> PASS (green)
    code_clean, res_clean = _run_cli_json(
        capsys,
        [
            "blueprint",
            "verify",
            "--pdf",
            str(CLEAN_PDF),
            "--mock-demo",
            "--dpi",
            "120",
            "--json",
        ],
    )
    assert code_clean == 0 and res_clean["ok"] is True
    assert res_clean["bundle"]["verdict"] == "PASS"
    assert res_clean["bundle"]["light"] == "green"


def test_cli_ecn_impact_public_vs_restricted_and_html(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_url = f"sqlite:///{(tmp_path / 'ecn_cli.db').as_posix()}"
    code, _ = _run_cli_json(capsys, ["bom", "seed-demo", "--db", db_url, "--json"])
    assert code == 0

    out_html = tmp_path / "ecn_impact.html"
    code, pub = _run_cli_json(
        capsys,
        [
            "ecn",
            "impact",
            "--item-id",
            "PRT-BRG-608ZZ",
            "--role",
            "public",
            "--out-html",
            str(out_html),
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and pub["ok"] is True
    assert pub["report"]["cost_complete"] is False
    assert pub["report"]["total_impacted_bom_cost_usd"] is None
    assert pub["report"]["restricted_nodes_masked"] == ["ASM-SEC-FW"]
    assert out_html.is_file()
    _assert_strictly_offline_html(out_html.read_text(encoding="utf-8"))

    code, priv = _run_cli_json(
        capsys,
        [
            "ecn",
            "impact",
            "--item-id",
            "PRT-BRG-608ZZ",
            "--role",
            "restricted",
            "--db",
            db_url,
            "--json",
        ],
    )
    assert code == 0 and priv["ok"] is True
    assert priv["report"]["cost_complete"] is True
    assert priv["report"]["total_impacted_bom_cost_usd"] == pytest.approx(592.72)


def test_generate_demo_report_is_idempotent_and_offline(tmp_path: Path) -> None:
    gen = _load_demo_report_script()
    out_file = tmp_path / "asm_exo_100_trap_report.html"
    first = gen.generate_demo_report(output_path=out_file, dpi=120)
    second = gen.generate_demo_report(output_path=out_file, dpi=120)
    assert first is True
    assert second is False

    html_text = out_file.read_text(encoding="utf-8")
    _assert_strictly_offline_html(html_text)
    assert "data:image/png;base64," in html_text
    assert "AnnotationDiffRegion" in html_text
    assert "[RESTRICTED SUB-ASSEMBLY]" in html_text
    assert "PIN 1:1 Structural Diff" in html_text
    assert "ECN Multi-Level Where-Used Impact" in html_text

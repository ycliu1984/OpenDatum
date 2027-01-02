"""Release verification tests for OpenDatum v0.2.0 version bump and GitHub Pages artifacts."""

from __future__ import annotations

from pathlib import Path
import tomllib

import opendatum

REPO_ROOT = Path(__file__).resolve().parents[1]
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
PAGES_ROOT = REPO_ROOT / "examples" / "reports"
PAGES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "pages.yml"
README_PATH = REPO_ROOT / "README.md"
CHANGELOG_PATH = REPO_ROOT / "CHANGELOG.md"


def test_version_is_0_2_0() -> None:
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == "0.2.0"
    assert opendatum.__version__ == "0.2.0"


def test_github_pages_root_and_workflow_include_all_v02_demos() -> None:
    index_html = PAGES_ROOT / "index.html"
    viewer_html = PAGES_ROOT / "3d-ecn-viewer.html"
    mbom_html = PAGES_ROOT / "mbom-routing-report.html"

    assert index_html.is_file()
    assert viewer_html.is_file()
    assert mbom_html.is_file()

    workflow_text = PAGES_WORKFLOW.read_text(encoding="utf-8")
    assert "index.html" in workflow_text
    assert "3d-ecn-viewer.html" in workflow_text
    assert "mbom-routing-report.html" in workflow_text


def test_index_html_preserves_v01_report_and_links_v02_demos() -> None:
    index_text = (PAGES_ROOT / "index.html").read_text(encoding="utf-8")

    # Preserved v0.1 ASM-EXO-100 Trap Blueprint & ECN-2026-003 content
    assert "ASM-EXO-100" in index_text
    assert "ECN-2026-003" in index_text

    # Top navigation bar linking all three live demos
    assert 'id="opendatum-demo-nav"' in index_text
    assert 'href="index.html"' in index_text
    assert 'href="3d-ecn-viewer.html"' in index_text
    assert 'href="mbom-routing-report.html"' in index_text


def test_3d_ecn_viewer_html_markers() -> None:
    viewer_text = (PAGES_ROOT / "3d-ecn-viewer.html").read_text(encoding="utf-8")

    assert 'id="opendatum-demo-nav"' in viewer_text
    assert 'href="index.html"' in viewer_text
    assert 'href="mbom-routing-report.html"' in viewer_text
    assert 'id="opendatum-glb-base64"' in viewer_text
    assert '"orphan_3d_nodes":["#105"]' in viewer_text
    assert '"missing_3d_bom_parts":["ASM-SEC-FW"]' in viewer_text
    assert "emissiveIntensity" in viewer_text
    assert "wireframe: true" in viewer_text
    assert "offline-isometric-canvas" in viewer_text


def test_mbom_routing_report_html_markers_and_offline_guarantee() -> None:
    mbom_text = (PAGES_ROOT / "mbom-routing-report.html").read_text(encoding="utf-8")

    # 100% offline guarantee: zero external HTTP/HTTPS URLs
    assert "http://" not in mbom_text
    assert "https://" not in mbom_text

    assert 'id="opendatum-demo-nav"' in mbom_text
    assert 'href="index.html"' in mbom_text
    assert 'href="3d-ecn-viewer.html"' in mbom_text
    assert 'id="summary-metrics"' in mbom_text
    assert 'id="sync-diff-panel"' in mbom_text
    assert 'id="process-plan-panel"' in mbom_text
    assert "PH-EXO-LEG-KIT" in mbom_text
    assert "TOOL-CARBON-LAYUP-01" in mbom_text
    assert "FIX-HIP-ALIGN-JIG-01" in mbom_text
    assert "OP30:PRT-CBL-HARN" in mbom_text
    assert "PLAN-EXO-PRIMARY" in mbom_text
    assert "PLAN-EXO-BACKUP" in mbom_text
    assert "Switch to Backup" in mbom_text
    assert "Restore Recommended" in mbom_text


def test_readme_and_changelog_document_v02_release() -> None:
    readme_text = README_PATH.read_text(encoding="utf-8")
    assert "What's New in v0.2.0" in readme_text
    assert "https://ycliu1984.github.io/OpenDatum/" in readme_text
    assert "https://ycliu1984.github.io/OpenDatum/3d-ecn-viewer.html" in readme_text
    assert "https://ycliu1984.github.io/OpenDatum/mbom-routing-report.html" in readme_text
    assert "step-3d-linker" in readme_text
    assert "ebom-to-mbom" in readme_text

    assert CHANGELOG_PATH.is_file()
    changelog_text = CHANGELOG_PATH.read_text(encoding="utf-8")
    assert "[0.2.0]" in changelog_text

"""End-to-end tests for the 3D ECN viewer HTML generator, step-3d-linker skill, and CAD adapter docs."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import subprocess
import sys

from opendatum.cad import (
    FallbackStepConverter,
    link_assembly_to_ebom,
    render_3d_ecn_viewer_html,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = REPO_ROOT / "examples" / "openexo" / "asm_exo_100.step"
SKILL_DIR = REPO_ROOT / "skills" / "step-3d-linker"
SKILL_MD = SKILL_DIR / "SKILL.md"
SKILL_SCRIPT = SKILL_DIR / "scripts" / "run_step_linker.py"
ADAPTER_DOCS = REPO_ROOT / "docs" / "cad_converter_interfaces.md"

ASM_EXO_100_BOM_PARTS = [
    "ASM-EXO-100",
    "ASM-EXO-HIP",
    "ASM-EXO-KNEE",
    "PRT-STR-CARBON",
    "ASM-CTRL-BOX",
    "ASM-SEC-FW",
    "PRT-BRG-608ZZ",
    "PRT-FST-M3X12",
    "PRT-CBL-HARN",
    "PRT-MCU-CTRL",
]


def test_end_to_end_step_to_3d_ecn_viewer_html(tmp_path: Path) -> None:
    glb_path = tmp_path / "asm_exo_100.glb"
    html_path = tmp_path / "asm_exo_100_ecn_viewer.html"

    tree = FallbackStepConverter().convert_step_to_glb(FIXTURE_PATH, glb_path)
    report = link_assembly_to_ebom(
        tree,
        ASM_EXO_100_BOM_PARTS,
        impacted_part_numbers={"PRT-STR-CARBON", "PRT-CBL-HARN"},
        restricted_part_numbers={"ASM-CTRL-BOX", "PRT-MCU-CTRL"},
    )

    out = render_3d_ecn_viewer_html(glb_path, report, html_path)
    assert out == html_path
    assert html_path.is_file()

    content = html_path.read_text(encoding="utf-8")
    expected_b64 = base64.b64encode(glb_path.read_bytes()).decode("ascii")

    # Self-contained base64 GLB payload and serialized LinkReport JSON
    assert expected_b64 in content
    assert '"orphan_3d_nodes":["#105"]' in content
    assert '"missing_3d_bom_parts":["ASM-SEC-FW"]' in content

    # Pinned non-PRC Three.js importmap + GLTFLoader + OrbitControls
    assert '"importmap"' in content
    assert "https://unpkg.com/three@" in content
    assert "GLTFLoader" in content
    assert "OrbitControls" in content

    # Pulsing red emissive ECN highlight, ACL translucent wireframe ghost, and metallic shading
    assert "emissiveIntensity" in content
    assert "0xff1e1e" in content
    assert "wireframe: true" in content
    assert "transparent: true" in content
    assert "metalness: 0.75" in content

    # Sidebar orphan/missing sections + click-to-focus + offline HTML5 Canvas isometric fallback
    assert "orphan-3d-list" in content
    assert "missing-bom-list" in content
    assert "focusNode" in content
    assert "offline-isometric-canvas" in content
    assert "startOfflineCanvasFallback" in content
    assert "projectIso" in content


def test_step_3d_linker_skill_wrapper_and_conventions(tmp_path: Path) -> None:
    assert SKILL_MD.is_file()
    assert SKILL_SCRIPT.is_file()
    assert not (SKILL_DIR / "README.md").exists()
    assert not (SKILL_DIR / "CHANGELOG.md").exists()

    skill_text = SKILL_MD.read_text(encoding="utf-8")
    assert len(skill_text.splitlines()) <= 500
    assert "name: step-3d-linker" in skill_text

    out_html = tmp_path / "skill_viewer.html"
    proc = subprocess.run(
        [
            sys.executable,
            str(SKILL_SCRIPT),
            "--step",
            str(FIXTURE_PATH),
            "--bom-parts",
            ",".join(ASM_EXO_100_BOM_PARTS),
            "--impacted",
            "PRT-STR-CARBON,PRT-CBL-HARN",
            "--restricted",
            "ASM-CTRL-BOX,PRT-MCU-CTRL",
            "--out-html",
            str(out_html),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode == 0, f"Skill script failed: {proc.stderr}"
    payload = json.loads(proc.stdout)

    assert payload["root_id"] == "#10"
    assert payload["html_path"] == str(out_html)
    report_data = payload["link_report"]
    assert report_data["orphan_3d_nodes"] == ["#105"]
    assert report_data["missing_3d_bom_parts"] == ["ASM-SEC-FW"]
    assert report_data["summary_stats"]["ecn_impacted_nodes"] == 3
    assert report_data["summary_stats"]["acl_restricted_nodes"] == 2
    assert out_html.is_file()
    assert "offline-isometric-canvas" in out_html.read_text(encoding="utf-8")


def test_cad_converter_interfaces_doc_exists_with_required_sections() -> None:
    assert ADAPTER_DOCS.is_file()
    doc_text = ADAPTER_DOCS.read_text(encoding="utf-8")

    assert "CADConverter" in doc_text
    assert "OpenCascade" in doc_text
    assert "cascadio" in doc_text
    assert "OCP" in doc_text
    assert "Siemens NX" in doc_text
    assert "JT" in doc_text
    assert "SolidWorks" in doc_text
    assert "Task Scheduler" in doc_text

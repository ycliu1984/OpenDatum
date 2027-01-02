"""Deterministically build OpenDatum v0.2.0 GitHub Pages demo artifacts."""

from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile

from opendatum.cad import (
    FallbackStepConverter,
    link_assembly_to_ebom,
    render_3d_ecn_viewer_html,
)
from opendatum.mbom import (
    EBOMItem,
    MBOMItem,
    ProcessPlan,
    RoutingOperation,
    draft_routing_and_op_bom,
    flatten_ebom_to_mbom,
    recommend_process_plans,
    render_mbom_sync_report_html,
    sync_ebom_to_mbom,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PAGES_ROOT = REPO_ROOT / "examples" / "reports"
SOURCE_V01_REPORT = PAGES_ROOT / "asm_exo_100_trap_report.html"
STEP_FIXTURE = REPO_ROOT / "examples" / "openexo" / "asm_exo_100.step"
MBOM_DEMO_JSON = REPO_ROOT / "examples" / "openexo" / "asm_exo_100_mbom_demo.json"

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

_NAV_START = "<!-- OPENDATUM-DEMO-NAV-START -->"
_NAV_END = "<!-- OPENDATUM-DEMO-NAV-END -->"
_NAV_STYLE_START = "<!-- OPENDATUM-DEMO-NAV-STYLE-START -->"
_NAV_STYLE_END = "<!-- OPENDATUM-DEMO-NAV-STYLE-END -->"


def _build_nav_assets(
    active_page: str,
    *,
    is_viewport_page: bool = False,
    has_sticky_topbar: bool = False,
) -> tuple[str, str]:
    """Build identical normalized sticky top nav CSS + HTML across all three demos."""
    links = [
        ("index.html", "v0.1 Blueprint &amp; ECN"),
        ("3d-ecn-viewer.html", "v0.2 3D ECN Viewer"),
        ("mbom-routing-report.html", "v0.2 MBOM &amp; Backup Routing"),
    ]
    nav_links = []
    for href, label in links:
        cls = "od-nav-link active" if href == active_page else "od-nav-link"
        nav_links.append(f'<a class="{cls}" href="{href}">{label}</a>')

    page_layout_css = (
        "#viewer-shell{height:calc(100vh - 48px)!important;}"
        if is_viewport_page
        else "html{scrollbar-gutter:stable;}"
    )
    sticky_topbar_css = ".topbar{top:48px!important;}" if has_sticky_topbar else ""

    style_block = (
        f"{_NAV_STYLE_START}\n"
        "<style>"
        f"{page_layout_css}"
        "body{margin:0!important;padding:0!important;}"
        f"{sticky_topbar_css}"
        "#opendatum-demo-nav{"
        "box-sizing:border-box;"
        "position:sticky;"
        "top:0;"
        "left:0;"
        "width:100%;"
        "height:48px;"
        "margin:0;"
        "padding:0 20px;"
        "display:flex;"
        "align-items:center;"
        "justify-content:flex-start;"
        "gap:12px;"
        'font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;'
        "font-size:14px;"
        "line-height:1;"
        "white-space:nowrap;"
        "overflow-x:auto;"
        "background:#070c18;"
        "border-bottom:1px solid #243450;"
        "color:#e2e8f0;"
        "z-index:200;"
        "}"
        "#opendatum-demo-nav *{box-sizing:border-box;line-height:1;}"
        "#opendatum-demo-nav .od-nav-brand{"
        "font-weight:700;"
        "color:#7dd3fc;"
        "letter-spacing:0.03em;"
        "margin-right:4px;"
        "white-space:nowrap;"
        "}"
        "#opendatum-demo-nav .od-nav-link{"
        "display:inline-flex;"
        "align-items:center;"
        "height:30px;"
        "padding:0 12px;"
        "border-radius:5px;"
        "border:1px solid #243450;"
        "background:#101828;"
        "color:#cbd5e1;"
        "text-decoration:none;"
        "font-weight:600;"
        "font-size:14px;"
        "line-height:1;"
        "white-space:nowrap;"
        "flex-shrink:0;"
        "}"
        "#opendatum-demo-nav .od-nav-link:hover{border-color:#38bdf8;color:#f8fafc;}"
        "#opendatum-demo-nav .od-nav-link.active{background:#0369a1;border-color:#38bdf8;color:#ffffff;}"
        "</style>\n"
        f"{_NAV_STYLE_END}"
    )

    nav_block = (
        f"{_NAV_START}\n"
        '<nav id="opendatum-demo-nav" aria-label="OpenDatum Live Demos">'
        '<span class="od-nav-brand">OpenDatum v0.2.0 Demos</span>'
        f'{"".join(nav_links)}'
        "</nav>\n"
        f"{_NAV_END}"
    )
    return style_block, nav_block


def _inject_nav_bar(
    html_text: str,
    active_page: str,
    *,
    is_viewport_page: bool = False,
    has_sticky_topbar: bool = False,
) -> str:
    """Idempotently inject the normalized sticky top demo nav bar into an HTML document."""
    cleaned = re.sub(
        rf"{re.escape(_NAV_STYLE_START)}.*?{re.escape(_NAV_STYLE_END)}\n?",
        "",
        html_text,
        flags=re.DOTALL,
    )
    cleaned = re.sub(
        rf"{re.escape(_NAV_START)}.*?{re.escape(_NAV_END)}\n?",
        "",
        cleaned,
        flags=re.DOTALL,
    )

    style_block, nav_block = _build_nav_assets(
        active_page=active_page,
        is_viewport_page=is_viewport_page,
        has_sticky_topbar=has_sticky_topbar,
    )

    if "</head>" in cleaned:
        cleaned = cleaned.replace("</head>", f"{style_block}\n</head>", 1)
    else:
        cleaned = f"{style_block}\n{cleaned}"

    body_match = re.search(r"<body\b[^>]*>", cleaned, flags=re.IGNORECASE)
    if body_match:
        insert_pos = body_match.end()
        cleaned = f"{cleaned[:insert_pos]}\n{nav_block}\n{cleaned[insert_pos:]}"
    else:
        cleaned = f"{nav_block}\n{cleaned}"
    return cleaned


def build_3d_ecn_viewer(pages_root: Path) -> Path:
    """Generate 3d-ecn-viewer.html from examples/openexo/asm_exo_100.step."""
    out_html = pages_root / "3d-ecn-viewer.html"
    converter = FallbackStepConverter()
    with tempfile.TemporaryDirectory(prefix="opendatum_pages_") as tmp_dir:
        tmp_glb = Path(tmp_dir) / "asm_exo_100.glb"
        tree = converter.convert_step_to_glb(STEP_FIXTURE, tmp_glb)
        report = link_assembly_to_ebom(
            tree,
            ASM_EXO_100_BOM_PARTS,
            impacted_part_numbers={"PRT-STR-CARBON", "PRT-CBL-HARN"},
            restricted_part_numbers={"ASM-CTRL-BOX", "PRT-MCU-CTRL"},
        )
        render_3d_ecn_viewer_html(
            tmp_glb,
            report,
            out_html,
            title="OpenDatum v0.2.0 - ASM-EXO-100 3D ECN Impact Viewer",
        )

    html_text = _inject_nav_bar(
        out_html.read_text(encoding="utf-8"),
        active_page="3d-ecn-viewer.html",
        is_viewport_page=True,
    )
    out_html.write_text(html_text, encoding="utf-8", newline="\n")
    return out_html


def build_mbom_routing_report(pages_root: Path) -> Path:
    """Generate mbom-routing-report.html from examples/openexo/asm_exo_100_mbom_demo.json."""
    out_html = pages_root / "mbom-routing-report.html"
    demo = json.loads(MBOM_DEMO_JSON.read_text(encoding="utf-8"))

    ebom_v1 = [EBOMItem(**row) for row in demo["ebom_v1"]]
    ebom_v2 = [EBOMItem(**row) for row in demo["ebom_v2"]]
    mfg_items = [MBOMItem(**row) for row in demo["manufacturing_items"]]
    mfg_part_map: dict[str, str] = demo["mfg_part_map"]

    v1_view, _ = flatten_ebom_to_mbom(
        ebom_v1,
        root_part_number=demo["root_part_number"],
        view_name=demo["view_name"],
        mfg_part_map=mfg_part_map,
    )
    v1_view.items.extend(mfg_items)
    v1_routed = draft_routing_and_op_bom(v1_view)

    synced_view, sync_diff = sync_ebom_to_mbom(
        v1_routed,
        ebom_v2,
        mfg_part_map=mfg_part_map,
    )
    final_view = draft_routing_and_op_bom(synced_view)

    process_plans = [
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
    dispatch_req = demo["dispatch_request"]
    routing_decision = recommend_process_plans(
        process_plans,
        mbom_part_number=final_view.root_part_number,
        requested_tags=dispatch_req["requested_tags"],
        required_tags=dispatch_req["required_tags"],
        work_order_id=dispatch_req["work_order_id"],
    )

    render_mbom_sync_report_html(
        final_view,
        out_html,
        sync_diff=sync_diff,
        title="OpenDatum v0.2.0 - ASM-EXO-100 MBOM Sync & Backup Routing Report",
        routing_decision=routing_decision,
        process_plans=process_plans,
    )

    html_text = _inject_nav_bar(
        out_html.read_text(encoding="utf-8"),
        active_page="mbom-routing-report.html",
        is_viewport_page=False,
    )
    out_html.write_text(html_text, encoding="utf-8", newline="\n")
    return out_html


def build_index_page(pages_root: Path) -> Path:
    """Preserve the existing v0.1 ASM-EXO-100 report in index.html with top demo navigation."""
    index_html = pages_root / "index.html"
    source_text = SOURCE_V01_REPORT.read_text(encoding="utf-8")
    updated = _inject_nav_bar(
        source_text,
        active_page="index.html",
        is_viewport_page=False,
        has_sticky_topbar=True,
    )
    index_html.write_text(updated, encoding="utf-8", newline="\n")
    return index_html


def main() -> int:
    PAGES_ROOT.mkdir(parents=True, exist_ok=True)
    index_path = build_index_page(PAGES_ROOT)
    viewer_path = build_3d_ecn_viewer(PAGES_ROOT)
    mbom_path = build_mbom_routing_report(PAGES_ROOT)

    print(f"Built GitHub Pages demos in {PAGES_ROOT}:")
    print(f"  - {index_path.name}")
    print(f"  - {viewer_path.name}")
    print(f"  - {mbom_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

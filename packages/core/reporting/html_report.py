"""Pure-Python 100% offline single-file interactive HTML report generator.

Guarantees:
* Zero external network dependencies (no CDN links, no external fonts/scripts/stylesheets,
  zero ``http://`` or ``https://`` references).
* All CSS and JavaScript are inlined; the flattened blueprint raster is embedded as Base64 PNG.
* Strictly renders ACL-masked blueprint fields (``final_report.masked_title_block`` and
  ``final_report.masked_rows``) and never leaks restricted names or guessed missing costs.
* Supports two interactive views (standalone or tabbed in a single file):
  1. Blueprint Proofreading Mode: interactive SVG normalized BBox overlay + AnnotationDiffRegion
     layer + layer toggles + right-side BOM table / guard alerts / Lead Judgment cards /
     Circuit Breaker status with two-way row <-> BBox click highlighting.
  2. BOM / ECN Diff Mode: PIN structural diff table and multi-level ECN Where-Used impact tree,
     cost completeness lock, ACL ghost placeholders, and supplier risk tags.
"""

from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import Literal

import pymupdf

from opendatum.blueprint.schemas import (
    BBox,
    BlueprintVerificationBundle,
    BomRowDraft,
    DeterministicIssue,
)
from opendatum.bom.schemas import RESTRICTED_PLACEHOLDER_NAME, PinDiffReport
from opendatum.graphrag.schemas import EcnImpactReport
from opendatum.review.schemas import (
    FindingDisposition,
    LeadDecision,
    ReviewSeverity,
)

LightColor = Literal["green", "yellow", "red"]

_INLINE_CSS = """
:root {
  --bg: #0f172a;
  --surface: #111c33;
  --card: #16223d;
  --card-alt: #1b2949;
  --border: #2a3b61;
  --text: #e2e8f0;
  --muted: #94a3b8;
  --accent: #38bdf8;
  --green: #22c55e;
  --green-bg: rgba(34, 197, 94, 0.16);
  --yellow: #f59e0b;
  --yellow-bg: rgba(245, 158, 11, 0.18);
  --red: #ef4444;
  --red-bg: rgba(239, 68, 68, 0.18);
  --magenta: #ec4899;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  --sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  padding: 0;
  background: var(--bg);
  color: var(--text);
  font-family: var(--sans);
  font-size: 13px;
  line-height: 1.45;
}
.mono { font-family: var(--mono); }
.topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  background: #0b1325;
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
}
.brand-badge {
  background: linear-gradient(135deg, #0284c7, #2563eb);
  color: #fff;
  font-weight: 700;
  font-size: 11px;
  letter-spacing: 0.08em;
  padding: 4px 8px;
  border-radius: 5px;
}
.brand h1 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}
.brand .sub {
  font-size: 11px;
  color: var(--muted);
}
.tab-bar {
  display: flex;
  gap: 6px;
}
.tab-btn {
  border: 1px solid var(--border);
  background: var(--card);
  color: var(--text);
  padding: 6px 12px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
}
.tab-btn.active {
  background: #0284c7;
  border-color: #38bdf8;
  color: #fff;
}
.offline-pill {
  font-size: 11px;
  color: #7dd3fc;
  border: 1px solid #0369a1;
  background: rgba(2, 132, 199, 0.16);
  padding: 3px 8px;
  border-radius: 999px;
}
.view-pane { display: none; padding: 14px 18px 24px; }
.view-pane.active { display: block; }
.split-grid {
  display: grid;
  grid-template-columns: minmax(420px, 1.25fr) minmax(380px, 1fr);
  gap: 16px;
  align-items: start;
}
@media (max-width: 1100px) {
  .split-grid { grid-template-columns: 1fr; }
}
.panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
}
.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 14px;
  background: var(--card);
  border-bottom: 1px solid var(--border);
}
.panel-head h2 {
  margin: 0;
  font-size: 13px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #cbd5e1;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}
.toggle-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  user-select: none;
  color: var(--text);
}
.zoom-group {
  display: inline-flex;
  gap: 4px;
  align-items: center;
}
.btn-sm {
  border: 1px solid var(--border);
  background: var(--card-alt);
  color: var(--text);
  padding: 3px 8px;
  border-radius: 5px;
  cursor: pointer;
  font-size: 11px;
  font-weight: 600;
}
.btn-sm:hover { border-color: var(--accent); }
.canvas-scroll {
  overflow: auto;
  max-height: 80vh;
  background: #090f1d;
  padding: 12px;
}
.bp-stage {
  position: relative;
  display: inline-block;
  width: 100%;
  transform-origin: top left;
  background: #fff;
  border-radius: 4px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
}
.bp-stage img {
  display: block;
  width: 100%;
  height: auto;
  user-select: none;
}
.bp-overlay {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}
.bbox-rect {
  cursor: pointer;
  transition: fill-opacity 0.15s ease, stroke-width 0.15s ease;
}
.bbox-green { fill: rgba(34, 197, 94, 0.12); stroke: #16a34a; stroke-width: 2; }
.bbox-yellow { fill: rgba(245, 158, 11, 0.16); stroke: #d97706; stroke-width: 2.4; }
.bbox-red { fill: rgba(239, 68, 68, 0.18); stroke: #dc2626; stroke-width: 2.8; }
.bbox-title { fill: rgba(56, 189, 248, 0.12); stroke: #0284c7; stroke-width: 2.2; }
.bbox-diff {
  fill: rgba(236, 72, 153, 0.24);
  stroke: #db2777;
  stroke-width: 3;
  stroke-dasharray: 8 4;
}
.bbox-roi {
  fill: none;
  stroke: #6366f1;
  stroke-width: 2;
  stroke-dasharray: 6 4;
}
.bbox-rect.is-selected {
  fill-opacity: 0.36;
  stroke: #38bdf8 !important;
  stroke-width: 5 !important;
}
.layer-hidden { display: none !important; }
.stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
}
.card h3 {
  margin: 0 0 10px;
  font-size: 12px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: #93c5fd;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.status-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
}
.banner-green { background: var(--green-bg); border-color: var(--green); }
.banner-yellow { background: var(--yellow-bg); border-color: var(--yellow); }
.banner-red { background: var(--red-bg); border-color: var(--red); }
.pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.03em;
}
.pill-green { background: var(--green-bg); color: #86efac; border: 1px solid var(--green); }
.pill-yellow { background: var(--yellow-bg); color: #fcd34d; border: 1px solid var(--yellow); }
.pill-red { background: var(--red-bg); color: #fca5a5; border: 1px solid var(--red); }
.pill-blue { background: rgba(56, 189, 248, 0.16); color: #7dd3fc; border: 1px solid #0284c7; }
.pill-ghost { background: rgba(168, 85, 247, 0.2); color: #e9d5ff; border: 1px solid #a855f7; }
.pill-muted { background: rgba(148, 163, 184, 0.15); color: #cbd5e1; border: 1px solid #475569; }
.kv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}
.kv-box {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 8px 10px;
}
.kv-box .k { font-size: 10px; text-transform: uppercase; color: var(--muted); }
.kv-box .v { font-size: 13px; font-weight: 600; margin-top: 2px; word-break: break-word; }
.table-wrap { overflow-x: auto; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
th, td {
  text-align: left;
  padding: 7px 8px;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}
th {
  color: var(--muted);
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  background: var(--card);
}
tr.selectable-row { cursor: pointer; }
tr.selectable-row:hover { background: rgba(56, 189, 248, 0.1); }
tr.selectable-row.is-selected,
.clickable-item.is-selected {
  background: rgba(56, 189, 248, 0.22) !important;
  outline: 1px solid #38bdf8;
}
.dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
}
.dot-green { background: var(--green); }
.dot-yellow { background: var(--yellow); }
.dot-red { background: var(--red); }
.alert-item, .judgment-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 11px;
  margin-bottom: 8px;
}
.alert-item:last-child, .judgment-card:last-child { margin-bottom: 0; }
.clickable-item { cursor: pointer; }
.clickable-item:hover { border-color: var(--accent); }
.judgment-card.disp-reject { opacity: 0.72; border-style: dashed; }
.meta-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 5px;
}
.rationale {
  margin-top: 6px;
  padding: 5px 8px;
  background: rgba(15, 23, 42, 0.7);
  border-left: 3px solid var(--accent);
  border-radius: 3px;
  font-size: 12px;
}
.fix-line { color: #93c5fd; font-size: 11px; margin-top: 4px; }
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.kpi-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px 12px;
}
.kpi-card .label { font-size: 11px; color: var(--muted); text-transform: uppercase; }
.kpi-card .val { font-size: 18px; font-weight: 700; margin-top: 4px; }
.path-chip {
  display: inline-block;
  font-family: var(--mono);
  font-size: 11px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 3px 7px;
  margin: 2px 4px 2px 0;
}
.acl-banner {
  background: rgba(168, 85, 247, 0.16);
  border: 1px solid #a855f7;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
  color: #f3e8ff;
}
.empty-note { color: var(--muted); font-style: italic; padding: 6px 0; }
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 8px 14px;
  background: var(--card);
  border-top: 1px solid var(--border);
  font-size: 11px;
  color: var(--muted);
}
"""

_INLINE_JS = """
(function() {
  var tabs = document.querySelectorAll('[data-tab-target]');
  var panes = document.querySelectorAll('[data-tab-pane]');
  tabs.forEach(function(btn) {
    btn.addEventListener('click', function() {
      var target = btn.getAttribute('data-tab-target');
      tabs.forEach(function(b) {
        b.classList.toggle('active', b.getAttribute('data-tab-target') === target);
      });
      panes.forEach(function(p) {
        p.classList.toggle('active', p.getAttribute('data-tab-pane') === target);
      });
    });
  });

  function clearSelection() {
    document.querySelectorAll('.is-selected').forEach(function(el) {
      el.classList.remove('is-selected');
    });
  }

  function selectKey(key, scrollTable) {
    if (!key) { return; }
    clearSelection();
    var matchedBoxes = document.querySelectorAll('[data-bbox-key="' + key + '"]');
    var matchedRows = document.querySelectorAll('[data-row-key="' + key + '"]');
    matchedBoxes.forEach(function(el) { el.classList.add('is-selected'); });
    matchedRows.forEach(function(el) {
      el.classList.add('is-selected');
      if (scrollTable) {
        el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    });
  }

  document.querySelectorAll('[data-row-key]').forEach(function(row) {
    row.addEventListener('click', function() {
      selectKey(row.getAttribute('data-row-key'), false);
    });
  });

  document.querySelectorAll('[data-bbox-key]').forEach(function(box) {
    box.addEventListener('click', function() {
      selectKey(box.getAttribute('data-bbox-key'), true);
    });
  });

  document.querySelectorAll('[data-layer-toggle]').forEach(function(cb) {
    cb.addEventListener('change', function() {
      var layer = cb.getAttribute('data-layer-toggle');
      document.querySelectorAll('[data-layer="' + layer + '"]').forEach(function(g) {
        g.classList.toggle('layer-hidden', !cb.checked);
      });
    });
  });

  var stage = document.getElementById('bp-stage');
  var zoomVal = document.getElementById('zoom-val');
  var scale = 1.0;
  function applyZoom(nextScale) {
    if (!stage) { return; }
    scale = Math.max(0.5, Math.min(2.5, Math.round(nextScale * 100) / 100));
    stage.style.width = (scale * 100) + '%';
    if (zoomVal) { zoomVal.textContent = Math.round(scale * 100) + '%'; }
  }
  var btnIn = document.getElementById('zoom-in');
  var btnOut = document.getElementById('zoom-out');
  var btnReset = document.getElementById('zoom-reset');
  if (btnIn) { btnIn.addEventListener('click', function() { applyZoom(scale + 0.25); }); }
  if (btnOut) { btnOut.addEventListener('click', function() { applyZoom(scale - 0.25); }); }
  if (btnReset) { btnReset.addEventListener('click', function() { applyZoom(1.0); }); }
})();
"""


def _esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _fmt_usd(value: float | None, *, complete: bool = True) -> str:
    if not complete or value is None:
        return "N/A (Locked)"
    return f"${value:,.2f}"


def _fmt_qty(value: float | None) -> str:
    if value is None:
        return "-"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


def render_pdf_page_png(
    source: Path | bytes,
    *,
    page_index: int = 0,
    dpi: int = 150,
) -> bytes:
    """Render a flattened PDF page (with annotations) to PNG bytes via PyMuPDF."""
    pdf_bytes = source.read_bytes() if isinstance(source, Path) else source
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        if page_index < 0 or page_index >= len(doc):
            raise IndexError(f"page_index {page_index} out of range for {len(doc)}-page PDF.")
        pix = doc[page_index].get_pixmap(dpi=dpi, annots=True, colorspace=pymupdf.csRGB)
        png_bytes: bytes = pix.tobytes("png")
        return png_bytes
    finally:
        doc.close()


def _row_key(row: BomRowDraft, idx: int) -> str:
    if row.child_item_id:
        return f"item:{row.child_item_id}"
    if row.find_no is not None:
        return f"find:{row.find_no}"
    return f"row:{idx}"


def _row_light(
    row: BomRowDraft,
    issues: list[DeterministicIssue],
    restricted_ids: set[str],
    accepted_severities_by_ref: dict[str, set[ReviewSeverity]],
) -> LightColor:
    refs: set[str] = set()
    if row.child_item_id:
        refs.add(row.child_item_id)
    if row.find_no is not None:
        refs.add(f"find_no:{row.find_no}")

    severities: set[ReviewSeverity] = set()
    for issue in issues:
        if issue.node_ref in refs:
            severities.add(issue.severity)
    for ref in refs:
        severities.update(accepted_severities_by_ref.get(ref, set()))

    if ReviewSeverity.BLOCKER in severities:
        return "red"
    if ReviewSeverity.WARNING in severities or (
        row.child_item_id is not None and row.child_item_id in restricted_ids
    ):
        return "yellow"
    return "green"


def _svg_rect(bbox: BBox, *, css_class: str, data_key: str, label: str) -> str:
    x = bbox.x0 * 1000.0
    y = bbox.y0 * 1000.0
    w = max(4.0, bbox.width * 1000.0)
    h = max(4.0, bbox.height * 1000.0)
    key_attr = f' data-bbox-key="{_esc(data_key)}"' if data_key else ""
    return (
        f'<g{key_attr}>'
        f'<rect class="bbox-rect {css_class}" x="{x:.1f}" y="{y:.1f}" '
        f'width="{w:.1f}" height="{h:.1f}" rx="2"{key_attr}>'
        f"<title>{_esc(label)}</title>"
        f"</rect>"
        f"</g>"
    )


def _node_ref_to_key(
    node_ref: str,
    rows: list[BomRowDraft],
    tb_item_id: str | None,
) -> str:
    if node_ref == "title_block" or (tb_item_id and node_ref == tb_item_id):
        return "title_block"
    for idx, row in enumerate(rows):
        if row.child_item_id == node_ref or (
            row.find_no is not None and f"find_no:{row.find_no}" == node_ref
        ):
            return _row_key(row, idx)
    return ""


def _render_blueprint_pane(
    bundle: BlueprintVerificationBundle,
    page_png_bytes: bytes,
) -> str:
    packet = bundle.packet
    report = bundle.final_report
    verdict = bundle.final_verdict
    masked_tb = report.masked_title_block
    masked_rows = report.masked_rows
    restricted_ids = set(report.restricted_item_ids)
    last_attempt = bundle.attempts[-1] if bundle.attempts else None

    decisions_by_id: dict[str, LeadDecision] = {
        d.finding_id: d for d in verdict.lead_judgment
    }
    accepted_severities_by_ref: dict[str, set[ReviewSeverity]] = {}
    for finding in verdict.accepted_findings:
        accepted_severities_by_ref.setdefault(finding.node_ref, set()).add(finding.severity)

    # Build SVG overlay layers (viewBox 0..1000 x 0..1000 mapped to normalized 0..1 coordinates).
    bom_svg_parts: list[str] = []
    row_lights: list[LightColor] = []
    for idx, row in enumerate(masked_rows):
        light = _row_light(row, report.issues, restricted_ids, accepted_severities_by_ref)
        row_lights.append(light)
        if row.bbox is not None:
            key = _row_key(row, idx)
            label = (
                f"Find {row.find_no} | {row.child_item_id or '-'} | "
                f"Qty {_fmt_qty(row.qty)} {row.unit or ''} | {light.upper()}"
            )
            bom_svg_parts.append(
                _svg_rect(row.bbox, css_class=f"bbox-{light}", data_key=key, label=label)
            )

    tb_svg = ""
    if masked_tb.bbox is not None:
        tb_label = (
            f"Title Block: {masked_tb.item_id or '-'} "
            f"{masked_tb.major_rev or ''}.{masked_tb.minor_seq or ''}"
        )
        tb_svg = _svg_rect(
            masked_tb.bbox,
            css_class="bbox-title",
            data_key="title_block",
            label=tb_label,
        )

    diff_svg_parts: list[str] = []
    for i, region in enumerate(packet.diff_regions, start=1):
        kinds = ", ".join(region.annotation_kinds) or "pixel_diff"
        label = (
            f"AnnotationDiffRegion #{i} ({kinds}) | "
            f"{region.changed_pixels} changed px | mean delta {region.mean_delta:.1f}"
        )
        diff_svg_parts.append(
            _svg_rect(region.bbox, css_class="bbox-diff", data_key=f"diff:{i}", label=label)
        )

    roi_svg_parts: list[str] = []
    for roi in packet.rois:
        label = f"ROI {roi.name.value} ({roi.strategy}, {roi.width_px}x{roi.height_px}px)"
        roi_svg_parts.append(
            _svg_rect(roi.bbox, css_class="bbox-roi", data_key="", label=label)
        )

    b64_img = base64.b64encode(page_png_bytes).decode("ascii")

    # Right pane: status banner
    light_label = {
        "green": "GREEN / PASS",
        "yellow": "YELLOW / CONTESTED",
        "red": "RED / REJECT",
    }[bundle.light]
    breaker_pill = (
        '<span class="pill pill-red">CIRCUIT BREAKER TRIPPED</span>'
        if bundle.circuit_breaker_tripped
        else '<span class="pill pill-green">CIRCUIT BREAKER CLEAR</span>'
    )
    escalate_pill = (
        '<span class="pill pill-yellow">ESCALATE TO HUMAN REVIEW</span>'
        if bundle.escalate_to_human
        else '<span class="pill pill-green">AUTO-CLEAR ELIGIBLE</span>'
    )
    consec = last_attempt.breaker.consecutive_rejects if last_attempt else 0

    # Title block card
    rev_str = (
        f"{masked_tb.major_rev}.{masked_tb.minor_seq}"
        if masked_tb.major_rev and masked_tb.minor_seq is not None
        else "-"
    )

    # BOM Draft rows
    bom_rows_html: list[str] = []
    for idx, (row, light) in enumerate(zip(masked_rows, row_lights, strict=True)):
        key = _row_key(row, idx)
        badges: list[str] = []
        if row.child_item_id and row.child_item_id in restricted_ids:
            badges.append('<span class="pill pill-ghost">ACL GHOST</span>')
        if row.stitched_from_overflow:
            badges.append('<span class="pill pill-blue">STITCHED</span>')
        badge_html = " ".join(badges)
        bom_rows_html.append(
            f'<tr class="selectable-row" data-row-key="{_esc(key)}">'
            f'<td class="mono">{_esc(row.find_no if row.find_no is not None else "-")}</td>'
            f'<td class="mono">{_esc(row.child_item_id or "-")}</td>'
            f"<td>{_esc(row.name or '-')} {badge_html}</td>"
            f'<td class="mono">{_esc(_fmt_qty(row.qty))}</td>'
            f'<td class="mono">{_esc(row.unit or "-")}</td>'
            f'<td><span class="dot dot-{light}" title="{light.upper()}"></span></td>'
            f"</tr>"
        )

    # Deterministic Guard Alerts
    alerts_html: list[str] = []
    for issue in report.issues:
        sev_pill = {
            ReviewSeverity.BLOCKER: "pill-red",
            ReviewSeverity.WARNING: "pill-yellow",
            ReviewSeverity.INFO: "pill-blue",
        }[issue.severity]
        key = _node_ref_to_key(issue.node_ref, masked_rows, masked_tb.item_id)
        key_attr = f' data-row-key="{_esc(key)}"' if key else ""
        click_cls = " clickable-item" if key else ""
        fix_html = f'<div class="fix-line">Fix: {_esc(issue.fix)}</div>' if issue.fix else ""
        alerts_html.append(
            f'<div class="alert-item{click_cls}"{key_attr}>'
            f'<div class="meta-row">'
            f'<span class="pill {sev_pill}">{_esc(issue.severity.value.upper())}</span>'
            f'<span class="pill pill-muted mono">{_esc(issue.issue_id)}</span>'
            f'<span class="pill pill-muted mono">{_esc(issue.rule_id)}</span>'
            f'<span class="mono">{_esc(issue.node_ref)}</span>'
            f"</div>"
            f"<div>{_esc(issue.message)}</div>"
            f"{fix_html}"
            f"</div>"
        )
    if not alerts_html:
        alerts_html.append('<div class="empty-note">No deterministic guard alerts raised.</div>')

    # Lead Judgment cards
    judgment_html: list[str] = []
    for finding in verdict.findings:
        dec = decisions_by_id.get(finding.finding_id)
        disp = dec.disposition if dec else FindingDisposition.ACCEPT
        disp_pill = "pill-green" if disp == FindingDisposition.ACCEPT else "pill-muted"
        disp_label = "LEAD: ACCEPT" if disp == FindingDisposition.ACCEPT else "LEAD: REJECT"
        sev_pill = {
            ReviewSeverity.BLOCKER: "pill-red",
            ReviewSeverity.WARNING: "pill-yellow",
            ReviewSeverity.INFO: "pill-blue",
        }[finding.severity]
        card_cls = "disp-reject" if disp == FindingDisposition.REJECT else "disp-accept"
        key = _node_ref_to_key(finding.node_ref, masked_rows, masked_tb.item_id)
        key_attr = f' data-row-key="{_esc(key)}"' if key else ""
        click_cls = " clickable-item" if key else ""
        rationale_txt = dec.rationale if dec else "No rationale recorded."
        judgment_html.append(
            f'<div class="judgment-card {card_cls}{click_cls}"{key_attr}>'
            f'<div class="meta-row">'
            f'<span class="pill {disp_pill}">{disp_label}</span>'
            f'<span class="pill {sev_pill}">{_esc(finding.severity.value.upper())}</span>'
            f'<span class="pill pill-blue">{_esc(finding.lens or finding.perspective)}</span>'
            f'<span class="mono">{_esc(finding.node_ref)}</span>'
            f'<span class="mono" style="color:var(--muted)">{_esc(finding.finding_id)}</span>'
            f"</div>"
            f"<div><strong>{_esc(finding.violated_rule)}</strong>: {_esc(finding.message)}</div>"
            f'<div class="fix-line">Actionable Fix: {_esc(finding.fix)}</div>'
            f'<div class="rationale">Lead Rationale: {_esc(rationale_txt)}</div>'
            f"</div>"
        )
    if not judgment_html:
        judgment_html.append('<div class="empty-note">No review findings raised.</div>')

    # Perspective health pills
    persp_pills: list[str] = []
    for pr in verdict.perspective_results:
        ok = pr.status.value == "ok"
        p_cls = "pill-green" if ok else "pill-red"
        detail = f"{pr.perspective}: {pr.status.value.upper()}"
        if pr.model_id:
            detail += f" ({pr.model_id})"
        persp_pills.append(f'<span class="pill {p_cls}">{_esc(detail)}</span>')
    if verdict.degraded_isolation:
        persp_pills.append('<span class="pill pill-yellow">DEGRADED ISOLATION</span>')

    # Circuit breaker / attempts timeline
    attempt_rows: list[str] = []
    for att in bundle.attempts:
        v_cls = {
            "PASS": "pill-green",
            "CONTESTED": "pill-yellow",
            "REJECT": "pill-red",
        }[att.verdict.verdict.value]
        extra = att.extra_prompt or "(initial attempt)"
        breaker_state = (
            "TRIPPED"
            if att.breaker.tripped
            else ("RETRY" if att.breaker.retry_allowed else "STOP")
        )
        attempt_rows.append(
            "<tr>"
            f'<td class="mono">#{att.attempt}</td>'
            f'<td><span class="pill {v_cls}">{_esc(att.verdict.verdict.value)}</span></td>'
            f'<td class="mono">{att.breaker.consecutive_rejects}</td>'
            f"<td>{breaker_state}</td>"
            f'<td class="mono" style="font-size:11px">{_esc(extra[:140])}</td>'
            "</tr>"
        )

    bom_tbody = (
        "".join(bom_rows_html)
        if bom_rows_html
        else '<tr><td colspan="6" class="empty-note">No BOM rows extracted.</td></tr>'
    )
    accepted_count = len(verdict.accepted_findings)
    rejected_count = len(verdict.findings) - accepted_count

    return f"""
<div class="split-grid">
  <div class="panel">
    <div class="panel-head">
      <h2>Blueprint Canvas &amp; BBox Overlay</h2>
      <div class="toolbar">
        <label class="toggle-label">
          <input type="checkbox" checked data-layer-toggle="bom"> BOM BBoxes
        </label>
        <label class="toggle-label">
          <input type="checkbox" checked data-layer-toggle="title"> Title Block
        </label>
        <label class="toggle-label">
          <input type="checkbox" checked data-layer-toggle="diff">
          Annotation Diff ({len(packet.diff_regions)})
        </label>
        <label class="toggle-label">
          <input type="checkbox" data-layer-toggle="roi"> ROI Crops ({len(packet.rois)})
        </label>
        <div class="zoom-group">
          <button type="button" class="btn-sm" id="zoom-out">-</button>
          <span class="mono" id="zoom-val">100%</span>
          <button type="button" class="btn-sm" id="zoom-in">+</button>
          <button type="button" class="btn-sm" id="zoom-reset">Fit</button>
        </div>
      </div>
    </div>
    <div class="canvas-scroll">
      <div class="bp-stage" id="bp-stage">
        <img src="data:image/png;base64,{b64_img}" alt="Flattened Engineering Blueprint">
        <svg class="bp-overlay" viewBox="0 0 1000 1000" preserveAspectRatio="none">
          <g data-layer="roi" class="layer-hidden">{"".join(roi_svg_parts)}</g>
          <g data-layer="title">{tb_svg}</g>
          <g data-layer="bom">{"".join(bom_svg_parts)}</g>
          <g data-layer="diff">{"".join(diff_svg_parts)}</g>
        </svg>
      </div>
    </div>
    <div class="legend">
      <span><span class="dot dot-green"></span> Clean / Pass</span>
      <span><span class="dot dot-yellow"></span> Warning / Shared / ACL Ghost</span>
      <span><span class="dot dot-red"></span> Blocker / Conflict</span>
      <span>Dashed Pink = AnnotationDiffRegion</span>
      <span>Click any BOM row or BBox to cross-highlight</span>
    </div>
  </div>

  <div class="stack">
    <div class="status-banner banner-{bundle.light}">
      <div>
        <div class="meta-row">
          <span class="pill pill-{bundle.light}">{light_label}</span>
          {breaker_pill}
          {escalate_pill}
        </div>
        <div class="mono" style="font-size:11px; color:var(--muted)">
          Source: {_esc(bundle.source_name)} &middot; SHA-256: {_esc(bundle.source_sha256[:16])}...
          &middot; Attempts: {len(bundle.attempts)} &middot; Consecutive Rejects: {consec}
        </div>
      </div>
    </div>

    <div class="card clickable-item" data-row-key="title_block">
      <h3>
        <span>Title Block Draft (ACL-Sanitized)</span>
        <span class="mono" style="font-size:11px; color:var(--muted)">Click to highlight</span>
      </h3>
      <div class="kv-grid">
        <div class="kv-box">
          <div class="k">Item ID</div>
          <div class="v mono">{_esc(masked_tb.item_id or "-")}</div>
        </div>
        <div class="kv-box">
          <div class="k">Revision</div>
          <div class="v mono">{_esc(rev_str)}</div>
        </div>
        <div class="kv-box">
          <div class="k">Name</div>
          <div class="v">{_esc(masked_tb.name or "-")}</div>
        </div>
        <div class="kv-box">
          <div class="k">Material</div>
          <div class="v">{_esc(masked_tb.material or "-")}</div>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>
        <span>BOM Draft Table ({len(masked_rows)} rows)</span>
        <span class="mono" style="font-size:11px; color:var(--muted)">
          Click row &rarr; highlight BBox
        </span>
      </h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Find No</th>
              <th>Item ID</th>
              <th>Description</th>
              <th>Qty</th>
              <th>Unit</th>
              <th>Light</th>
            </tr>
          </thead>
          <tbody>
            {bom_tbody}
          </tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <h3>
        <span>Deterministic Guard Alerts ({len(report.issues)})</span>
        <span class="mono" style="font-size:11px; color:var(--muted)">Zero-LLM Hard Rules</span>
      </h3>
      {"".join(alerts_html)}
    </div>

    <div class="card">
      <h3>
        <span>Lead Judgment ({len(verdict.findings)} findings)</span>
        <span class="mono" style="font-size:11px; color:var(--muted)">
          Accepted: {accepted_count} / Rejected: {rejected_count}
        </span>
      </h3>
      <div class="meta-row" style="margin-bottom:10px">{"".join(persp_pills)}</div>
      {"".join(judgment_html)}
    </div>

    <div class="card">
      <h3><span>Circuit Breaker &amp; Retry Timeline</span></h3>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Attempt</th>
              <th>Verdict</th>
              <th>Consec. Rejects</th>
              <th>Breaker State</th>
              <th>Extra Prompt</th>
            </tr>
          </thead>
          <tbody>{"".join(attempt_rows)}</tbody>
        </table>
      </div>
    </div>
  </div>
</div>
"""


def _render_pin_diff_section(pin_diff: PinDiffReport) -> str:
    status_pill = (
        '<span class="pill pill-green">IDENTICAL SNAPSHOTS</span>'
        if pin_diff.identical
        else f'<span class="pill pill-yellow">{len(pin_diff.items)} DIFFERENCES</span>'
    )
    kind_styles = {
        "added": "pill-green",
        "removed": "pill-red",
        "revision_changed": "pill-blue",
        "qty_changed": "pill-yellow",
        "blueprint_changed": "pill-ghost",
    }
    rows: list[str] = []
    for item in pin_diff.items:
        k_cls = kind_styles.get(item.kind, "pill-muted")
        if item.kind == "qty_changed":
            before_txt = _fmt_qty(item.before_qty)
            after_txt = _fmt_qty(item.after_qty)
        elif item.kind == "blueprint_changed":
            before_txt = (item.before_blueprint_sha256 or "-")[:16]
            after_txt = (item.after_blueprint_sha256 or "-")[:16]
        else:
            before_txt = item.before_rev or "-"
            after_txt = item.after_rev or "-"
        rows.append(
            "<tr>"
            f'<td><span class="pill {k_cls}">{_esc(item.kind.upper())}</span></td>'
            f'<td class="mono">{_esc(item.item_id)}</td>'
            f'<td class="mono">{_esc(item.parent_item_id or "-")}</td>'
            f'<td class="mono">{_esc(before_txt)}</td>'
            f'<td class="mono">{_esc(after_txt)}</td>'
            "</tr>"
        )
    pin_tbody = (
        "".join(rows)
        if rows
        else '<tr><td colspan="5" class="empty-note">'
        "Snapshots are structurally identical.</td></tr>"
    )
    root_a_meta = (
        f"Root: {_esc(pin_diff.root_item_a)} &middot; "
        f"{_esc(pin_diff.snapshot_hash_a[:12])}"
    )
    root_b_meta = (
        f"Root: {_esc(pin_diff.root_item_b)} &middot; "
        f"{_esc(pin_diff.snapshot_hash_b[:12])}"
    )
    return f"""
<div class="card" style="margin-bottom:14px">
  <h3>
    <span>PIN 1:1 Structural Diff</span>
    {status_pill}
  </h3>
  <div class="kv-grid" style="margin-bottom:10px">
    <div class="kv-box">
      <div class="k">Baseline PIN (A)</div>
      <div class="v mono">{_esc(pin_diff.pin_a)}</div>
      <div class="mono" style="font-size:11px; color:var(--muted)">{root_a_meta}</div>
    </div>
    <div class="kv-box">
      <div class="k">Candidate PIN (B)</div>
      <div class="v mono">{_esc(pin_diff.pin_b)}</div>
      <div class="mono" style="font-size:11px; color:var(--muted)">{root_b_meta}</div>
    </div>
  </div>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>Change Kind</th>
          <th>Item ID</th>
          <th>Parent Item</th>
          <th>Before</th>
          <th>After</th>
        </tr>
      </thead>
      <tbody>
        {pin_tbody}
      </tbody>
    </table>
  </div>
</div>
"""


def _render_ecn_impact_section(impact: EcnImpactReport) -> str:
    cost_pill = (
        '<span class="pill pill-green">COST COMPLETE = TRUE</span>'
        if impact.cost_complete
        else '<span class="pill pill-red">COST COMPLETE = FALSE (LOCKED)</span>'
    )
    acl_banner = ""
    if impact.restricted_nodes_masked or not impact.cost_complete:
        masked_list = ", ".join(impact.restricted_nodes_masked) or "None"
        reasons_li = "".join(
            f"<li>{_esc(reason)}</li>" for reason in impact.cost_incomplete_reasons
        )
        reasons_ul = f'<ul style="margin:6px 0 0 18px">{reasons_li}</ul>' if reasons_li else ""
        placeholder = _esc(RESTRICTED_PLACEHOLDER_NAME)
        acl_banner = (
            '<div class="acl-banner">'
            "<strong>ACL Ghost Masking / Incomplete Cost Lock Active</strong> "
            f'(Masked nodes: <span class="mono">{_esc(masked_list)}</span>). '
            "Restricted sub-assemblies are rendered as "
            f'<span class="mono">{placeholder}</span> '
            "and missing cost totals are strictly locked to <strong>N/A</strong> "
            "(never estimated)."
            f"{reasons_ul}"
            "</div>"
        )

    # Impacted parents / multi-level tree table
    parent_rows: list[str] = []
    for node in impact.impacted_parents:
        badges: list[str] = []
        if node.is_top_level:
            badges.append('<span class="pill pill-blue">TOP PRODUCT</span>')
        if node.is_ghost:
            badges.append('<span class="pill pill-ghost">ACL GHOST</span>')
        if not node.cost_complete:
            badges.append('<span class="pill pill-red">COST LOCKED</span>')
        paths_html = "".join(
            f'<div class="path-chip">{" &rarr; ".join(_esc(n) for n in p.node_ids)} '
            f"(x{_esc(_fmt_qty(p.cumulative_qty))})</div>"
            for p in node.paths
        )
        ext_txt = _fmt_usd(
            node.target_extended_cost_usd,
            complete=node.target_extended_cost_usd is not None,
        )
        bom_txt = _fmt_usd(node.total_bom_cost_usd, complete=node.cost_complete)
        parent_rows.append(
            "<tr>"
            f'<td class="mono">L{node.depth}</td>'
            f'<td class="mono">{_esc(node.item_id)}</td>'
            f"<td>{_esc(node.name)} {' '.join(badges)}</td>"
            f'<td class="mono">{_esc(node.revision_label or "-")}</td>'
            f'<td class="mono">{_esc(_fmt_qty(node.cumulative_qty))}</td>'
            f'<td class="mono">{_esc(ext_txt)}</td>'
            f'<td class="mono">{_esc(bom_txt)}</td>'
            f"<td>{paths_html}</td>"
            "</tr>"
        )

    # Supplier risks table
    risk_rows: list[str] = []
    for risk in impact.supplier_risks:
        s_cls = (
            "pill-red"
            if risk.severity == "high"
            else ("pill-yellow" if risk.severity == "medium" else "pill-blue")
        )
        tag_pills = " ".join(
            f'<span class="pill {"pill-red" if t == "SINGLE_SOURCE" else "pill-yellow"}">'
            f"{_esc(t)}</span>"
            for t in risk.risk_tags
        )
        lead_txt = f"{risk.lead_time_days}d" if risk.lead_time_days is not None else "-"
        sup_cell = (
            f"{_esc(risk.supplier_name)} "
            f'<span class="mono" style="color:var(--muted)">({_esc(risk.supplier_id)})</span>'
        )
        risk_rows.append(
            "<tr>"
            f'<td><span class="pill {s_cls}">{_esc(risk.severity.upper())}</span></td>'
            f'<td class="mono">{_esc(risk.item_id)}</td>'
            f"<td>{sup_cell}</td>"
            f'<td class="mono">{_esc(risk.region or "-")}</td>'
            f'<td class="mono">{_esc(lead_txt)}</td>'
            f"<td>{tag_pills}</td>"
            "</tr>"
        )

    # Related ECNs table
    ecn_rows: list[str] = []
    for ecn in impact.related_ecns:
        delta_txt = (
            f"${ecn.unit_cost_delta_usd:+.2f}"
            if ecn.unit_cost_delta_usd is not None
            else "-"
        )
        ecn_rows.append(
            "<tr>"
            f'<td class="mono">{_esc(ecn.ecn_id)}</td>'
            f'<td><span class="pill pill-muted">{_esc(ecn.status)}</span></td>'
            f'<td class="mono">{_esc(ecn.target_item_id)}</td>'
            f'<td class="mono">{_esc(ecn.from_rev or "-")} &rarr; {_esc(ecn.to_rev or "-")}</td>'
            f"<td>{_esc(ecn.title)}</td>"
            f'<td class="mono">{_esc(delta_txt)}</td>'
            "</tr>"
        )

    target_sub = f"{_esc(impact.target_name)} ({_esc(impact.target_revision or '-')})"
    role_sub = (
        f"ACL: {_esc(impact.viewer_clearance.value)} &middot; "
        f"Rule: {_esc(impact.revision_rule.value)}"
    )
    blast_val = f"{impact.where_used_count} direct / {len(impact.top_level_products)} top"
    blast_sub = (
        "Total multiplied qty in top products: "
        f"{_esc(_fmt_qty(impact.total_target_qty_across_top_products))}"
    )
    bom_cost_val = _esc(
        _fmt_usd(impact.total_impacted_bom_cost_usd, complete=impact.cost_complete)
    )
    ext_cost_sub = _esc(
        _fmt_usd(
            impact.total_target_extended_cost_usd,
            complete=impact.total_target_extended_cost_usd is not None,
        )
    )
    parent_tbody = (
        "".join(parent_rows)
        if parent_rows
        else '<tr><td colspan="8" class="empty-note">'
        "Target item has no parent assemblies (top-level item).</td></tr>"
    )
    risk_tbody = (
        "".join(risk_rows)
        if risk_rows
        else '<tr><td colspan="6" class="empty-note">'
        "No single-source or long-lead-time risks flagged.</td></tr>"
    )
    ecn_tbody = (
        "".join(ecn_rows)
        if ecn_rows
        else '<tr><td colspan="6" class="empty-note">No related ECN records found.</td></tr>'
    )

    return f"""
<div class="card">
  <h3>
    <span>ECN Multi-Level Where-Used Impact &amp; Cost Risk Radar</span>
    {cost_pill}
  </h3>
  {acl_banner}
  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="label">Target Item</div>
      <div class="val mono">{_esc(impact.target_item_id)}</div>
      <div style="font-size:11px; color:var(--muted)">{target_sub}</div>
    </div>
    <div class="kpi-card">
      <div class="label">Viewer Role / Clearance</div>
      <div class="val mono">{_esc(impact.viewer_role)}</div>
      <div style="font-size:11px; color:var(--muted)">{role_sub}</div>
    </div>
    <div class="kpi-card">
      <div class="label">Blast Radius</div>
      <div class="val mono">{blast_val}</div>
      <div style="font-size:11px; color:var(--muted)">{blast_sub}</div>
    </div>
    <div class="kpi-card">
      <div class="label">Impacted BOM Cost</div>
      <div class="val mono">{bom_cost_val}</div>
      <div style="font-size:11px; color:var(--muted)">Target extended cost: {ext_cost_sub}</div>
    </div>
  </div>

  <h3 style="margin-top:8px">
    <span>Multi-Level Where-Used Impact Tree ({len(impact.impacted_parents)} ancestors)</span>
  </h3>
  <div class="table-wrap" style="margin-bottom:14px">
    <table>
      <thead>
        <tr>
          <th>Depth</th>
          <th>Parent Item</th>
          <th>Name / Flags</th>
          <th>Rev</th>
          <th>Cum. Qty</th>
          <th>Target Ext. Cost</th>
          <th>Full BOM Cost</th>
          <th>Propagation Paths</th>
        </tr>
      </thead>
      <tbody>
        {parent_tbody}
      </tbody>
    </table>
  </div>

  <h3><span>Supplier Risk Flags ({len(impact.supplier_risks)})</span></h3>
  <div class="table-wrap" style="margin-bottom:14px">
    <table>
      <thead>
        <tr>
          <th>Severity</th>
          <th>Item ID</th>
          <th>Supplier</th>
          <th>Region</th>
          <th>Lead Time</th>
          <th>Risk Tags</th>
        </tr>
      </thead>
      <tbody>
        {risk_tbody}
      </tbody>
    </table>
  </div>

  <h3><span>Related ECN History ({len(impact.related_ecns)})</span></h3>
  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>ECN ID</th>
          <th>Status</th>
          <th>Target Item</th>
          <th>Revision</th>
          <th>Title</th>
          <th>Unit Cost Delta</th>
        </tr>
      </thead>
      <tbody>
        {ecn_tbody}
      </tbody>
    </table>
  </div>
</div>
"""


def _wrap_html_document(
    *,
    title: str,
    subtitle: str,
    blueprint_pane_html: str | None,
    diff_pane_html: str | None,
    default_tab: Literal["blueprint", "diff"],
) -> str:
    tabs_html: list[str] = []
    panes_html: list[str] = []

    if blueprint_pane_html is not None:
        bp_active = " active" if default_tab == "blueprint" else ""
        tabs_html.append(
            f'<button type="button" class="tab-btn{bp_active}" data-tab-target="blueprint">'
            "Blueprint Proofreading Mode</button>"
        )
        panes_html.append(
            f'<section class="view-pane{bp_active}" data-tab-pane="blueprint">'
            f"{blueprint_pane_html}</section>"
        )

    if diff_pane_html is not None:
        df_active = " active" if default_tab == "diff" else ""
        tabs_html.append(
            f'<button type="button" class="tab-btn{df_active}" data-tab-target="diff">'
            "BOM / ECN Diff Mode</button>"
        )
        panes_html.append(
            f'<section class="view-pane{df_active}" data-tab-pane="diff">'
            f"{diff_pane_html}</section>"
        )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(title)}</title>\n"
        f"<style>{_INLINE_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<header class="topbar">\n'
        '  <div class="brand">\n'
        '    <span class="brand-badge">OPENDATUM</span>\n'
        "    <div>\n"
        f"      <h1>{_esc(title)}</h1>\n"
        f'      <div class="sub">{_esc(subtitle)}</div>\n'
        "    </div>\n"
        "  </div>\n"
        f'  <div class="tab-bar">{"".join(tabs_html)}</div>\n'
        '  <span class="offline-pill">100% OFFLINE SINGLE-FILE REPORT</span>\n'
        "</header>\n"
        f'{"".join(panes_html)}\n'
        f"<script>{_INLINE_JS}</script>\n"
        "</body>\n"
        "</html>\n"
    )


def render_blueprint_html(
    bundle: BlueprintVerificationBundle,
    *,
    page_png_bytes: bytes | None = None,
    pdf_source: Path | bytes | None = None,
    pin_diff: PinDiffReport | None = None,
    ecn_impact: EcnImpactReport | None = None,
    title: str | None = None,
    dpi: int = 150,
) -> str:
    """Render a 100% offline single-file HTML report in Blueprint Proofreading Mode."""
    if page_png_bytes is None:
        if pdf_source is None:
            raise ValueError("Provide either page_png_bytes or pdf_source to render blueprint.")
        page_png_bytes = render_pdf_page_png(
            pdf_source, page_index=bundle.packet.page_index, dpi=dpi
        )

    blueprint_pane = _render_blueprint_pane(bundle, page_png_bytes)

    diff_sections: list[str] = []
    if pin_diff is not None:
        diff_sections.append(_render_pin_diff_section(pin_diff))
    if ecn_impact is not None:
        diff_sections.append(_render_ecn_impact_section(ecn_impact))
    diff_pane = "\n".join(diff_sections) if diff_sections else None

    resolved_title = title or f"Blueprint Verification Report - {bundle.source_name}"
    subtitle = (
        f"Verdict: {bundle.verdict.value} ({bundle.light.upper()}) | "
        f"SHA-256: {bundle.source_sha256[:16]}"
    )
    return _wrap_html_document(
        title=resolved_title,
        subtitle=subtitle,
        blueprint_pane_html=blueprint_pane,
        diff_pane_html=diff_pane,
        default_tab="blueprint",
    )


def render_bom_ecn_html(
    *,
    pin_diff: PinDiffReport | None = None,
    ecn_impact: EcnImpactReport | None = None,
    title: str | None = None,
) -> str:
    """Render a 100% offline single-file HTML report in BOM / ECN Diff Mode."""
    if pin_diff is None and ecn_impact is None:
        raise ValueError("Provide at least one of pin_diff or ecn_impact.")

    sections: list[str] = []
    if pin_diff is not None:
        sections.append(_render_pin_diff_section(pin_diff))
    if ecn_impact is not None:
        sections.append(_render_ecn_impact_section(ecn_impact))

    if title:
        resolved_title = title
    elif ecn_impact is not None and pin_diff is not None:
        resolved_title = f"BOM Diff & ECN Impact Report - {ecn_impact.target_item_id}"
    elif ecn_impact is not None:
        resolved_title = f"ECN Impact Report - {ecn_impact.target_item_id}"
    else:
        assert pin_diff is not None
        resolved_title = f"PIN Structural Diff - {pin_diff.pin_a} vs {pin_diff.pin_b}"

    subtitle_parts: list[str] = []
    if pin_diff is not None:
        subtitle_parts.append(f"PIN Diff: {pin_diff.pin_a} -> {pin_diff.pin_b}")
    if ecn_impact is not None:
        subtitle_parts.append(
            f"ECN Target: {ecn_impact.target_item_id} (role={ecn_impact.viewer_role}, "
            f"cost_complete={ecn_impact.cost_complete})"
        )

    return _wrap_html_document(
        title=resolved_title,
        subtitle=" | ".join(subtitle_parts),
        blueprint_pane_html=None,
        diff_pane_html="\n".join(sections),
        default_tab="diff",
    )


def write_html_report(html_content: str, output_path: Path) -> Path:
    """Write an HTML report as UTF-8 without BOM with LF line endings."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    normalized = html_content.replace("\r\n", "\n")
    output_path.write_bytes(normalized.encode("utf-8"))
    return output_path

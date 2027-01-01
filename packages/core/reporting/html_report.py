"""Pure-Python 100% offline single-file interactive HTML report generator.

Guarantees:
* Zero external network dependencies (no CDN links, no external fonts/scripts/stylesheets,
  zero ``http://`` or ``https://`` references).
* Strictly 100% English industrial engineering UI (zero CJK characters).
* All CSS and JavaScript are inlined; the flattened blueprint raster is embedded as Base64 PNG.
* Strictly renders ACL-masked blueprint fields (``final_report.masked_title_block`` and
  ``final_report.masked_rows``) and never leaks restricted names or guessed missing costs.
* Supports two interactive views (standalone or tabbed in a single file):
  1. Blueprint Proofreading Mode: desktop viewport-locked dual-column workbench with auto-Fit
     centered blueprint canvas + SVG BBox/AnnotationDiffRegion overlay + layer toggles on the left,
     and a compact 2-tier Sticky Summary + single-line ARIA 3-tab panel (BOM & Title, Guard Checks,
     AI Review) with independent scrolling on the right.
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
    ReviewFinding,
    ReviewSeverity,
)

LightColor = Literal["green", "yellow", "red"]
SubTabKey = Literal["bom", "guard", "review"]

_SEVERITY_ORDER: dict[ReviewSeverity, int] = {
    ReviewSeverity.BLOCKER: 0,
    ReviewSeverity.WARNING: 1,
    ReviewSeverity.INFO: 2,
}

_INLINE_CSS = """
:root {
  --bg: #0b1120;
  --surface-1: #101828;
  --surface-2: #152036;
  --surface-3: #1b2944;
  --border: #243450;
  --border-subtle: #1c2a42;
  --text: #e2e8f0;
  --text-strong: #f8fafc;
  --muted: #94a3b8;
  --accent: #38bdf8;
  --emerald: #10b981;
  --emerald-bg: rgba(16, 185, 129, 0.14);
  --amber: #f59e0b;
  --amber-bg: rgba(245, 158, 11, 0.15);
  --red: #ef4444;
  --red-bg: rgba(239, 68, 68, 0.15);
  --cyan: #06b6d4;
  --cyan-bg: rgba(6, 182, 212, 0.14);
  --violet: #a855f7;
  --violet-bg: rgba(168, 85, 247, 0.16);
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
  line-height: 1.42;
}
.mono {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
}
.topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 16px;
  background: #080d1a;
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 30;
  min-height: 50px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.brand-badge {
  background: #0369a1;
  color: #f0f9ff;
  font-family: var(--mono);
  font-weight: 700;
  font-size: 10px;
  letter-spacing: 0.1em;
  padding: 3px 7px;
  border-radius: 3px;
  border: 1px solid #0284c7;
}
.brand h1 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.brand .sub {
  font-size: 11px;
  color: var(--muted);
  font-family: var(--mono);
}
.tab-bar {
  display: flex;
  gap: 4px;
}
.tab-btn {
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--muted);
  padding: 5px 11px;
  border-radius: 4px;
  cursor: pointer;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.tab-btn:hover { color: var(--text); border-color: #36507a; }
.tab-btn.active {
  background: #0369a1;
  border-color: var(--accent);
  color: #fff;
}
.offline-tag {
  font-family: var(--mono);
  font-size: 10px;
  letter-spacing: 0.06em;
  color: #7dd3fc;
  border: 1px solid #1e3a5f;
  background: rgba(14, 116, 144, 0.14);
  padding: 3px 7px;
  border-radius: 3px;
  white-space: nowrap;
}
.view-pane { display: none; padding: 10px 14px 12px; }
.view-pane.active { display: block; }
.split-grid {
  display: grid;
  grid-template-columns: minmax(420px, 1.22fr) minmax(420px, 1fr);
  gap: 12px;
  height: calc(100vh - 74px);
  align-items: stretch;
}
.bp-left-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
}
.bp-right-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  gap: 8px;
  overflow: hidden;
}
.panel-head {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 12px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
}
.panel-head h2 {
  margin: 0;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #cbd5e1;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 11.5px;
}
.toggle-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  user-select: none;
  color: var(--text);
  white-space: nowrap;
}
.zoom-group {
  display: inline-flex;
  gap: 4px;
  align-items: center;
}
.btn-sm {
  border: 1px solid var(--border);
  background: var(--surface-3);
  color: var(--text);
  padding: 2px 7px;
  border-radius: 3px;
  cursor: pointer;
  font-size: 11px;
  font-weight: 600;
}
.btn-sm:hover { border-color: var(--accent); color: #fff; }
.canvas-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  background: #070b15;
  padding: 12px;
  display: flex;
}
.bp-stage {
  position: relative;
  margin: auto;
  flex: 0 0 auto;
  width: 100%;
  background: #fff;
  border-radius: 2px;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.55);
}
.bp-stage img {
  display: block;
  width: 100%;
  height: 100%;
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
  transition: fill-opacity 0.14s ease, stroke-width 0.14s ease;
}
.bbox-green { fill: rgba(16, 185, 129, 0.11); stroke: #16a34a; stroke-width: 2; }
.bbox-yellow { fill: rgba(245, 158, 11, 0.16); stroke: #d97706; stroke-width: 2.4; }
.bbox-red { fill: rgba(239, 68, 68, 0.18); stroke: #dc2626; stroke-width: 2.8; }
.bbox-title { fill: rgba(56, 189, 248, 0.11); stroke: #0284c7; stroke-width: 2.2; }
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
.legend {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 6px 12px;
  background: var(--surface-2);
  border-top: 1px solid var(--border);
  font-size: 11px;
  color: var(--muted);
}

/* Compact 2-tier high-density Sticky Summary */
.sticky-summary {
  flex: 0 0 auto;
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: 6px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sticky-summary.banner-green { border-left-color: var(--emerald); }
.sticky-summary.banner-yellow { border-left-color: var(--amber); }
.sticky-summary.banner-red { border-left-color: var(--red); }
.summary-tier-1 {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.summary-status-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}
.summary-meta {
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
}
.summary-tier-2 {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--border-subtle);
}
.tb-spec-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  border-radius: 4px;
  padding: 4px 9px;
  font-size: 11px;
  cursor: pointer;
}
.tb-spec-strip:hover { border-color: var(--accent); }
.tb-spec-item {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  min-width: 0;
}
.tb-spec-item .ck {
  color: var(--muted);
  text-transform: uppercase;
  font-size: 9.5px;
  font-weight: 700;
  letter-spacing: 0.06em;
}
.tb-spec-item .cv {
  color: var(--text-strong);
  font-weight: 600;
}
.summary-kpis {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}
.summary-kpi {
  appearance: none;
  text-align: left;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 5px 9px;
  color: var(--text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  transition: border-color 0.14s ease, background 0.14s ease;
}
.summary-kpi:hover,
.summary-kpi:focus-visible {
  border-color: var(--accent);
  background: var(--surface-3);
  outline: none;
}
.summary-kpi .sk-label {
  font-size: 10.5px;
  color: var(--muted);
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.summary-kpi .sk-val {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 14px;
  font-weight: 700;
}
.sk-red { color: #fca5a5; }
.sk-yellow { color: #fcd34d; }
.sk-green { color: #6ee7b7; }

/* Single-line Underline ARIA Tablist */
.right-tabs-shell {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
}
.subtab-bar {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: nowrap;
  overflow-x: auto;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border);
  padding: 0 6px;
  gap: 2px;
}
.subtab-btn {
  appearance: none;
  flex: 1 1 0;
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--muted);
  padding: 8px 10px 7px;
  cursor: pointer;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  transition: color 0.14s ease, border-color 0.14s ease, background 0.14s ease;
}
.subtab-btn:hover {
  color: var(--text-strong);
  background: rgba(56, 189, 248, 0.06);
}
.subtab-btn[aria-selected="true"] {
  color: var(--text-strong);
  border-bottom-color: var(--accent);
  background: rgba(56, 189, 248, 0.08);
}
.tab-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 16px;
  padding: 0 5px;
  border-radius: 3px;
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 10.5px;
  font-weight: 700;
  background: var(--surface-3);
  color: var(--muted);
  border: 1px solid var(--border);
}
.subtab-btn[aria-selected="true"] .tab-badge {
  background: rgba(56, 189, 248, 0.18);
  border-color: var(--accent);
  color: #e0f2fe;
}
.right-tab-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 10px 12px 14px;
}
.subtab-pane { display: flex; flex-direction: column; gap: 10px; }
.subtab-pane[hidden] { display: none !important; }

/* Elevated cards & industrial inline tags */
.card {
  background: var(--surface-1);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 12px 14px;
}
.sub-card {
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  border-radius: 5px;
  padding: 10px 12px;
}
.card h3, .sub-card h3 {
  margin: 0 0 9px;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.07em;
  color: #93c5fd;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border-radius: 3px;
  font-family: var(--mono);
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.tag-green {
  background: var(--emerald-bg);
  color: #6ee7b7;
  border: 1px solid rgba(16, 185, 129, 0.45);
}
.tag-yellow {
  background: var(--amber-bg);
  color: #fcd34d;
  border: 1px solid rgba(245, 158, 11, 0.45);
}
.tag-red { background: var(--red-bg); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.5); }
.tag-cyan { background: var(--cyan-bg); color: #67e8f9; border: 1px solid rgba(6, 182, 212, 0.45); }
.tag-ghost {
  background: var(--violet-bg);
  color: #e9d5ff;
  border: 1px solid rgba(168, 85, 247, 0.5);
}
.tag-muted { background: var(--surface-3); color: #cbd5e1; border: 1px solid var(--border); }

.kv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 8px;
}
.kv-box {
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  border-radius: 4px;
  padding: 7px 10px;
}
.kv-box .k {
  font-size: 9.5px;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
}
.kv-box .v {
  font-size: 12.5px;
  font-weight: 600;
  margin-top: 2px;
  color: var(--text-strong);
  word-break: break-word;
}
.table-wrap { overflow-x: auto; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
th, td {
  text-align: left;
  padding: 6px 8px;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: top;
}
th {
  color: var(--muted);
  font-size: 10px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  background: var(--surface-1);
}
tr.selectable-row { cursor: pointer; }
tr.selectable-row:hover { background: rgba(56, 189, 248, 0.09); }
tr.selectable-row.is-selected,
.clickable-item.is-selected {
  background: rgba(56, 189, 248, 0.18) !important;
  outline: 1px solid var(--accent);
}
.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
.dot-green { background: var(--emerald); }
.dot-yellow { background: var(--amber); }
.dot-red { background: var(--red); }

/* 3px left severity accent bars on Guard Alerts & Lead Judgment cards */
.alert-item, .judgment-card {
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--border);
  border-radius: 4px;
  padding: 9px 11px;
  margin-bottom: 8px;
}
.alert-item:last-child, .judgment-card:last-child { margin-bottom: 0; }
.sev-blocker { border-left-color: var(--red); }
.sev-warning { border-left-color: var(--amber); }
.sev-info { border-left-color: var(--cyan); }
.sev-pass { border-left-color: var(--emerald); }
.clickable-item { cursor: pointer; }
.clickable-item:hover {
  background: var(--surface-3);
  border-color: var(--border);
}
.judgment-card.disp-reject {
  opacity: 0.84;
  border-style: dashed;
  border-left-style: solid;
  border-left-color: #64748b;
  background: rgba(16, 24, 40, 0.72);
}
.meta-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  font-size: 11px;
}
.meta-sep { color: #475569; }
.meta-rule {
  font-family: var(--mono);
  font-size: 11px;
  color: #cbd5e1;
}
.meta-ref {
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 700;
  color: var(--text-strong);
}
.meta-dim {
  font-family: var(--mono);
  font-size: 10.5px;
  color: var(--muted);
}
.item-msg {
  font-size: 12.5px;
  color: var(--text);
}
.rationale {
  margin-top: 7px;
  padding: 5px 9px;
  background: rgba(11, 17, 32, 0.75);
  border-left: 2px solid var(--emerald);
  border-radius: 2px;
  font-size: 11.5px;
  color: #cbd5e1;
}
.disp-reject .rationale { border-left-color: #64748b; }
.fix-line {
  color: #7dd3fc;
  font-size: 11.5px;
  margin-top: 5px;
}

/* Native collapsible accordions with clear breathing room */
.collapse-box {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 5px;
  margin-top: 4px;
  overflow: hidden;
}
.collapse-box summary {
  padding: 9px 12px;
  cursor: pointer;
  font-size: 11.5px;
  font-weight: 700;
  color: #cbd5e1;
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  user-select: none;
}
.collapse-box summary::-webkit-details-marker { display: none; }
.collapse-box summary .sum-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
.collapse-box summary .sum-title::before {
  content: "+";
  font-family: var(--mono);
  color: var(--accent);
  font-weight: 700;
  width: 10px;
}
.collapse-box[open] summary .sum-title::before { content: "-"; }
.collapse-body {
  padding: 12px;
  border-top: 1px solid var(--border);
  background: var(--bg);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.section-subhead {
  font-size: 10.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
  margin: 0 0 6px;
}

/* BOM / ECN Diff Mode styling */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.kpi-card {
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 10px 12px;
}
.kpi-card .label {
  font-size: 10px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.kpi-card .val { font-size: 17px; font-weight: 700; margin-top: 4px; color: var(--text-strong); }
.path-chip {
  display: inline-block;
  font-family: var(--mono);
  font-size: 11px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 3px;
  padding: 2px 6px;
  margin: 2px 4px 2px 0;
}
.acl-banner {
  background: var(--violet-bg);
  border: 1px solid rgba(168, 85, 247, 0.55);
  border-left: 3px solid var(--violet);
  border-radius: 5px;
  padding: 10px 12px;
  margin-bottom: 12px;
  color: #f3e8ff;
}
.empty-note { color: var(--muted); font-style: italic; padding: 6px 2px; font-size: 12px; }

@media (max-width: 1100px) {
  .split-grid {
    grid-template-columns: 1fr;
    height: auto;
  }
  .bp-left-pane,
  .bp-right-pane,
  .right-tabs-shell,
  .right-tab-scroll {
    height: auto;
    overflow: visible;
  }
  .canvas-scroll {
    max-height: 68vh;
  }
  .sticky-summary {
    position: sticky;
    top: 50px;
    z-index: 15;
  }
}
"""

_INLINE_JS = """
(function() {
  var topTabs = document.querySelectorAll('[data-tab-target]');
  var topPanes = document.querySelectorAll('[data-tab-pane]');
  var stage = document.getElementById('bp-stage');
  var canvasScroll = document.getElementById('canvas-scroll');
  var bpImg = document.getElementById('bp-img');
  var zoomVal = document.getElementById('zoom-val');
  var zoomFactor = 1.0;
  var baseFitWidth = 0;
  var isAutoFit = true;

  function computeFitWidth() {
    if (!stage || !canvasScroll) { return 0; }
    var availW = Math.max(240, canvasScroll.clientWidth - 24);
    var availH = Math.max(200, canvasScroll.clientHeight - 24);
    var natW = (bpImg && bpImg.naturalWidth) ? bpImg.naturalWidth : 0;
    var natH = (bpImg && bpImg.naturalHeight) ? bpImg.naturalHeight : 0;
    var ratio = (natW > 0 && natH > 0)
      ? (natW / natH)
      : parseFloat(stage.getAttribute('data-aspect-ratio') || '1.414');
    if (!ratio || ratio <= 0) { ratio = 1.414; }
    var fitW = Math.min(availW, Math.floor(availH * ratio));
    return Math.max(220, Math.floor(fitW));
  }

  function renderStageWidth() {
    if (!stage) { return; }
    if (!baseFitWidth) { baseFitWidth = computeFitWidth(); }
    if (!baseFitWidth) { return; }
    stage.style.width = Math.round(baseFitWidth * zoomFactor) + 'px';
    if (zoomVal) {
      zoomVal.textContent = isAutoFit && zoomFactor === 1.0
        ? 'Fit'
        : Math.round(zoomFactor * 100) + '%';
    }
  }

  function fitBlueprintToViewport() {
    baseFitWidth = computeFitWidth();
    zoomFactor = 1.0;
    isAutoFit = true;
    renderStageWidth();
    if (canvasScroll) {
      canvasScroll.scrollTop = 0;
      canvasScroll.scrollLeft = 0;
    }
  }

  function applyZoom(nextFactor) {
    if (!baseFitWidth) { baseFitWidth = computeFitWidth(); }
    zoomFactor = Math.max(0.5, Math.min(3.0, Math.round(nextFactor * 100) / 100));
    isAutoFit = false;
    renderStageWidth();
  }

  topTabs.forEach(function(btn) {
    btn.addEventListener('click', function() {
      var target = btn.getAttribute('data-tab-target');
      topTabs.forEach(function(b) {
        b.classList.toggle('active', b.getAttribute('data-tab-target') === target);
      });
      topPanes.forEach(function(p) {
        p.classList.toggle('active', p.getAttribute('data-tab-pane') === target);
      });
      if (target === 'blueprint' && isAutoFit) {
        window.requestAnimationFrame(fitBlueprintToViewport);
      }
    });
  });

  var subTabList = document.querySelector('[role="tablist"][data-subtab-list]');
  var subTabs = subTabList ? Array.prototype.slice.call(
    subTabList.querySelectorAll('[role="tab"][data-subtab-target]')
  ) : [];
  var subPanes = Array.prototype.slice.call(
    document.querySelectorAll('[role="tabpanel"][data-subtab-pane]')
  );

  function activateSubTab(key, focusTab) {
    if (!key || !subTabs.length) { return; }
    subTabs.forEach(function(btn) {
      var isMatch = btn.getAttribute('data-subtab-target') === key;
      btn.setAttribute('aria-selected', isMatch ? 'true' : 'false');
      btn.setAttribute('tabindex', isMatch ? '0' : '-1');
      if (isMatch && focusTab) { btn.focus(); }
    });
    subPanes.forEach(function(pane) {
      var isMatch = pane.getAttribute('data-subtab-pane') === key;
      pane.hidden = !isMatch;
    });
  }

  subTabs.forEach(function(btn, idx) {
    btn.addEventListener('click', function() {
      activateSubTab(btn.getAttribute('data-subtab-target'), false);
    });
    btn.addEventListener('keydown', function(ev) {
      var nextIdx = null;
      if (ev.key === 'ArrowRight') { nextIdx = (idx + 1) % subTabs.length; }
      else if (ev.key === 'ArrowLeft') { nextIdx = (idx - 1 + subTabs.length) % subTabs.length; }
      else if (ev.key === 'Home') { nextIdx = 0; }
      else if (ev.key === 'End') { nextIdx = subTabs.length - 1; }
      if (nextIdx !== null) {
        ev.preventDefault();
        activateSubTab(subTabs[nextIdx].getAttribute('data-subtab-target'), true);
      }
    });
  });

  document.querySelectorAll('[data-jump-tab]').forEach(function(el) {
    el.addEventListener('click', function() {
      var targetTab = el.getAttribute('data-jump-tab');
      activateSubTab(targetTab, false);
      var focusKey = el.getAttribute('data-focus-key');
      if (focusKey) { selectKey(focusKey, true, false); }
    });
  });

  function clearSelection() {
    document.querySelectorAll('.is-selected').forEach(function(el) {
      el.classList.remove('is-selected');
    });
  }

  function findTabForElement(el) {
    var cur = el;
    while (cur && cur !== document.body) {
      if (cur.hasAttribute && cur.hasAttribute('data-subtab-pane')) {
        return cur.getAttribute('data-subtab-pane');
      }
      cur = cur.parentNode;
    }
    return null;
  }

  function isInsideClosedDetails(el) {
    var cur = el;
    while (cur && cur !== document.body) {
      if (cur.tagName === 'DETAILS' && !cur.open) { return true; }
      cur = cur.parentNode;
    }
    return false;
  }

  function selectKey(key, scrollRight, allowSwitchTab) {
    if (!key) { return; }
    clearSelection();
    var matchedBoxes = document.querySelectorAll('[data-bbox-key="' + key + '"]');
    var matchedRows = Array.prototype.slice.call(
      document.querySelectorAll('[data-row-key="' + key + '"]')
    );
    matchedBoxes.forEach(function(el) { el.classList.add('is-selected'); });
    matchedRows.forEach(function(el) { el.classList.add('is-selected'); });

    if (!scrollRight || !matchedRows.length) { return; }

    var activePane = subPanes.find(function(p) { return !p.hidden; });
    var activeKey = activePane ? activePane.getAttribute('data-subtab-pane') : null;
    var visibleMatch = matchedRows.find(function(el) {
      return findTabForElement(el) === activeKey && !isInsideClosedDetails(el);
    });

    if (!visibleMatch && allowSwitchTab) {
      var tabOrder = ['bom', 'guard', 'review'];
      for (var i = 0; i < tabOrder.length; i++) {
        var candidate = matchedRows.find(function(el) {
          return findTabForElement(el) === tabOrder[i] && !isInsideClosedDetails(el);
        });
        if (candidate) {
          activateSubTab(tabOrder[i], false);
          visibleMatch = candidate;
          break;
        }
      }
    }

    if (visibleMatch) {
      visibleMatch.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  document.querySelectorAll('[data-row-key]').forEach(function(row) {
    row.addEventListener('click', function() {
      selectKey(row.getAttribute('data-row-key'), false, false);
    });
  });

  document.querySelectorAll('[data-bbox-key]').forEach(function(box) {
    box.addEventListener('click', function() {
      var linked = box.getAttribute('data-target-key') || box.getAttribute('data-bbox-key');
      selectKey(linked, true, true);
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

  var btnIn = document.getElementById('zoom-in');
  var btnOut = document.getElementById('zoom-out');
  var btnReset = document.getElementById('zoom-reset');
  if (btnIn) { btnIn.addEventListener('click', function() { applyZoom(zoomFactor + 0.25); }); }
  if (btnOut) { btnOut.addEventListener('click', function() { applyZoom(zoomFactor - 0.25); }); }
  if (btnReset) { btnReset.addEventListener('click', fitBlueprintToViewport); }

  if (bpImg) {
    if (bpImg.complete && bpImg.naturalWidth > 0) {
      fitBlueprintToViewport();
    } else {
      bpImg.addEventListener('load', fitBlueprintToViewport);
    }
  }
  window.addEventListener('load', fitBlueprintToViewport);
  window.addEventListener('resize', function() {
    if (isAutoFit) { fitBlueprintToViewport(); }
  });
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


def _svg_rect(
    bbox: BBox,
    *,
    css_class: str,
    data_key: str,
    label: str,
    target_key: str = "",
) -> str:
    x = bbox.x0 * 1000.0
    y = bbox.y0 * 1000.0
    w = max(4.0, bbox.width * 1000.0)
    h = max(4.0, bbox.height * 1000.0)
    key_attr = f' data-bbox-key="{_esc(data_key)}"' if data_key else ""
    target_attr = f' data-target-key="{_esc(target_key)}"' if target_key else ""
    return (
        f"<g{key_attr}{target_attr}>"
        f'<rect class="bbox-rect {css_class}" x="{x:.1f}" y="{y:.1f}" '
        f'width="{w:.1f}" height="{h:.1f}" rx="2"{key_attr}{target_attr}>'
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


def _diff_region_target_key(
    region_bbox: BBox,
    rows: list[BomRowDraft],
    tb_bbox: BBox | None,
) -> str:
    best_key = ""
    best_area = 0.0
    for idx, row in enumerate(rows):
        if row.bbox is None:
            continue
        area = row.bbox.intersection_area(region_bbox)
        if area > best_area:
            best_area = area
            best_key = _row_key(row, idx)
    if tb_bbox is not None:
        tb_area = tb_bbox.intersection_area(region_bbox)
        if tb_area > best_area:
            best_key = "title_block"
    return best_key


def _render_judgment_card(
    finding: ReviewFinding,
    dec: LeadDecision | None,
    masked_rows: list[BomRowDraft],
    tb_item_id: str | None,
) -> str:
    disp = dec.disposition if dec else FindingDisposition.ACCEPT
    disp_tag = "tag-green" if disp == FindingDisposition.ACCEPT else "tag-muted"
    disp_label = "LEAD: ACCEPT" if disp == FindingDisposition.ACCEPT else "LEAD: REJECT"
    sev_cls = {
        ReviewSeverity.BLOCKER: "sev-blocker",
        ReviewSeverity.WARNING: "sev-warning",
        ReviewSeverity.INFO: "sev-info",
    }[finding.severity]
    sev_tag = {
        ReviewSeverity.BLOCKER: "tag-red",
        ReviewSeverity.WARNING: "tag-yellow",
        ReviewSeverity.INFO: "tag-cyan",
    }[finding.severity]
    card_cls = "disp-reject" if disp == FindingDisposition.REJECT else f"disp-accept {sev_cls}"
    key = _node_ref_to_key(finding.node_ref, masked_rows, tb_item_id)
    key_attr = f' data-row-key="{_esc(key)}"' if key else ""
    click_cls = " clickable-item" if key else ""
    rationale_txt = dec.rationale if dec else "No rationale recorded."
    lens_label = finding.lens or finding.perspective
    return (
        f'<div class="judgment-card {card_cls}{click_cls}"{key_attr}>'
        f'<div class="meta-row">'
        f'<span class="tag {disp_tag}">{disp_label}</span>'
        f'<span class="tag {sev_tag}">{_esc(finding.severity.value.upper())}</span>'
        f'<span class="meta-ref">{_esc(finding.node_ref)}</span>'
        f'<span class="meta-sep">/</span>'
        f'<span class="meta-rule">{_esc(lens_label)}</span>'
        f'<span class="meta-dim">{_esc(finding.finding_id)}</span>'
        f"</div>"
        f'<div class="item-msg">'
        f"<strong>{_esc(finding.violated_rule)}</strong>: {_esc(finding.message)}"
        f"</div>"
        f'<div class="fix-line">Actionable Fix: {_esc(finding.fix)}</div>'
        f'<div class="rationale">Lead Rationale: {_esc(rationale_txt)}</div>'
        f"</div>"
    )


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
        linked_key = _diff_region_target_key(region.bbox, masked_rows, masked_tb.bbox)
        diff_svg_parts.append(
            _svg_rect(
                region.bbox,
                css_class="bbox-diff",
                data_key=f"diff:{i}",
                target_key=linked_key,
                label=label,
            )
        )

    roi_svg_parts: list[str] = []
    for roi in packet.rois:
        label = f"ROI {roi.name.value} ({roi.strategy}, {roi.width_px}x{roi.height_px}px)"
        roi_svg_parts.append(
            _svg_rect(roi.bbox, css_class="bbox-roi", data_key="", label=label)
        )

    b64_img = base64.b64encode(page_png_bytes).decode("ascii")
    aspect_ratio = (
        round(packet.page_width_pt / packet.page_height_pt, 5)
        if packet.page_height_pt > 0
        else 1.414
    )

    light_label = {
        "green": "GREEN / PASS",
        "yellow": "YELLOW / CONTESTED",
        "red": "RED / REJECT",
    }[bundle.light]
    breaker_tag = (
        '<span class="tag tag-red">CIRCUIT BREAKER TRIPPED</span>'
        if bundle.circuit_breaker_tripped
        else '<span class="tag tag-green">CIRCUIT BREAKER CLEAR</span>'
    )
    escalate_tag = (
        '<span class="tag tag-yellow">HUMAN REVIEW</span>'
        if bundle.escalate_to_human
        else '<span class="tag tag-green">AUTO-CLEAR</span>'
    )
    consec = last_attempt.breaker.consecutive_rejects if last_attempt else 0
    rev_str = (
        f"{masked_tb.major_rev}.{masked_tb.minor_seq}"
        if masked_tb.major_rev and masked_tb.minor_seq is not None
        else "-"
    )

    # Tab 1: BOM & Title
    bom_rows_html: list[str] = []
    for idx, (row, light) in enumerate(zip(masked_rows, row_lights, strict=True)):
        key = _row_key(row, idx)
        badges: list[str] = []
        if row.child_item_id and row.child_item_id in restricted_ids:
            badges.append('<span class="tag tag-ghost">ACL GHOST</span>')
        if row.stitched_from_overflow:
            badges.append('<span class="tag tag-cyan">STITCHED</span>')
        badge_html = f" {' '.join(badges)}" if badges else ""
        bom_rows_html.append(
            f'<tr class="selectable-row" data-row-key="{_esc(key)}">'
            f'<td class="mono">{_esc(row.find_no if row.find_no is not None else "-")}</td>'
            f'<td class="mono">{_esc(row.child_item_id or "-")}</td>'
            f"<td>{_esc(row.name or '-')}{badge_html}</td>"
            f'<td class="mono">{_esc(_fmt_qty(row.qty))}</td>'
            f'<td class="mono">{_esc(row.unit or "-")}</td>'
            f'<td><span class="dot dot-{light}" title="{light.upper()}"></span></td>'
            f"</tr>"
        )
    bom_tbody = (
        "".join(bom_rows_html)
        if bom_rows_html
        else '<tr><td colspan="6" class="empty-note">No BOM rows extracted.</td></tr>'
    )

    # Tab 2: Guard Checks (sorted strictly by severity: BLOCKER -> WARNING -> INFO)
    sorted_issues = sorted(report.issues, key=lambda item: _SEVERITY_ORDER[item.severity])
    alerts_html: list[str] = []
    for issue in sorted_issues:
        sev_cls = {
            ReviewSeverity.BLOCKER: "sev-blocker",
            ReviewSeverity.WARNING: "sev-warning",
            ReviewSeverity.INFO: "sev-info",
        }[issue.severity]
        sev_tag = {
            ReviewSeverity.BLOCKER: "tag-red",
            ReviewSeverity.WARNING: "tag-yellow",
            ReviewSeverity.INFO: "tag-cyan",
        }[issue.severity]
        key = _node_ref_to_key(issue.node_ref, masked_rows, masked_tb.item_id)
        key_attr = f' data-row-key="{_esc(key)}"' if key else ""
        click_cls = " clickable-item" if key else ""
        locate_hint = '<span class="tag tag-cyan">LOCATE</span>' if key else ""
        fix_html = f'<div class="fix-line">Fix: {_esc(issue.fix)}</div>' if issue.fix else ""
        alerts_html.append(
            f'<div class="alert-item {sev_cls}{click_cls}" '
            f'data-severity="{_esc(issue.severity.value)}"{key_attr}>'
            f'<div class="meta-row">'
            f'<span class="tag {sev_tag}">{_esc(issue.severity.value.upper())}</span>'
            f'<span class="meta-ref">{_esc(issue.node_ref)}</span>'
            f'<span class="meta-sep">/</span>'
            f'<span class="meta-rule">{_esc(issue.rule_id)}</span>'
            f'<span class="meta-dim">{_esc(issue.issue_id)}</span>'
            f"{locate_hint}"
            f"</div>"
            f'<div class="item-msg">{_esc(issue.message)}</div>'
            f"{fix_html}"
            f"</div>"
        )
    if not alerts_html:
        alerts_html.append('<div class="empty-note">No deterministic guard issues detected.</div>')

    # Tab 3: AI Review (accepted expanded; rejected + perspective raw details folded)
    accepted_pairs: list[tuple[ReviewFinding, LeadDecision | None]] = []
    rejected_pairs: list[tuple[ReviewFinding, LeadDecision | None]] = []
    for finding in verdict.findings:
        dec = decisions_by_id.get(finding.finding_id)
        disp = dec.disposition if dec else FindingDisposition.ACCEPT
        if disp == FindingDisposition.REJECT:
            rejected_pairs.append((finding, dec))
        else:
            accepted_pairs.append((finding, dec))

    accepted_pairs.sort(key=lambda pair: _SEVERITY_ORDER[pair[0].severity])
    rejected_pairs.sort(key=lambda pair: _SEVERITY_ORDER[pair[0].severity])

    accepted_cards_html = [
        _render_judgment_card(f, d, masked_rows, masked_tb.item_id)
        for f, d in accepted_pairs
    ]
    if not accepted_cards_html:
        accepted_cards_html.append(
            '<div class="empty-note">No Lead-accepted adversarial findings.</div>'
        )

    rejected_cards_html = [
        _render_judgment_card(f, d, masked_rows, masked_tb.item_id)
        for f, d in rejected_pairs
    ]
    if not rejected_cards_html:
        rejected_cards_html.append(
            '<div class="empty-note">No rejected noise findings in this review.</div>'
        )

    persp_rows: list[str] = []
    for pr in verdict.perspective_results:
        ok = pr.status.value == "ok"
        p_cls = "tag-green" if ok else "tag-red"
        model_meta = f"{pr.provider_family or '-'} / {pr.model_id or '-'}"
        notes = pr.error or (
            "degraded_isolation=true" if pr.degraded_isolation else "isolated=true"
        )
        persp_rows.append(
            "<tr>"
            f"<td>{_esc(pr.perspective)}</td>"
            f'<td><span class="tag {p_cls}">{_esc(pr.status.value.upper())}</span></td>'
            f'<td class="mono">{len(pr.findings)}</td>'
            f'<td class="mono">{_esc(model_meta)}</td>'
            f'<td class="mono">{"HIT" if pr.cache_hit else "MISS"} ({pr.tokens_spent} tok)</td>'
            f'<td class="mono" style="font-size:11px">{_esc(notes)}</td>'
            "</tr>"
        )

    attempt_rows: list[str] = []
    for att in bundle.attempts:
        v_cls = {
            "PASS": "tag-green",
            "CONTESTED": "tag-yellow",
            "REJECT": "tag-red",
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
            f'<td><span class="tag {v_cls}">{_esc(att.verdict.verdict.value)}</span></td>'
            f'<td class="mono">{att.breaker.consecutive_rejects}</td>'
            f'<td class="mono">{breaker_state}</td>'
            f'<td class="mono" style="font-size:11px">{_esc(extra[:140])}</td>'
            "</tr>"
        )

    has_blocking_or_warning = any(
        i.severity in (ReviewSeverity.BLOCKER, ReviewSeverity.WARNING)
        for i in report.issues
    )
    default_subtab: SubTabKey = "guard" if has_blocking_or_warning else "bom"

    accepted_count = len(accepted_pairs)
    rejected_count = len(rejected_pairs)
    guard_kpi_cls = (
        "sk-red"
        if any(i.severity == ReviewSeverity.BLOCKER for i in report.issues)
        else ("sk-yellow" if has_blocking_or_warning else "sk-green")
    )
    lead_kpi_cls = (
        "sk-red"
        if accepted_count > 0 and bundle.light == "red"
        else ("sk-yellow" if accepted_count > 0 else "sk-green")
    )

    def _tab_attrs(key: SubTabKey) -> str:
        sel = "true" if key == default_subtab else "false"
        tidx = "0" if key == default_subtab else "-1"
        return (
            f'id="subtab-{key}" role="tab" aria-selected="{sel}" '
            f'aria-controls="subpanel-{key}" tabindex="{tidx}" '
            f'data-subtab-target="{key}"'
        )

    def _pane_attrs(key: SubTabKey) -> str:
        hidden_attr = "" if key == default_subtab else " hidden"
        return (
            f'id="subpanel-{key}" class="subtab-pane" role="tabpanel" '
            f'aria-labelledby="subtab-{key}" data-subtab-pane="{key}"{hidden_attr}'
        )

    return f"""
<div class="split-grid">
  <div class="bp-left-pane">
    <div class="panel-head">
      <h2>Blueprint Canvas &amp; Overlay</h2>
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
          <button type="button" class="btn-sm" id="zoom-out" title="Zoom out">-</button>
          <span class="mono" id="zoom-val">Fit</span>
          <button type="button" class="btn-sm" id="zoom-in" title="Zoom in">+</button>
          <button type="button" class="btn-sm" id="zoom-reset" title="Fit to viewport">Fit</button>
        </div>
      </div>
    </div>
    <div class="canvas-scroll" id="canvas-scroll">
      <div class="bp-stage" id="bp-stage" data-aspect-ratio="{aspect_ratio}"
           style="aspect-ratio:{aspect_ratio}">
        <img id="bp-img" src="data:image/png;base64,{b64_img}"
             alt="Flattened Engineering Blueprint">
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
      <span>Click any BOM row, guard alert, or BBox to cross-highlight</span>
    </div>
  </div>

  <div class="bp-right-pane">
    <section class="sticky-summary banner-{bundle.light}" data-section="sticky-summary"
             aria-label="Sticky Verification Summary">
      <div class="summary-tier-1">
        <div class="summary-status-group">
          <span class="tag tag-{bundle.light}">{light_label}</span>
          {breaker_tag}
          {escalate_tag}
        </div>
        <div class="summary-meta mono">
          {_esc(bundle.source_name)} &middot; {_esc(bundle.source_sha256[:12])}
          &middot; Att {len(bundle.attempts)} &middot; Rej {consec}
        </div>
      </div>

      <div class="summary-tier-2">
        <div class="tb-spec-strip" data-jump-tab="bom" data-focus-key="title_block"
             title="Jump to Title Block and highlight on blueprint">
          <span class="tb-spec-item">
            <span class="ck">Item</span>
            <span class="cv mono">{_esc(masked_tb.item_id or "-")}</span>
          </span>
          <span class="tb-spec-item">
            <span class="ck">Rev</span>
            <span class="cv mono">{_esc(rev_str)}</span>
          </span>
          <span class="tb-spec-item">
            <span class="ck">Name</span>
            <span class="cv">{_esc(masked_tb.name or "-")}</span>
          </span>
          <span class="tb-spec-item">
            <span class="ck">Mat</span>
            <span class="cv">{_esc(masked_tb.material or "-")}</span>
          </span>
        </div>

        <div class="summary-kpis">
          <button type="button" class="summary-kpi" data-jump-tab="bom">
            <span class="sk-label">BOM Rows</span>
            <span class="sk-val">{len(masked_rows)}</span>
          </button>
          <button type="button" class="summary-kpi" data-jump-tab="guard">
            <span class="sk-label">Guard Issues</span>
            <span class="sk-val {guard_kpi_cls}">{len(report.issues)}</span>
          </button>
          <button type="button" class="summary-kpi" data-jump-tab="review">
            <span class="sk-label">Lead Accepted</span>
            <span class="sk-val {lead_kpi_cls}">{accepted_count}</span>
          </button>
        </div>
      </div>
    </section>

    <div class="right-tabs-shell">
      <div class="subtab-bar" role="tablist" data-subtab-list="blueprint"
           aria-label="Blueprint Proofreading Tabs">
        <button type="button" class="subtab-btn" {_tab_attrs("bom")}>
          <span>BOM &amp; Title</span>
          <span class="tab-badge">{len(masked_rows)}</span>
        </button>
        <button type="button" class="subtab-btn" {_tab_attrs("guard")}>
          <span>Guard Checks</span>
          <span class="tab-badge">{len(report.issues)}</span>
        </button>
        <button type="button" class="subtab-btn" {_tab_attrs("review")}>
          <span>AI Review</span>
          <span class="tab-badge">{accepted_count}</span>
        </button>
      </div>

      <div class="right-tab-scroll">
        <div {_pane_attrs("bom")}>
          <div class="sub-card clickable-item" data-row-key="title_block">
            <h3>
              <span>Title Block Draft (ACL-Sanitized)</span>
              <span class="meta-dim">Click to highlight</span>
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

          <div class="sub-card">
            <h3>
              <span>BOM Draft Table ({len(masked_rows)} rows)</span>
              <span class="meta-dim">Click row to highlight BBox</span>
            </h3>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Find No.</th>
                    <th>Item ID</th>
                    <th>Description</th>
                    <th>Qty</th>
                    <th>Unit</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {bom_tbody}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div {_pane_attrs("guard")}>
          <div class="sub-card">
            <h3>
              <span>Deterministic Guard Checks ({len(report.issues)})</span>
              <span class="meta-dim">Severity Ranked &middot; Zero-LLM Rules</span>
            </h3>
            {"".join(alerts_html)}
          </div>
        </div>

        <div {_pane_attrs("review")}>
          <div class="sub-card" data-section="lead-accepted">
            <h3>
              <span>Lead Judgment Accepted ({accepted_count})</span>
              <span class="meta-dim">Rejected noise folded: {rejected_count}</span>
            </h3>
            {"".join(accepted_cards_html)}
          </div>

          <details class="collapse-box" data-collapse="rejected-findings">
            <summary>
              <span class="sum-title">Lead Rejected Noise / Dismissed Findings</span>
              <span class="tag tag-muted">{rejected_count}</span>
            </summary>
            <div class="collapse-body">
              {"".join(rejected_cards_html)}
            </div>
          </details>

          <details class="collapse-box" data-collapse="perspective-details">
            <summary>
              <span class="sum-title">Perspective Raw Details &amp; Circuit Breaker Timeline</span>
              <span class="tag tag-cyan">{len(verdict.perspective_results)} LENSES</span>
            </summary>
            <div class="collapse-body">
              <div>
                <div class="section-subhead">Adversarial Lens Execution</div>
                <div class="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Lens / Perspective</th>
                        <th>Status</th>
                        <th>Raw Findings</th>
                        <th>Provider / Model</th>
                        <th>Cache / Tokens</th>
                        <th>Isolation / Error</th>
                      </tr>
                    </thead>
                    <tbody>{"".join(persp_rows)}</tbody>
                  </table>
                </div>
              </div>
              <div>
                <div class="section-subhead">Circuit Breaker &amp; Retry History</div>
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
          </details>
        </div>
      </div>
    </div>
  </div>
</div>
"""


def _render_pin_diff_section(pin_diff: PinDiffReport) -> str:
    status_tag = (
        '<span class="tag tag-green">IDENTICAL SNAPSHOTS</span>'
        if pin_diff.identical
        else f'<span class="tag tag-yellow">{len(pin_diff.items)} DIFFERENCES</span>'
    )
    kind_styles = {
        "added": "tag-green",
        "removed": "tag-red",
        "revision_changed": "tag-cyan",
        "qty_changed": "tag-yellow",
        "blueprint_changed": "tag-ghost",
    }
    rows: list[str] = []
    for item in pin_diff.items:
        k_cls = kind_styles.get(item.kind, "tag-muted")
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
            f'<td><span class="tag {k_cls}">{_esc(item.kind.upper())}</span></td>'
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
    {status_tag}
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
    cost_tag = (
        '<span class="tag tag-green">COST COMPLETE = TRUE</span>'
        if impact.cost_complete
        else '<span class="tag tag-red">COST COMPLETE = FALSE (LOCKED)</span>'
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

    parent_rows: list[str] = []
    for node in impact.impacted_parents:
        badges: list[str] = []
        if node.is_top_level:
            badges.append('<span class="tag tag-cyan">TOP PRODUCT</span>')
        if node.is_ghost:
            badges.append('<span class="tag tag-ghost">ACL GHOST</span>')
        if not node.cost_complete:
            badges.append('<span class="tag tag-red">COST LOCKED</span>')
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
        badge_str = f" {' '.join(badges)}" if badges else ""
        parent_rows.append(
            "<tr>"
            f'<td class="mono">L{node.depth}</td>'
            f'<td class="mono">{_esc(node.item_id)}</td>'
            f"<td>{_esc(node.name)}{badge_str}</td>"
            f'<td class="mono">{_esc(node.revision_label or "-")}</td>'
            f'<td class="mono">{_esc(_fmt_qty(node.cumulative_qty))}</td>'
            f'<td class="mono">{_esc(ext_txt)}</td>'
            f'<td class="mono">{_esc(bom_txt)}</td>'
            f"<td>{paths_html}</td>"
            "</tr>"
        )

    risk_rows: list[str] = []
    for risk in impact.supplier_risks:
        s_cls = (
            "tag-red"
            if risk.severity == "high"
            else ("tag-yellow" if risk.severity == "medium" else "tag-cyan")
        )
        tag_items = " ".join(
            f'<span class="tag {"tag-red" if t == "SINGLE_SOURCE" else "tag-yellow"}">'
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
            f'<td><span class="tag {s_cls}">{_esc(risk.severity.upper())}</span></td>'
            f'<td class="mono">{_esc(risk.item_id)}</td>'
            f"<td>{sup_cell}</td>"
            f'<td class="mono">{_esc(risk.region or "-")}</td>'
            f'<td class="mono">{_esc(lead_txt)}</td>'
            f"<td>{tag_items}</td>"
            "</tr>"
        )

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
            f'<td><span class="tag tag-muted">{_esc(ecn.status)}</span></td>'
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
    {cost_tag}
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
            "Blueprint Proofreading</button>"
        )
        panes_html.append(
            f'<section class="view-pane{bp_active}" data-tab-pane="blueprint">'
            f"{blueprint_pane_html}</section>"
        )

    if diff_pane_html is not None:
        df_active = " active" if default_tab == "diff" else ""
        tabs_html.append(
            f'<button type="button" class="tab-btn{df_active}" data-tab-target="diff">'
            "BOM / ECN Diff</button>"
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
        '  <span class="offline-tag">OFFLINE SINGLE-FILE</span>\n'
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

"""Self-contained 100% offline single-file HTML report for EBOM-to-MBOM sync and routing."""

from __future__ import annotations

import html
from pathlib import Path

from .schema import MBOMView, SyncDiffReport


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _format_qty(qty: float) -> str:
    return f"{qty:g}"


def _render_tag_list(values: list[str], badge_class: str, empty_text: str = "None") -> str:
    if not values:
        return f'<span class="muted">{_esc(empty_text)}</span>'
    chips = "".join(f'<span class="badge {badge_class}">{_esc(v)}</span>' for v in values)
    return f'<div class="tag-wrap">{chips}</div>'


def _render_sync_diff_panel(sync_diff: SyncDiffReport) -> str:
    buckets = [
        ("Added from EBOM", sync_diff.added_from_ebom, "badge-added"),
        ("Updated from EBOM", sync_diff.updated_from_ebom, "badge-updated"),
        ("Removed EBOM Items", sync_diff.removed_ebom_items, "badge-removed"),
        ("Flattened Phantoms", sync_diff.flattened_phantoms, "badge-phantom"),
        ("Preserved Manufacturing Items", sync_diff.preserved_mfg_items, "badge-origin-mfg"),
        ("Orphaned Operation Links", sync_diff.orphaned_operation_links, "badge-orphan"),
    ]
    cards = []
    for heading, items, cls in buckets:
        cards.append(
            f"""
            <div class="diff-card">
              <div class="diff-card-head">
                <span>{_esc(heading)}</span>
                <span class="badge {cls}">{len(items)}</span>
              </div>
              {_render_tag_list(items, cls, empty_text="None")}
            </div>"""
        )
    return f"""
    <section id="sync-diff-panel" class="panel">
      <h2>EBOM-to-MBOM Sync Diff</h2>
      <div class="diff-grid">
        {"".join(cards)}
      </div>
    </section>"""


def render_mbom_sync_report_html(
    mbom_view: MBOMView,
    output_html_path: Path,
    sync_diff: SyncDiffReport | None = None,
    title: str = "OpenDatum EBOM-to-MBOM Sync & Routing Report",
) -> Path:
    """Render a 100% offline self-contained single-file HTML report for an MBOMView.

    Uses inline CSS only with zero external CDN dependencies and escapes all
    dynamic fields safely.
    """
    dst_html = Path(output_html_path)

    total_items = len(mbom_view.items)
    if sync_diff is not None:
        flattened_phantom_count = len(sync_diff.flattened_phantoms)
        preserved_mfg_count = len(sync_diff.preserved_mfg_items)
        orphaned_op_count = len(sync_diff.orphaned_operation_links)
    else:
        unique_phantoms = {
            ph for item in mbom_view.items for ph in item.flattened_from
        }
        flattened_phantom_count = len(unique_phantoms)
        preserved_mfg_count = sum(
            1 for item in mbom_view.items if item.origin == "manufacturing"
        )
        orphaned_op_count = 0

    routing_op_count = len(mbom_view.operations)

    item_rows: list[str] = []
    for item in mbom_view.items:
        origin_cls = (
            "badge-origin-mfg" if item.origin == "manufacturing" else "badge-origin-ebom"
        )
        cat_cls = f"badge-cat-{item.item_category}"
        source_sub = ""
        if item.source_ebom_part_number and item.source_ebom_part_number != item.mfg_part_number:
            source_sub = (
                f'<div class="sub-meta">EBOM: {_esc(item.source_ebom_part_number)}</div>'
            )
        notes_sub = f'<div class="sub-meta">{_esc(item.notes)}</div>' if item.notes else ""

        trace_badges: list[str] = []
        if item.locked_by_mfg:
            trace_badges.append('<span class="badge badge-locked">LOCKED BY MFG</span>')
        for ph in item.flattened_from:
            trace_badges.append(
                f'<span class="badge badge-phantom">from: {_esc(ph)}</span>'
            )
        trace_html = (
            f'<div class="tag-wrap">{"".join(trace_badges)}</div>'
            if trace_badges
            else '<span class="muted">&mdash;</span>'
        )

        parent_cell = (
            f"<code>{_esc(item.parent_mfg_part_number)}</code>"
            if item.parent_mfg_part_number
            else '<span class="muted">ROOT</span>'
        )
        op_cell = (
            f'<span class="badge badge-op">{_esc(item.operation_code)}</span>'
            if item.operation_code
            else '<span class="muted">&mdash;</span>'
        )

        item_rows.append(
            f"""
            <tr>
              <td><code>{_esc(item.mfg_part_number)}</code>{source_sub}</td>
              <td>{_esc(item.name)}{notes_sub}</td>
              <td>{parent_cell}</td>
              <td class="num">{_esc(_format_qty(item.quantity))}</td>
              <td><span class="badge {origin_cls}">{_esc(item.origin.upper())}</span></td>
              <td><span class="badge {cat_cls}">{_esc(item.item_category.upper())}</span></td>
              <td>{op_cell}</td>
              <td>{trace_html}</td>
            </tr>"""
        )

    op_rows: list[str] = []
    for op in mbom_view.operations:
        consumed_html = _render_tag_list(
            op.consumed_part_numbers, "badge-consumed", empty_text="—"
        )
        fixtures_html = _render_tag_list(
            op.assigned_fixtures, "badge-cat-fixture", empty_text="—"
        )
        op_rows.append(
            f"""
            <tr>
              <td class="num">{op.sequence}</td>
              <td><span class="badge badge-op">{_esc(op.op_code)}</span></td>
              <td>{_esc(op.op_name)}</td>
              <td><code>{_esc(op.work_center)}</code></td>
              <td>{consumed_html}</td>
              <td>{fixtures_html}</td>
              <td class="num">{op.estimated_minutes:.1f} min</td>
            </tr>"""
        )

    diff_panel_html = _render_sync_diff_panel(sync_diff) if sync_diff is not None else ""

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(title)}</title>
  <style>
    :root {{
      --bg: #0f172a;
      --surface: #1e293b;
      --surface-alt: #162032;
      --border: #334155;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #38bdf8;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.45;
    }}
    .container {{
      max-width: 1280px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }}
    header {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px 22px;
    }}
    header h1 {{
      margin: 0 0 6px 0;
      font-size: 20px;
      color: #f8fafc;
    }}
    .header-meta {{
      font-size: 13px;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      gap: 16px;
    }}
    .header-meta code {{
      color: #f8fafc;
      background: rgba(15, 23, 42, 0.7);
      padding: 2px 6px;
      border-radius: 4px;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 12px;
    }}
    .kpi-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px 16px;
    }}
    .kpi-value {{
      font-size: 26px;
      font-weight: 700;
      color: #f8fafc;
    }}
    .kpi-label {{
      font-size: 12px;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-top: 4px;
    }}
    .kpi-warn .kpi-value {{ color: #fbbf24; }}
    .kpi-danger .kpi-value {{ color: #fb7185; }}
    .panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px 20px;
      overflow-x: auto;
    }}
    .panel h2 {{
      margin: 0 0 14px 0;
      font-size: 16px;
      color: #f8fafc;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }}
    th, td {{
      text-align: left;
      padding: 10px 10px;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    th {{
      color: var(--muted);
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      background: var(--surface-alt);
    }}
    tbody tr:hover {{
      background: rgba(56, 189, 248, 0.06);
    }}
    .num {{
      text-align: right;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
    }}
    .sub-meta {{
      font-size: 11px;
      color: var(--muted);
      margin-top: 3px;
    }}
    .muted {{ color: var(--muted); }}
    .tag-wrap {{
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
    }}
    .badge {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.03em;
      white-space: nowrap;
    }}
    .badge-origin-ebom {{ background: rgba(56, 189, 248, 0.18); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.45); }}
    .badge-origin-mfg {{ background: rgba(168, 85, 247, 0.22); color: #d8b4fe; border: 1px solid rgba(168, 85, 247, 0.5); }}
    .badge-cat-assembly {{ background: rgba(99, 102, 241, 0.22); color: #a5b4fc; }}
    .badge-cat-part {{ background: rgba(148, 163, 184, 0.2); color: #cbd5e1; }}
    .badge-cat-fixture {{ background: rgba(245, 158, 11, 0.22); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.5); }}
    .badge-cat-tooling {{ background: rgba(236, 72, 153, 0.2); color: #f9a8d4; border: 1px solid rgba(236, 72, 153, 0.45); }}
    .badge-cat-consumable {{ background: rgba(20, 184, 166, 0.2); color: #5eead4; }}
    .badge-locked {{ background: rgba(234, 179, 8, 0.2); color: #fde047; border: 1px solid rgba(234, 179, 8, 0.5); }}
    .badge-phantom {{ background: rgba(14, 165, 233, 0.18); color: #bae6fd; border: 1px dashed rgba(56, 189, 248, 0.6); }}
    .badge-op {{ background: rgba(34, 197, 94, 0.18); color: #86efac; border: 1px solid rgba(34, 197, 94, 0.4); }}
    .badge-consumed {{ background: rgba(148, 163, 184, 0.16); color: #e2e8f0; }}
    .badge-added {{ background: rgba(34, 197, 94, 0.22); color: #86efac; }}
    .badge-updated {{ background: rgba(56, 189, 248, 0.22); color: #7dd3fc; }}
    .badge-removed {{ background: rgba(239, 68, 68, 0.22); color: #fca5a5; }}
    .badge-orphan {{ background: rgba(244, 63, 94, 0.25); color: #fda4af; border: 1px solid rgba(244, 63, 94, 0.55); }}
    .diff-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 12px;
    }}
    .diff-card {{
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
    }}
    .diff-card-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 8px;
      font-size: 12px;
      font-weight: 600;
      color: #f8fafc;
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>{_esc(title)}</h1>
      <div class="header-meta">
        <span>View ID: <code>{_esc(mbom_view.view_id)}</code></span>
        <span>Root Part: <code>{_esc(mbom_view.root_part_number)}</code></span>
        <span>Manufacturing View: <code>{_esc(mbom_view.mfg_view_name)}</code></span>
        <span>Mode: <code>100% Offline Single-File Report</code></span>
      </div>
    </header>

    <section id="summary-metrics" class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-value">{total_items}</div>
        <div class="kpi-label">Total MBOM Items</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-value">{flattened_phantom_count}</div>
        <div class="kpi-label">Flattened Phantoms</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-value">{preserved_mfg_count}</div>
        <div class="kpi-label">Preserved Mfg Fixtures / Tooling</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-value">{routing_op_count}</div>
        <div class="kpi-label">Routing Operations</div>
      </div>
      <div class="kpi-card {"kpi-danger" if orphaned_op_count > 0 else ""}">
        <div class="kpi-value">{orphaned_op_count}</div>
        <div class="kpi-label">Orphaned Operation Links</div>
      </div>
    </section>

    {diff_panel_html}

    <section id="mbom-items-section" class="panel">
      <h2>Manufacturing BOM Items</h2>
      <table id="mbom-items-table">
        <thead>
          <tr>
            <th>MFG Part Number</th>
            <th>Description / Notes</th>
            <th>Parent MFG Part</th>
            <th class="num">Qty</th>
            <th>Origin</th>
            <th>Category</th>
            <th>Op Code</th>
            <th>Lock &amp; Phantom Traceability</th>
          </tr>
        </thead>
        <tbody>
          {"".join(item_rows)}
        </tbody>
      </table>
    </section>

    <section id="routing-section" class="panel">
      <h2>Routing &amp; Operation BOM</h2>
      <table id="routing-op-bom-table">
        <thead>
          <tr>
            <th class="num">Seq</th>
            <th>Op Code</th>
            <th>Operation Name</th>
            <th>Work Center</th>
            <th>Consumed Parts</th>
            <th>Assigned Fixtures / Tooling</th>
            <th class="num">Est. Minutes</th>
          </tr>
        </thead>
        <tbody>
          {"".join(op_rows)}
        </tbody>
      </table>
    </section>
  </div>
</body>
</html>
"""

    dst_html.parent.mkdir(parents=True, exist_ok=True)
    dst_html.write_text(html_doc, encoding="utf-8", newline="\n")
    return dst_html

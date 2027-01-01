#!/usr/bin/env python3
"""Generate fully sanitized, synthetic engineering-drawing PDFs for the blueprint pipeline.

Idempotent and byte-deterministic (fixed metadata, no random file id). Output:

* ``examples/blueprints/asm_arm_101_a1_clean.pdf``  clean assembly drawing (ASM-ARM-101 A.1)
* ``examples/blueprints/asm_exo_100_a1_trap.pdf``   drawing with planted industrial landmines:
  a white cover box plus a red-pen FreeText changing a quantity (PDF annotations on top of the
  base drawing), a right-overflowing cell and a continuation line without find_no, a find_no
  gap (10/20/40, 30 missing), the shared part PRT-BRG-608ZZ and the restricted ASM-SEC-FW.

The ``BlueprintSpec`` helpers expose the page geometry so tests can build faithful mock VLM
answers without reading pixels.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

PAGE_W = 1190.0
PAGE_H = 842.0

# Table geometry as fractions of the page.
BOM_X0, BOM_X1, BOM_Y0 = 0.56, 0.97, 0.05
ROW_H = 0.05
COLUMNS: tuple[tuple[str, float], ...] = (
    ("FIND NO", 0.09),
    ("ITEM ID", 0.22),
    ("DESCRIPTION", 0.35),
    ("QTY", 0.08),
    ("UNIT", 0.08),
    ("NOTE", 0.18),
)
TB_X0, TB_X1, TB_Y0, TB_ROW_H = 0.62, 0.97, 0.80, 0.0425
TB_LABEL_FRACTION = 0.30
TB_LABELS = ("ITEM NO", "REV", "NAME", "MATERIAL")

Rect = tuple[float, float, float, float]  # normalized (x0, y0, x1, y1)


@dataclass(frozen=True)
class BomLine:
    """One physical table line (continuation lines have empty find_no / item_id)."""

    find_no: str
    item_id: str
    description: str
    qty: str
    unit: str
    note: str = ""


@dataclass(frozen=True)
class CoverAnnotation:
    """White cover box + red-pen FreeText that overwrites a cell of a physical line."""

    line_index: int
    column: str
    new_text: str


@dataclass(frozen=True)
class BlueprintSpec:
    filename: str
    item_id: str
    revision: str
    name: str
    material: str
    lines: tuple[BomLine, ...]
    annotations: tuple[CoverAnnotation, ...] = field(default_factory=tuple)


def build_clean_spec() -> BlueprintSpec:
    return BlueprintSpec(
        filename="asm_arm_101_a1_clean.pdf",
        item_id="ASM-ARM-101",
        revision="A.1",
        name="OPEN 6-DOF DESKTOP ROBOTIC ARM",
        material="N/A ASSEMBLY",
        lines=(
            BomLine("10", "ASM-ARM-BASE", "ARM BASE TURRET SUB-ASSY", "1", "EA"),
            BomLine("20", "ASM-ARM-JNT", "ROTARY ACTUATOR JOINT MODULE", "3", "EA"),
            BomLine("30", "PRT-LNK-UPPER", "CNC AL UPPER ARM LINK 220MM", "2", "EA"),
            BomLine("40", "ASM-ARM-GRIP", "PARALLEL TWO-FINGER GRIPPER", "1", "EA"),
        ),
    )


def build_trap_spec() -> BlueprintSpec:
    return BlueprintSpec(
        filename="asm_exo_100_a1_trap.pdf",
        item_id="ASM-EXO-100",
        revision="A.1",
        name="MODULAR ASSISTIVE EXOSKELETON UNIT",
        material="N/A ASSEMBLY",
        lines=(
            BomLine("10", "ASM-EXO-HIP", "EXO HIP ACTUATOR MODULE", "2", "EA"),
            BomLine("20", "ASM-EXO-KNEE", "EXO KNEE LINKAGE MODULE", "2", "EA"),
            BomLine("", "", "W/ CARBON STRUT OPTION", "", ""),  # continuation, no find_no
            # find_no 30 is intentionally missing; description overflows into the NOTE column
            BomLine("40", "PRT-BRG-608ZZ", "DEEP GROOVE BALL", "2", "EA", "BEARING 8X22X7"),
            BomLine("50", "ASM-SEC-FW", "SECRET TORQUE SENSOR PACK", "1", "EA"),
        ),
        # Base layer says 2, the red-pen overlay says 4.
        annotations=(CoverAnnotation(line_index=3, column="QTY", new_text="4"),),
    )


ALL_SPECS = (build_clean_spec, build_trap_spec)


# --------------------------------------------------------------------------- geometry helpers
def _column_edges() -> dict[str, tuple[float, float]]:
    width = BOM_X1 - BOM_X0
    edges: dict[str, tuple[float, float]] = {}
    cursor = BOM_X0
    for name, fraction in COLUMNS:
        edges[name] = (cursor, cursor + fraction * width)
        cursor += fraction * width
    return edges


def bom_table_rect(spec: BlueprintSpec) -> Rect:
    return (BOM_X0, BOM_Y0, BOM_X1, BOM_Y0 + (len(spec.lines) + 1) * ROW_H)


def title_block_rect() -> Rect:
    return (TB_X0, TB_Y0, TB_X1, TB_Y0 + len(TB_LABELS) * TB_ROW_H)


def line_rect(line_index: int) -> Rect:
    """Whole-width normalized box of the physical BOM line (0 = first line below the header)."""
    y0 = BOM_Y0 + (line_index + 1) * ROW_H
    return (BOM_X0, y0, BOM_X1, y0 + ROW_H)


def cell_rect(line_index: int, column: str) -> Rect:
    x0, x1 = _column_edges()[column]
    _, y0, _, y1 = line_rect(line_index)
    return (x0, y0, x1, y1)


# --------------------------------------------------------------------------- drawing
def _pt(rect: Rect) -> pymupdf.Rect:
    return pymupdf.Rect(rect[0] * PAGE_W, rect[1] * PAGE_H, rect[2] * PAGE_W, rect[3] * PAGE_H)


def _text(page: pymupdf.Page, x: float, y: float, text: str, size: float = 8.5) -> None:
    if text:
        page.insert_text(pymupdf.Point(x, y), text, fontsize=size, fontname="helv", color=(0, 0, 0))


def _draw_decor(page: pymupdf.Page) -> None:
    """Left-hand 'part view' noise: outlines, circles and centre lines (no grids)."""
    page.draw_rect(pymupdf.Rect(90, 150, 430, 230), color=(0, 0, 0), width=1.2)
    page.draw_rect(pymupdf.Rect(150, 260, 370, 520), color=(0, 0, 0), width=1.2)
    page.draw_circle(pymupdf.Point(260, 390), 70, color=(0, 0, 0), width=1.2)
    page.draw_circle(pymupdf.Point(260, 390), 25, color=(0, 0, 0), width=1.2)
    page.draw_line(pymupdf.Point(80, 390), pymupdf.Point(450, 390), color=(0, 0, 0), width=0.6)
    page.draw_line(pymupdf.Point(260, 240), pymupdf.Point(260, 540), color=(0, 0, 0), width=0.6)
    page.draw_rect(pymupdf.Rect(480, 560, 520, 600), color=(0, 0, 0), width=1.2)
    _text(page, 100, 250, "VIEW A-A  SCALE 1:2", 9)
    _text(page, 100, 600, "ALL DIMENSIONS IN MM", 9)


def _draw_table(page: pymupdf.Page, spec: BlueprintSpec) -> None:
    x0, y0, x1, y1 = bom_table_rect(spec)
    page.draw_rect(_pt((x0, y0, x1, y1)), color=(0, 0, 0), width=1.4)
    for index in range(1, len(spec.lines) + 1):
        y = (y0 + index * ROW_H) * PAGE_H
        page.draw_line(
            pymupdf.Point(x0 * PAGE_W, y), pymupdf.Point(x1 * PAGE_W, y), color=(0, 0, 0), width=1.0
        )
    edges = _column_edges()
    for name, _ in COLUMNS[1:]:
        x = edges[name][0] * PAGE_W
        page.draw_line(
            pymupdf.Point(x, y0 * PAGE_H), pymupdf.Point(x, y1 * PAGE_H), color=(0, 0, 0), width=1.0
        )
    baseline = ROW_H * 0.62 * PAGE_H
    for name, _ in COLUMNS:
        _text(page, edges[name][0] * PAGE_W + 4, y0 * PAGE_H + baseline, name, 8)
    for index, line in enumerate(spec.lines):
        base_y = (y0 + (index + 1) * ROW_H) * PAGE_H + baseline
        values = {
            "FIND NO": line.find_no,
            "ITEM ID": line.item_id,
            "DESCRIPTION": line.description,
            "QTY": line.qty,
            "UNIT": line.unit,
            "NOTE": line.note,
        }
        for name, _ in COLUMNS:
            _text(page, edges[name][0] * PAGE_W + 4, base_y, values[name])


def _draw_title_block(page: pymupdf.Page, spec: BlueprintSpec) -> None:
    x0, y0, x1, y1 = title_block_rect()
    page.draw_rect(_pt((x0, y0, x1, y1)), color=(0, 0, 0), width=1.4)
    split = (x0 + (x1 - x0) * TB_LABEL_FRACTION) * PAGE_W
    page.draw_line(
        pymupdf.Point(split, y0 * PAGE_H),
        pymupdf.Point(split, y1 * PAGE_H),
        color=(0, 0, 0),
        width=1.0,
    )
    values = (spec.item_id, spec.revision, spec.name, spec.material)
    for index, (label, value) in enumerate(zip(TB_LABELS, values, strict=True)):
        top = (y0 + index * TB_ROW_H) * PAGE_H
        if index:
            page.draw_line(
                pymupdf.Point(x0 * PAGE_W, top),
                pymupdf.Point(x1 * PAGE_W, top),
                color=(0, 0, 0),
                width=1.0,
            )
        base = top + TB_ROW_H * 0.62 * PAGE_H
        _text(page, x0 * PAGE_W + 4, base, label, 8)
        _text(page, split + 4, base, value, 9)


def _apply_annotations(doc: pymupdf.Document, page: pymupdf.Page, spec: BlueprintSpec) -> None:
    for idx, note in enumerate(spec.annotations):
        rect = _pt(cell_rect(note.line_index, note.column))
        inner = pymupdf.Rect(rect.x0 + 2, rect.y0 + 2, rect.x1 - 2, rect.y1 - 2)
        cover = page.add_rect_annot(inner)
        cover.set_colors(stroke=(1, 1, 1), fill=(1, 1, 1))
        cover.set_border(width=0)
        cover.set_opacity(1.0)
        cover.set_info(content="cover", title="reviewer")
        cover.update()
        doc.xref_set_key(cover.xref, "NM", f"(opendatum-cover-{idx})")
        text = page.add_freetext_annot(
            inner,
            note.new_text,
            fontsize=11,
            fontname="helv",
            text_color=(1, 0, 0),
            fill_color=(1, 1, 1),
            align=1,
        )
        text.set_info(content=note.new_text, title="reviewer")
        text.update(text_color=(1, 0, 0), fill_color=(1, 1, 1))
        doc.xref_set_key(text.xref, "NM", f"(opendatum-freetext-{idx})")


def render_pdf(spec: BlueprintSpec) -> bytes:
    """Render one spec into deterministic PDF bytes."""
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.draw_rect(pymupdf.Rect(12, 12, PAGE_W - 12, PAGE_H - 12), color=(0, 0, 0), width=1.6)
    _draw_decor(page)
    _draw_table(page, spec)
    _draw_title_block(page, spec)
    _apply_annotations(doc, page, spec)
    doc.set_metadata(
        {
            "title": f"{spec.item_id} {spec.revision} (synthetic demo drawing)",
            "author": "OpenDatum clean-room generator",
            "producer": "OpenDatum",
            "creator": "OpenDatum",
            "creationDate": "",
            "modDate": "",
            "keywords": "",
            "subject": "",
        }
    )
    data: bytes = doc.tobytes(garbage=4, deflate=True, no_new_id=True)
    doc.close()
    return data


def build_sources_md() -> str:
    return (
        "# Demo Blueprints — Provenance & License Notice\n\n"
        "All PDFs in `examples/blueprints/` are **fully synthetic, sanitized** engineering "
        "drawings drawn programmatically with PyMuPDF under OpenDatum's Apache-2.0 license. "
        "They contain no third-party drawings, logos or customer data.\n\n"
        "## Files\n"
        "- `asm_arm_101_a1_clean.pdf`: clean assembly drawing of `ASM-ARM-101` rev `A.1`.\n"
        "- `asm_exo_100_a1_trap.pdf`: trap drawing of `ASM-EXO-100` rev `A.1` with planted "
        "landmines:\n"
        "  1. a white cover box + red-pen FreeText annotation changing `PRT-BRG-608ZZ` qty "
        "2 -> 4 on top of the base drawing (native text layer still says 2);\n"
        "  2. a right-overflowing description cell and a continuation line without `find_no`;\n"
        "  3. `find_no` 10 / 20 / 40 (30 missing);\n"
        "  4. the shared part `PRT-BRG-608ZZ` and the restricted node `ASM-SEC-FW`.\n\n"
        "Regenerate deterministically (byte-identical) via:\n\n"
        "```bash\n"
        "python scripts/generate_demo_blueprints.py\n"
        "```\n"
    )


def _write_if_changed(path: Path, data: bytes) -> bool:
    if path.exists():
        old_hash = hashlib.sha256(path.read_bytes()).digest()
        if old_hash == hashlib.sha256(data).digest():
            return False
    path.write_bytes(data)
    return True


def generate_all(output_dir: Path) -> dict[str, bool]:
    """Write all drawings; returns ``{filename: written}`` (False = already up to date)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, bool] = {}
    for build in ALL_SPECS:
        spec = build()
        results[spec.filename] = _write_if_changed(output_dir / spec.filename, render_pdf(spec))
    results["SOURCES.md"] = _write_if_changed(
        output_dir / "SOURCES.md", build_sources_md().encode("utf-8")
    )
    return results


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    output_dir = repo_root / "examples" / "blueprints"
    results = generate_all(output_dir)
    for name, written in sorted(results.items()):
        print(f"[{'WROTE' if written else 'OK   '}] {output_dir / name}")
    print(f"[OK] Synthetic blueprints ready in: {output_dir}")


if __name__ == "__main__":
    main()

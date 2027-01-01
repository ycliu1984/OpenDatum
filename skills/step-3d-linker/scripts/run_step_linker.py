"""Thin CLI wrapper delegating STEP-to-EBOM linking and 3D viewer export to opendatum.cad."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
import tempfile

from opendatum.cad import (
    get_default_converter,
    link_assembly_to_ebom,
    parse_step_file,
    render_3d_ecn_viewer_html,
)


def _parse_part_list(raw: str | None) -> list[str]:
    """Parse a comma-separated part list or an existing JSON/text file into part numbers."""
    if not raw:
        return []
    candidate = Path(raw)
    if candidate.is_file():
        text = candidate.read_text(encoding="utf-8")
        if candidate.suffix.lower() == ".json":
            loaded = json.loads(text)
            if isinstance(loaded, list):
                return [str(item).strip() for item in loaded if str(item).strip()]
        return [
            token.strip()
            for line in text.splitlines()
            for token in line.split(",")
            if token.strip()
        ]
    return [part.strip() for part in raw.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the step-3d-linker wrapper CLI."""
    parser = argparse.ArgumentParser(
        prog="run_step_linker",
        description="Link a STEP assembly to EBOM part numbers and optionally render a 3D ECN HTML viewer.",
    )
    parser.add_argument("--step", required=True, type=Path, help="Path to ASCII STEP (.step/.stp) file.")
    parser.add_argument(
        "--bom-parts",
        required=True,
        help="Comma-separated EBOM part numbers or path to a text/JSON part list file.",
    )
    parser.add_argument(
        "--impacted",
        default="",
        help="Optional comma-separated ECN-impacted part numbers.",
    )
    parser.add_argument(
        "--restricted",
        default="",
        help="Optional comma-separated ACL-restricted part numbers.",
    )
    parser.add_argument(
        "--out-html",
        type=Path,
        default=None,
        help="Optional output path for the self-contained 3D ECN Impact Viewer HTML report.",
    )
    parser.add_argument(
        "--title",
        default="OpenDatum 3D ECN Impact Viewer",
        help="Optional HTML report title.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Execute the STEP-to-EBOM linking pipeline and emit a JSON summary to stdout."""
    args = build_parser().parse_args(argv)

    bom_parts = _parse_part_list(args.bom_parts)
    impacted_parts = _parse_part_list(args.impacted)
    restricted_parts = _parse_part_list(args.restricted)

    html_path_str: str | None = None
    if args.out_html is not None:
        converter = get_default_converter()
        with tempfile.TemporaryDirectory(prefix="opendatum_cad_") as tmp_dir:
            tmp_glb = Path(tmp_dir) / f"{args.step.stem}.glb"
            tree = converter.convert_step_to_glb(args.step, tmp_glb)
            report = link_assembly_to_ebom(
                tree,
                bom_parts,
                impacted_part_numbers=impacted_parts or None,
                restricted_part_numbers=restricted_parts or None,
            )
            rendered_path = render_3d_ecn_viewer_html(
                tmp_glb,
                report,
                args.out_html,
                title=args.title,
            )
            html_path_str = str(rendered_path)
    else:
        tree = parse_step_file(args.step)
        report = link_assembly_to_ebom(
            tree,
            bom_parts,
            impacted_part_numbers=impacted_parts or None,
            restricted_part_numbers=restricted_parts or None,
        )

    output = {
        "step_path": str(args.step),
        "root_id": tree.root_id,
        "html_path": html_path_str,
        "link_report": asdict(report),
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

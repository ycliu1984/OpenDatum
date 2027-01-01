"""Thin CLI wrapper delegating EBOM-to-MBOM flatten, sync, routing, and reporting to opendatum.mbom."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from opendatum.mbom import (
    EBOMItem,
    MBOMItem,
    draft_routing_and_op_bom,
    flatten_ebom_to_mbom,
    render_mbom_sync_report_html,
    sync_ebom_to_mbom,
)


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ebom-to-mbom wrapper CLI."""
    parser = argparse.ArgumentParser(
        prog="run_mbom_sync",
        description=(
            "Flatten EBOM v1, attach manufacturing fixtures/tooling, draft routing, "
            "non-destructively re-sync with EBOM v2, and export JSON/HTML outputs."
        ),
    )
    parser.add_argument(
        "--demo-json",
        required=True,
        type=Path,
        help="Path to EBOM-to-MBOM JSON payload (e.g. examples/openexo/asm_exo_100_mbom_demo.json).",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=None,
        help="Optional output path to write the synced MBOMView and SyncDiffReport JSON.",
    )
    parser.add_argument(
        "--out-html",
        type=Path,
        default=None,
        help="Optional output path to write the 100% offline HTML sync and routing report.",
    )
    parser.add_argument(
        "--title",
        default="OpenDatum EBOM-to-MBOM Sync & Routing Report",
        help="Optional HTML report title.",
    )
    return parser


def _load_ebom_items(raw_items: list[dict[str, object]]) -> list[EBOMItem]:
    return [
        EBOMItem(
            part_number=str(item["part_number"]),
            name=str(item["name"]),
            parent_part_number=(
                str(item["parent_part_number"])
                if item.get("parent_part_number") is not None
                else None
            ),
            quantity=float(item.get("quantity", 1.0)),
            is_phantom=bool(item.get("is_phantom", False)),
            rev=str(item.get("rev", "A")),
            unit=str(item.get("unit", "EA")),
            make_or_buy=str(item.get("make_or_buy", "buy")),
        )
        for item in raw_items
    ]


def _load_mfg_items(raw_items: list[dict[str, object]]) -> list[MBOMItem]:
    return [
        MBOMItem(
            mbom_item_id=str(item["mbom_item_id"]),
            mfg_part_number=str(item["mfg_part_number"]),
            source_ebom_part_number=(
                str(item["source_ebom_part_number"])
                if item.get("source_ebom_part_number") is not None
                else None
            ),
            name=str(item["name"]),
            parent_mfg_part_number=(
                str(item["parent_mfg_part_number"])
                if item.get("parent_mfg_part_number") is not None
                else None
            ),
            quantity=float(item.get("quantity", 1.0)),
            origin=str(item.get("origin", "manufacturing")),
            item_category=str(item.get("item_category", "fixture")),
            operation_code=(
                str(item["operation_code"])
                if item.get("operation_code") is not None
                else None
            ),
            flattened_from=[str(p) for p in item.get("flattened_from", [])],
            locked_by_mfg=bool(item.get("locked_by_mfg", True)),
            notes=str(item.get("notes", "")),
            make_or_buy=str(item.get("make_or_buy", "buy")),
        )
        for item in raw_items
    ]


def main(argv: list[str] | None = None) -> int:
    """Execute flatten -> attach mfg -> route -> sync v2 -> refresh routing -> export."""
    args = build_parser().parse_args(argv)
    payload = json.loads(args.demo_json.read_text(encoding="utf-8"))

    root_part_number = str(payload["root_part_number"])
    view_name = str(payload.get("view_name", "MBOM-DEFAULT"))
    mfg_part_map: dict[str, str] = {
        str(k): str(v) for k, v in payload.get("mfg_part_map", {}).items()
    }
    ebom_v1 = _load_ebom_items(payload["ebom_v1"])
    mfg_items = _load_mfg_items(payload.get("manufacturing_items", []))

    v1_view, v1_flattened_phantoms = flatten_ebom_to_mbom(
        ebom_v1,
        root_part_number=root_part_number,
        view_name=view_name,
        mfg_part_map=mfg_part_map or None,
    )
    v1_view.items.extend(mfg_items)
    v1_routed = draft_routing_and_op_bom(v1_view)

    sync_diff = None
    if payload.get("ebom_v2"):
        ebom_v2 = _load_ebom_items(payload["ebom_v2"])
        synced_view, sync_diff = sync_ebom_to_mbom(
            v1_routed,
            ebom_v2,
            mfg_part_map=mfg_part_map or None,
        )
        final_view = draft_routing_and_op_bom(synced_view)
    else:
        final_view = v1_routed

    html_path_str: str | None = None
    if args.out_html is not None:
        rendered = render_mbom_sync_report_html(
            final_view,
            args.out_html,
            sync_diff=sync_diff,
            title=args.title,
        )
        html_path_str = str(rendered)

    result = {
        "demo_json": str(args.demo_json),
        "root_part_number": root_part_number,
        "view_name": view_name,
        "v1_flattened_phantoms": v1_flattened_phantoms,
        "out_html": html_path_str,
        "out_json": str(args.out_json) if args.out_json is not None else None,
        "mbom_view": asdict(final_view),
        "sync_diff": asdict(sync_diff) if sync_diff is not None else None,
    }

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

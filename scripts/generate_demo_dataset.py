#!/usr/bin/env python3
"""Generate clean-room, Apache-2.0 robotics PLM demo datasets for OpenDatum.

Produces deterministic, fully sanitized fixtures modeled on open-source robotics
topologies (SO-ARM100 desktop arm and modular wearable exoskeleton assemblies):

* ``items.json``           revision-independent Item identities (incl. ACL level)
* ``item_revisions.json``  ItemRevision records (``major_rev`` + ``minor_seq``, parent revision)
* ``bom_edges.csv``        *non-exact* BOM lines: parent revision -> child **item** (no child_rev)
* ``suppliers.json`` / ``ecn_history.json`` / ``SOURCES.md``
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

BOM_EDGE_FIELDS = [
    "parent_item_id",
    "parent_major_rev",
    "parent_minor_seq",
    "child_item_id",
    "find_no",
    "qty",
    "unit",
    "is_phantom",
]


def _fake_blueprint_sha256(seed: str) -> str:
    """Return a deterministic SHA-256 fingerprint representing a drawing PDF."""
    return hashlib.sha256(f"opendatum-demo-blueprint::{seed}".encode()).hexdigest()


def _item(
    item_id: str,
    name: str,
    category: str,
    supplier_id: str | None = None,
    acl_level: str = "public",
) -> dict[str, Any]:
    return {
        "item_id": item_id,
        "name": name,
        "category": category,
        "supplier_id": supplier_id,
        "acl_level": acl_level,
    }


def _rev(
    item_id: str,
    major_rev: str,
    minor_seq: int,
    lifecycle_state: str,
    description: str,
    unit_cost_usd: float,
    *,
    parent: tuple[str, int] | None = None,
    change_type: str | None = "DRAWING_CHANGE",
    change_reason: str | None = None,
    blueprint_sha256: str | None = None,
) -> dict[str, Any]:
    seed = f"{item_id}-{major_rev}.{minor_seq}"
    return {
        "item_id": item_id,
        "major_rev": major_rev,
        "minor_seq": minor_seq,
        "lifecycle_state": lifecycle_state,
        "parent_major_rev": parent[0] if parent else None,
        "parent_minor_seq": parent[1] if parent else None,
        "change_type": change_type if parent else None,
        "change_reason": change_reason,
        "description": description,
        "unit_cost_usd": unit_cost_usd,
        "blueprint_sha256": blueprint_sha256
        if blueprint_sha256 is not None
        else _fake_blueprint_sha256(seed),
    }


def build_items() -> list[dict[str, Any]]:
    """Build revision-independent item identities."""
    return [
        _item("ASM-ARM-101", "Open 6-DOF Desktop Robotic Arm", "top_assembly"),
        _item("ASM-EXO-100", "Modular Assistive Exoskeleton Unit", "top_assembly"),
        _item("ASM-ARM-BASE", "Arm Base Turret Sub-Assembly", "sub_assembly"),
        _item("ASM-ARM-JNT", "Rotary Actuator Joint Module", "sub_assembly"),
        _item("ASM-ARM-GRIP", "Parallel Two-Finger Gripper", "sub_assembly"),
        _item("ASM-EXO-HIP", "Exoskeleton Hip Actuator Module", "sub_assembly"),
        _item("ASM-EXO-KNEE", "Exoskeleton Knee Linkage Module", "sub_assembly"),
        _item("ASM-CTRL-BOX", "Unified Motor Controller Enclosure", "sub_assembly"),
        _item(
            "ASM-SEC-FW",
            "Restricted Torque-Control Sensor Pack",
            "sub_assembly",
            "SUP-004",
            "restricted",
        ),
        _item("PRT-LNK-UPPER", "CNC Aluminum Upper Arm Link 220mm", "machined", "SUP-001"),
        _item(
            "PRT-BRG-608ZZ", "608ZZ Deep Groove Ball Bearing 8x22x7mm", "cots_mechanical", "SUP-002"
        ),
        _item(
            "PRT-FST-M3X12", "ISO 4762 M3x12 Socket Head Cap Screw SS304", "fastener", "SUP-002"
        ),
        _item("PRT-SRV-BUS01", "Serial Bus Smart Servo Actuator 25kg-cm", "actuator", "SUP-003"),
        _item("PRT-MCU-CTRL", "ARM Cortex-M7 Motor Control PCBA", "electronics", "SUP-004"),
        _item("PRT-CBL-HARN", "Shielded CAN-Bus Wiring Harness 600mm", "harness", "SUP-001"),
        _item("PRT-STR-CARBON", "Carbon Fiber Thigh Strut Tube 340mm", "composite", "SUP-001"),
    ]


def build_item_revisions() -> list[dict[str, Any]]:
    """Build item revisions, including the intentional PLM edge cases."""
    # Edge case 3 (unchanged-drawing trap): B.1 re-uses the exact fingerprint of A.1.
    unchanged_link_hash = _fake_blueprint_sha256("PRT-LNK-UPPER-REV-A")

    return [
        # --- top assemblies (latest revisions are Frozen so the PIN flow can be demonstrated)
        _rev("ASM-ARM-101", "A", 1, "Tree Released", "Desktop arm initial release", 0.0),
        _rev(
            "ASM-ARM-101", "B", 1, "Frozen", "Desktop arm with unified controller", 0.0,
            parent=("A", 1), change_reason="Adopt shared controller enclosure",
        ),
        _rev("ASM-EXO-100", "A", 1, "Frozen", "Exoskeleton unit initial configuration", 0.0),
        # --- sub-assemblies
        _rev("ASM-ARM-BASE", "A", 1, "Frozen", "Base turret with dual bearings", 0.0),
        _rev("ASM-ARM-JNT", "A", 1, "Released", "Joint module with 4 flange fasteners", 0.0),
        _rev(
            "ASM-ARM-JNT", "B", 1, "Frozen", "Joint module with 6 flange fasteners", 0.24,
            parent=("A", 1), change_reason="ECN-2026-002 peak torque flange slip fix",
        ),
        _rev("ASM-ARM-GRIP", "A", 1, "In-Work", "Parallel gripper under development", 0.0),
        _rev("ASM-EXO-HIP", "A", 1, "Frozen", "Hip actuator module", 0.0),
        _rev("ASM-EXO-KNEE", "A", 1, "Frozen", "Knee linkage module", 0.0),
        _rev("ASM-CTRL-BOX", "A", 1, "Released", "Controller enclosure with legacy PCBA", 0.0),
        _rev(
            "ASM-CTRL-BOX", "B", 1, "Frozen", "Controller enclosure with CAN-FD PCBA", 0.0,
            parent=("A", 1), change_reason="ECN-2026-001 cascaded PCBA upgrade",
        ),
        # Edge case 4 (ACL ghost node): the item ASM-SEC-FW is marked restricted.
        _rev("ASM-SEC-FW", "A", 1, "Frozen", "Restricted torque-control sensor pack", 145.0),
        # --- parts
        _rev(
            "PRT-LNK-UPPER", "A", 1, "Frozen", "Upper arm link, rev A drawing", 24.5,
            blueprint_sha256=unchanged_link_hash,
        ),
        _rev(
            "PRT-LNK-UPPER", "B", 1, "In-Work", "Upper arm link (unchanged drawing trap)", 24.5,
            parent=("A", 1), change_reason="Re-issue without drawing update",
            blueprint_sha256=unchanged_link_hash,
        ),
        _rev("PRT-BRG-608ZZ", "A", 1, "Frozen", "608ZZ bearing", 1.85),
        _rev("PRT-FST-M3X12", "A", 1, "Released", "M3x12 socket head cap screw", 0.12),
        _rev("PRT-SRV-BUS01", "A", 1, "Frozen", "Serial bus smart servo", 38.0),
        _rev("PRT-MCU-CTRL", "A", 1, "Released", "Motor control PCBA before CAN-FD fix", 41.5),
        _rev(
            "PRT-MCU-CTRL", "B", 1, "Frozen", "Motor control PCBA with CAN-FD EMI fix", 46.0,
            parent=("A", 1), change_reason="ECN-2026-001 radiated emission fix",
        ),
        _rev("PRT-CBL-HARN", "A", 1, "Frozen", "Shielded CAN-bus harness", 9.4),
        _rev("PRT-STR-CARBON", "A", 1, "Frozen", "Carbon fiber thigh strut", 31.0),
    ]


def _edge(
    parent: str, major: str, minor: int, child: str, find_no: int, qty: int
) -> dict[str, Any]:
    return {
        "parent_item_id": parent,
        "parent_major_rev": major,
        "parent_minor_seq": minor,
        "child_item_id": child,
        "find_no": find_no,
        "qty": qty,
        "unit": "EA",
        "is_phantom": "false",
    }


def build_bom_edges() -> list[dict[str, Any]]:
    """Build non-exact BOM lines (parent revision -> child item; child revision floats)."""
    return [
        _edge("ASM-ARM-101", "B", 1, "ASM-ARM-BASE", 10, 1),
        _edge("ASM-ARM-101", "B", 1, "ASM-ARM-JNT", 20, 3),
        _edge("ASM-ARM-101", "B", 1, "PRT-LNK-UPPER", 30, 2),
        _edge("ASM-ARM-101", "B", 1, "ASM-ARM-GRIP", 40, 1),
        _edge("ASM-ARM-101", "B", 1, "ASM-CTRL-BOX", 50, 1),
        _edge("ASM-EXO-100", "A", 1, "ASM-EXO-HIP", 10, 2),
        _edge("ASM-EXO-100", "A", 1, "ASM-EXO-KNEE", 20, 2),
        _edge("ASM-EXO-100", "A", 1, "PRT-STR-CARBON", 30, 2),
        _edge("ASM-EXO-100", "A", 1, "ASM-CTRL-BOX", 40, 1),
        _edge("ASM-EXO-100", "A", 1, "ASM-SEC-FW", 50, 1),
        _edge("ASM-ARM-BASE", "A", 1, "PRT-BRG-608ZZ", 10, 2),
        _edge("ASM-ARM-BASE", "A", 1, "PRT-FST-M3X12", 20, 8),
        _edge("ASM-ARM-JNT", "B", 1, "PRT-SRV-BUS01", 10, 1),
        _edge("ASM-ARM-JNT", "B", 1, "PRT-BRG-608ZZ", 20, 2),
        _edge("ASM-ARM-JNT", "B", 1, "PRT-FST-M3X12", 30, 6),
        _edge("ASM-ARM-GRIP", "A", 1, "PRT-SRV-BUS01", 10, 1),
        _edge("ASM-ARM-GRIP", "A", 1, "PRT-FST-M3X12", 20, 4),
        _edge("ASM-EXO-HIP", "A", 1, "PRT-BRG-608ZZ", 10, 2),
        _edge("ASM-EXO-HIP", "A", 1, "PRT-FST-M3X12", 20, 6),
        _edge("ASM-EXO-KNEE", "A", 1, "PRT-BRG-608ZZ", 10, 2),
        _edge("ASM-EXO-KNEE", "A", 1, "PRT-CBL-HARN", 20, 1),
        _edge("ASM-CTRL-BOX", "B", 1, "PRT-MCU-CTRL", 10, 1),
        _edge("ASM-CTRL-BOX", "B", 1, "PRT-CBL-HARN", 20, 2),
        _edge("ASM-CTRL-BOX", "B", 1, "PRT-FST-M3X12", 30, 4),
    ]


def build_suppliers() -> list[dict[str, Any]]:
    """Build synthetic supplier records for cost and lead-time impact tests."""
    return [
        {
            "supplier_id": "SUP-001",
            "name": "Apex Precision Machining Co.",
            "region": "TW",
            "lead_time_days": 14,
            "moq": 10,
            "risk_tier": "low",
            "is_single_source": False,
        },
        {
            "supplier_id": "SUP-002",
            "name": "Nordic Standard Fasteners & Bearings AB",
            "region": "EU",
            "lead_time_days": 7,
            "moq": 100,
            "risk_tier": "low",
            "is_single_source": False,
        },
        {
            "supplier_id": "SUP-003",
            "name": "Kuroda Motion Dynamics KK",
            "region": "JP",
            "lead_time_days": 42,
            "moq": 25,
            "risk_tier": "high",
            "is_single_source": True,
        },
        {
            "supplier_id": "SUP-004",
            "name": "Cascade Embedded Systems Inc.",
            "region": "US",
            "lead_time_days": 28,
            "moq": 20,
            "risk_tier": "medium",
            "is_single_source": True,
        },
    ]


def build_ecn_history() -> list[dict[str, Any]]:
    """Build synthetic historical ECN records for GraphRAG impact reasoning."""
    return [
        {
            "ecn_id": "ECN-2026-001",
            "date": "2026-04-12",
            "title": "Upgrade MCU Control PCBA to Rev B for CAN-FD EMI Compliance",
            "target_item_id": "PRT-MCU-CTRL",
            "from_rev": "A.1",
            "to_rev": "B.1",
            "status": "Implemented",
            "reason": "Failed radiated emission margin at 120MHz during joint load testing.",
            "unit_cost_delta_usd": 4.5,
            "impact_chain": ["PRT-MCU-CTRL", "ASM-CTRL-BOX", "ASM-ARM-101", "ASM-EXO-100"],
            "affected_top_assemblies": ["ASM-ARM-101", "ASM-EXO-100"],
            "disposition": "Use-as-is for prototype; mandatory cut-in for production lots.",
        },
        {
            "ecn_id": "ECN-2026-002",
            "date": "2026-07-03",
            "title": "Increase Rotary Joint Fastener Count from 4 to 6 for Peak Torque",
            "target_item_id": "ASM-ARM-JNT",
            "from_rev": "A.1",
            "to_rev": "B.1",
            "status": "Implemented",
            "reason": "Prevent flange slip under 2.5x emergency stop deceleration.",
            "unit_cost_delta_usd": 0.24,
            "impact_chain": ["ASM-ARM-JNT", "ASM-ARM-101"],
            "affected_top_assemblies": ["ASM-ARM-101"],
            "disposition": "Rework existing stock with upgraded flange plate.",
        },
        {
            "ecn_id": "ECN-2026-003",
            "date": "2026-10-19",
            "title": "Evaluate Dual-Source Alternative for 608ZZ Bearing",
            "target_item_id": "PRT-BRG-608ZZ",
            "from_rev": "A.1",
            "to_rev": "A.2",
            "status": "Open",
            "reason": "High Where-Used blast radius across 4 sub-assemblies in 2 product lines.",
            "unit_cost_delta_usd": -0.15,
            "impact_chain": [
                "PRT-BRG-608ZZ",
                "ASM-ARM-BASE",
                "ASM-ARM-JNT",
                "ASM-EXO-HIP",
                "ASM-EXO-KNEE",
                "ASM-ARM-101",
                "ASM-EXO-100",
            ],
            "affected_top_assemblies": ["ASM-ARM-101", "ASM-EXO-100"],
            "disposition": "Pending endurance validation before approval.",
        },
    ]


def build_sources_md() -> str:
    """Return provenance and license compliance documentation for demo datasets."""
    return (
        "# Demo Robotics Datasets — Provenance & License Notice\n\n"
        "All files in `examples/datasets/` are **clean-room, deterministic synthetic fixtures** "
        "released under OpenDatum's Apache-2.0 license for reproducible PLM, GraphRAG, and "
        "ECN impact testing.\n\n"
        "## Files\n"
        "- `items.json`: revision-independent Item identities (`acl_level` lives on the Item).\n"
        "- `item_revisions.json`: ItemRevision records labelled `<major_rev>.<minor_seq>` "
        "(e.g. `A.1`, `B.1`) with `lifecycle_state` and the parent revision pointer.\n"
        "- `bom_edges.csv`: **non-exact** BOM lines "
        "(`parent_item_id,parent_major_rev,parent_minor_seq,child_item_id,find_no,qty,unit,"
        "is_phantom`). A parent *revision* references a child *item*; the child revision "
        "floats and is resolved by `LATEST_WORKING` or `LATEST_FROZEN`.\n"
        "- `suppliers.json`, `ecn_history.json`: master data and historical change notices.\n\n"
        "## Architectural Inspiration & Upstream License Hygiene\n"
        "- **SO-ARM100 / SO-101** (`TheRobotStudio/SO-ARM100`, Apache-2.0): Desktop 6-DOF "
        "robotic arm mechanical & actuator BOM topology.\n"
        "- **OpenExo** (`naubiomech/OpenExo`, Hardware CERN-OHL-P v2.0): Modular assistive "
        "exoskeleton mechatronic sub-assembly structure.\n"
        "- **Sixi 2** (`MarginallyClever/sixi-2`, GPL-2.0): Referenced conceptually only; "
        "zero GPL-2.0 files are copied or bundled into this Apache-2.0 repository.\n\n"
        "## Built-in Verification Edge Cases\n"
        "1. **Shared Parts (`where_used_count > 1`)**: `ASM-CTRL-BOX` (used by `ASM-ARM-101` "
        "and `ASM-EXO-100`) and `PRT-BRG-608ZZ` (used by `ASM-ARM-BASE`, `ASM-ARM-JNT`, "
        "`ASM-EXO-HIP`, `ASM-EXO-KNEE`); also `PRT-FST-M3X12` and `PRT-SRV-BUS01`.\n"
        "2. **Multi-Hop ECN Blast Radius**: `PRT-MCU-CTRL` -> `ASM-CTRL-BOX` -> "
        "`ASM-ARM-101` & `ASM-EXO-100`.\n"
        "3. **Unchanged Blueprint Fingerprint Trap**: `PRT-LNK-UPPER` A.1 (Frozen) and B.1 "
        "(In-Work, parent A.1) share an identical `blueprint_sha256`.\n"
        "4. **ACL Ghost Node Fixture**: `ASM-SEC-FW` is marked `acl_level: restricted`.\n\n"
        "Regenerate deterministically via:\n\n"
        "```bash\n"
        "python scripts/generate_demo_dataset.py\n"
        "```\n"
    )


def _write_json(path: Path, payload: list[dict[str, Any]]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def generate_all(output_dir: Path) -> None:
    """Write all deterministic demo dataset files with UTF-8 (no BOM) and LF."""
    output_dir.mkdir(parents=True, exist_ok=True)

    legacy_parts = output_dir / "parts.json"
    if legacy_parts.exists():
        legacy_parts.unlink()

    _write_json(output_dir / "items.json", build_items())
    _write_json(output_dir / "item_revisions.json", build_item_revisions())
    _write_json(output_dir / "suppliers.json", build_suppliers())
    _write_json(output_dir / "ecn_history.json", build_ecn_history())
    (output_dir / "SOURCES.md").write_text(build_sources_md(), encoding="utf-8", newline="\n")

    with (output_dir / "bom_edges.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=BOM_EDGE_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(build_bom_edges())


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    output_dir = repo_root / "examples" / "datasets"
    generate_all(output_dir)
    print(f"[OK] Generated clean-room robotics datasets in: {output_dir}")


if __name__ == "__main__":
    main()

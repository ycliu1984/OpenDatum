#!/usr/bin/env python3
"""Generate clean-room, Apache-2.0 robotics PLM demo datasets for OpenDatum.

Produces deterministic, fully sanitized multi-level BOMs, supplier master data,
and historical ECN records modeled on open-source robotics topologies
(SO-ARM100 desktop arm and modular wearable exoskeleton assemblies).
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any


def _fake_blueprint_sha256(seed: str) -> str:
    """Return a deterministic SHA-256 fingerprint representing a drawing PDF."""
    return hashlib.sha256(f"opendatum-demo-blueprint::{seed}".encode()).hexdigest()


def build_parts() -> list[dict[str, Any]]:
    """Build master part-revision records with intentional PLM test edge cases."""
    unchanged_link_hash = _fake_blueprint_sha256("PRT-LNK-UPPER-REV-A")

    return [
        {
            "part_id": "ASM-ARM-101",
            "revision": "B",
            "name": "Open 6-DOF Desktop Robotic Arm",
            "category": "top_assembly",
            "lifecycle_state": "Tree Released",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-ARM-101-B"),
        },
        {
            "part_id": "ASM-EXO-100",
            "revision": "A",
            "name": "Modular Assistive Exoskeleton Unit",
            "category": "top_assembly",
            "lifecycle_state": "Tree Released",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-EXO-100-A"),
        },
        {
            "part_id": "ASM-ARM-BASE",
            "revision": "A",
            "name": "Arm Base Turret Sub-Assembly",
            "category": "sub_assembly",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-ARM-BASE-A"),
        },
        {
            "part_id": "ASM-ARM-JNT",
            "revision": "B",
            "name": "Rotary Actuator Joint Module",
            "category": "sub_assembly",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-ARM-JNT-B"),
        },
        {
            "part_id": "ASM-ARM-GRIP",
            "revision": "A",
            "name": "Parallel Two-Finger Gripper",
            "category": "sub_assembly",
            "lifecycle_state": "In-Work",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-ARM-GRIP-A"),
        },
        {
            "part_id": "ASM-EXO-HIP",
            "revision": "A",
            "name": "Exoskeleton Hip Actuator Module",
            "category": "sub_assembly",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-EXO-HIP-A"),
        },
        {
            "part_id": "ASM-EXO-KNEE",
            "revision": "A",
            "name": "Exoskeleton Knee Linkage Module",
            "category": "sub_assembly",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-EXO-KNEE-A"),
        },
        {
            "part_id": "ASM-CTRL-BOX",
            "revision": "B",
            "name": "Unified Motor Controller Enclosure",
            "category": "sub_assembly",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 0.0,
            "supplier_id": None,
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-CTRL-BOX-B"),
        },
        {
            "part_id": "ASM-SEC-FW",
            "revision": "A",
            "name": "Restricted Torque-Control Sensor Pack",
            "category": "sub_assembly",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 145.0,
            "supplier_id": "SUP-004",
            "acl_level": "restricted",
            "blueprint_sha256": _fake_blueprint_sha256("ASM-SEC-FW-A"),
        },
        {
            "part_id": "PRT-LNK-UPPER",
            "revision": "A",
            "name": "CNC Aluminum Upper Arm Link 220mm",
            "category": "machined",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 24.5,
            "supplier_id": "SUP-001",
            "acl_level": "public",
            "blueprint_sha256": unchanged_link_hash,
        },
        {
            "part_id": "PRT-LNK-UPPER",
            "revision": "B",
            "name": "CNC Aluminum Upper Arm Link 220mm (Unchanged Drawing Trap)",
            "category": "machined",
            "lifecycle_state": "In-Work",
            "unit_cost_usd": 24.5,
            "supplier_id": "SUP-001",
            "acl_level": "public",
            "blueprint_sha256": unchanged_link_hash,
        },
        {
            "part_id": "PRT-BRG-608ZZ",
            "revision": "A",
            "name": "608ZZ Deep Groove Ball Bearing 8x22x7mm",
            "category": "cots_mechanical",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 1.85,
            "supplier_id": "SUP-002",
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("PRT-BRG-608ZZ-A"),
        },
        {
            "part_id": "PRT-FST-M3X12",
            "revision": "A",
            "name": "ISO 4762 M3x12 Socket Head Cap Screw SS304",
            "category": "fastener",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 0.12,
            "supplier_id": "SUP-002",
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("PRT-FST-M3X12-A"),
        },
        {
            "part_id": "PRT-SRV-BUS01",
            "revision": "A",
            "name": "Serial Bus Smart Servo Actuator 25kg-cm",
            "category": "actuator",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 38.0,
            "supplier_id": "SUP-003",
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("PRT-SRV-BUS01-A"),
        },
        {
            "part_id": "PRT-MCU-CTRL",
            "revision": "B",
            "name": "ARM Cortex-M7 Motor Control PCBA",
            "category": "electronics",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 46.0,
            "supplier_id": "SUP-004",
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("PRT-MCU-CTRL-B"),
        },
        {
            "part_id": "PRT-CBL-HARN",
            "revision": "A",
            "name": "Shielded CAN-Bus Wiring Harness 600mm",
            "category": "harness",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 9.4,
            "supplier_id": "SUP-001",
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("PRT-CBL-HARN-A"),
        },
        {
            "part_id": "PRT-STR-CARBON",
            "revision": "A",
            "name": "Carbon Fiber Thigh Strut Tube 340mm",
            "category": "composite",
            "lifecycle_state": "Frozen",
            "unit_cost_usd": 31.0,
            "supplier_id": "SUP-001",
            "acl_level": "public",
            "blueprint_sha256": _fake_blueprint_sha256("PRT-STR-CARBON-A"),
        },
    ]


def build_bom_edges() -> list[dict[str, Any]]:
    """Build multi-level parent->child BOM edges across both robot products."""
    return [
        {
            "parent_part_id": "ASM-ARM-101", "parent_rev": "B",
            "child_part_id": "ASM-ARM-BASE", "child_rev": "A",
            "find_no": 10, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-101", "parent_rev": "B",
            "child_part_id": "ASM-ARM-JNT", "child_rev": "B",
            "find_no": 20, "qty": 3, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-101", "parent_rev": "B",
            "child_part_id": "PRT-LNK-UPPER", "child_rev": "A",
            "find_no": 30, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-101", "parent_rev": "B",
            "child_part_id": "ASM-ARM-GRIP", "child_rev": "A",
            "find_no": 40, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-101", "parent_rev": "B",
            "child_part_id": "ASM-CTRL-BOX", "child_rev": "B",
            "find_no": 50, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-100", "parent_rev": "A",
            "child_part_id": "ASM-EXO-HIP", "child_rev": "A",
            "find_no": 10, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-100", "parent_rev": "A",
            "child_part_id": "ASM-EXO-KNEE", "child_rev": "A",
            "find_no": 20, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-100", "parent_rev": "A",
            "child_part_id": "PRT-STR-CARBON", "child_rev": "A",
            "find_no": 30, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-100", "parent_rev": "A",
            "child_part_id": "ASM-CTRL-BOX", "child_rev": "B",
            "find_no": 40, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-100", "parent_rev": "A",
            "child_part_id": "ASM-SEC-FW", "child_rev": "A",
            "find_no": 50, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-BASE", "parent_rev": "A",
            "child_part_id": "PRT-BRG-608ZZ", "child_rev": "A",
            "find_no": 10, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-BASE", "parent_rev": "A",
            "child_part_id": "PRT-FST-M3X12", "child_rev": "A",
            "find_no": 20, "qty": 8, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-JNT", "parent_rev": "B",
            "child_part_id": "PRT-SRV-BUS01", "child_rev": "A",
            "find_no": 10, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-JNT", "parent_rev": "B",
            "child_part_id": "PRT-BRG-608ZZ", "child_rev": "A",
            "find_no": 20, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-JNT", "parent_rev": "B",
            "child_part_id": "PRT-FST-M3X12", "child_rev": "A",
            "find_no": 30, "qty": 6, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-GRIP", "parent_rev": "A",
            "child_part_id": "PRT-SRV-BUS01", "child_rev": "A",
            "find_no": 10, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-ARM-GRIP", "parent_rev": "A",
            "child_part_id": "PRT-FST-M3X12", "child_rev": "A",
            "find_no": 20, "qty": 4, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-HIP", "parent_rev": "A",
            "child_part_id": "PRT-BRG-608ZZ", "child_rev": "A",
            "find_no": 10, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-HIP", "parent_rev": "A",
            "child_part_id": "PRT-FST-M3X12", "child_rev": "A",
            "find_no": 20, "qty": 6, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-KNEE", "parent_rev": "A",
            "child_part_id": "PRT-BRG-608ZZ", "child_rev": "A",
            "find_no": 10, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-EXO-KNEE", "parent_rev": "A",
            "child_part_id": "PRT-CBL-HARN", "child_rev": "A",
            "find_no": 20, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-CTRL-BOX", "parent_rev": "B",
            "child_part_id": "PRT-MCU-CTRL", "child_rev": "B",
            "find_no": 10, "qty": 1, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-CTRL-BOX", "parent_rev": "B",
            "child_part_id": "PRT-CBL-HARN", "child_rev": "A",
            "find_no": 20, "qty": 2, "unit": "EA", "is_phantom": False,
        },
        {
            "parent_part_id": "ASM-CTRL-BOX", "parent_rev": "B",
            "child_part_id": "PRT-FST-M3X12", "child_rev": "A",
            "find_no": 30, "qty": 4, "unit": "EA", "is_phantom": False,
        },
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
            "target_part_id": "PRT-MCU-CTRL",
            "from_rev": "A",
            "to_rev": "B",
            "status": "Implemented",
            "reason": "Failed radiated emission margin at 120MHz during joint load testing.",
            "unit_cost_delta_usd": 4.5,
            "affected_top_assemblies": ["ASM-ARM-101", "ASM-EXO-100"],
            "disposition": "Use-as-is for prototype; mandatory cut-in for production lots.",
        },
        {
            "ecn_id": "ECN-2026-002",
            "date": "2026-07-03",
            "title": "Increase Rotary Joint Fastener Count from 4 to 6 for Peak Torque",
            "target_part_id": "ASM-ARM-JNT",
            "from_rev": "A",
            "to_rev": "B",
            "status": "Implemented",
            "reason": "Prevent flange slip under 2.5x emergency stop deceleration.",
            "unit_cost_delta_usd": 0.24,
            "affected_top_assemblies": ["ASM-ARM-101"],
            "disposition": "Rework existing stock with upgraded flange plate.",
        },
        {
            "ecn_id": "ECN-2026-003",
            "date": "2026-10-19",
            "title": "Evaluate Dual-Source Alternative for 608ZZ Bearing",
            "target_part_id": "PRT-BRG-608ZZ",
            "from_rev": "A",
            "to_rev": "A",
            "status": "Open",
            "reason": "High Where-Used blast radius across 4 sub-assemblies in 2 product lines.",
            "unit_cost_delta_usd": -0.15,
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
        "## Architectural Inspiration & Upstream License Hygiene\n"
        "- **SO-ARM100 / SO-101** (`TheRobotStudio/SO-ARM100`, Apache-2.0): Desktop 6-DOF "
        "robotic arm mechanical & actuator BOM topology.\n"
        "- **OpenExo** (`naubiomech/OpenExo`, Hardware CERN-OHL-P v2.0): Modular assistive "
        "exoskeleton mechatronic sub-assembly structure.\n"
        "- **Sixi 2** (`MarginallyClever/sixi-2`, GPL-2.0): Referenced conceptually only; "
        "zero GPL-2.0 files are copied or bundled into this Apache-2.0 repository.\n\n"
        "## Built-in Verification Edge Cases\n"
        "1. **Shared Parts (`where_used_count > 1`)**: `ASM-CTRL-BOX`, `PRT-BRG-608ZZ`, "
        "`PRT-FST-M3X12`, and `PRT-SRV-BUS01`.\n"
        "2. **Multi-Hop ECN Blast Radius**: `PRT-MCU-CTRL` -> `ASM-CTRL-BOX` -> "
        "`ASM-ARM-101` & `ASM-EXO-100`.\n"
        "3. **Unchanged Blueprint Fingerprint Trap**: `PRT-LNK-UPPER` Rev A & Rev B share "
        "an identical `blueprint_sha256`.\n"
        "4. **ACL Ghost Node Fixture**: `ASM-SEC-FW` is marked `acl_level: restricted`.\n\n"
        "Regenerate deterministically via:\n\n"
        "```bash\n"
        "python scripts/generate_demo_dataset.py\n"
        "```\n"
    )


def generate_all(output_dir: Path) -> None:
    """Write all deterministic demo dataset files with UTF-8 (no BOM) and LF."""
    output_dir.mkdir(parents=True, exist_ok=True)

    parts = build_parts()
    edges = build_bom_edges()
    suppliers = build_suppliers()
    ecns = build_ecn_history()

    (output_dir / "parts.json").write_text(
        json.dumps(parts, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output_dir / "suppliers.json").write_text(
        json.dumps(suppliers, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output_dir / "ecn_history.json").write_text(
        json.dumps(ecns, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (output_dir / "SOURCES.md").write_text(
        build_sources_md(),
        encoding="utf-8",
        newline="\n",
    )

    fieldnames = [
        "parent_part_id",
        "parent_rev",
        "child_part_id",
        "child_rev",
        "find_no",
        "qty",
        "unit",
        "is_phantom",
    ]
    with (output_dir / "bom_edges.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(edges)


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    output_dir = repo_root / "examples" / "datasets"
    generate_all(output_dir)
    print(f"[OK] Generated clean-room robotics datasets in: {output_dir}")


if __name__ == "__main__":
    main()

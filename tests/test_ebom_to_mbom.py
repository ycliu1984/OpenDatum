"""Unit tests for EBOM-to-MBOM phantom flattening, non-destructive sync, and routing drafting."""

from __future__ import annotations

import pytest

from opendatum.mbom import (
    EBOMItem,
    MBOMItem,
    draft_routing_and_op_bom,
    flatten_ebom_to_mbom,
    sync_ebom_to_mbom,
)


def _sample_ebom_with_nested_phantoms() -> list[EBOMItem]:
    return [
        EBOMItem(
            part_number="ASM-EXO-100",
            name="OpenExo Lower-Body Exoskeleton",
            parent_part_number=None,
            quantity=1.0,
            make_or_buy="make",
        ),
        EBOMItem(
            part_number="PH-LEG-KIT",
            name="Phantom Leg Hardware Kit",
            parent_part_number="ASM-EXO-100",
            quantity=2.0,
            is_phantom=True,
        ),
        EBOMItem(
            part_number="PH-FASTENER-PACK",
            name="Nested Phantom Fastener Pack",
            parent_part_number="PH-LEG-KIT",
            quantity=3.0,
            is_phantom=True,
        ),
        EBOMItem(
            part_number="PRT-FST-M3X12",
            name="M3x12 Socket Head Cap Screw",
            parent_part_number="PH-FASTENER-PACK",
            quantity=1.0,
            make_or_buy="buy",
        ),
        EBOMItem(
            part_number="PRT-STR-CARBON",
            name="Carbon Fiber Leg Strut",
            parent_part_number="PH-LEG-KIT",
            quantity=1.0,
            make_or_buy="make",
        ),
        EBOMItem(
            part_number="ASM-EXO-HIP",
            name="Hip Actuator Subassembly",
            parent_part_number="ASM-EXO-100",
            quantity=2.0,
            make_or_buy="make",
        ),
        EBOMItem(
            part_number="PRT-BRG-608ZZ",
            name="608ZZ Ball Bearing",
            parent_part_number="ASM-EXO-HIP",
            quantity=2.0,
            make_or_buy="buy",
        ),
    ]


def test_single_and_nested_phantom_flattening() -> None:
    ebom = _sample_ebom_with_nested_phantoms()
    mbom_view, flattened_phantoms = flatten_ebom_to_mbom(ebom, root_part_number="ASM-EXO-100")

    assert flattened_phantoms == ["PH-LEG-KIT", "PH-FASTENER-PACK"]
    by_pn = {item.mfg_part_number: item for item in mbom_view.items}

    # Phantom assemblies must not appear in the flattened MBOM
    assert "PH-LEG-KIT" not in by_pn
    assert "PH-FASTENER-PACK" not in by_pn

    # Single phantom: 2.0 * 1.0 = 2.0, re-attached to ASM-EXO-100
    strut = by_pn["PRT-STR-CARBON"]
    assert strut.parent_mfg_part_number == "ASM-EXO-100"
    assert strut.quantity == 2.0
    assert strut.flattened_from == ["PH-LEG-KIT"]

    # Nested phantom chain: 2.0 * 3.0 * 1.0 = 6.0, re-attached to ASM-EXO-100
    screw = by_pn["PRT-FST-M3X12"]
    assert screw.parent_mfg_part_number == "ASM-EXO-100"
    assert screw.quantity == 6.0
    assert screw.flattened_from == ["PH-LEG-KIT", "PH-FASTENER-PACK"]

    # Non-phantom subassembly retains its own child without phantom history
    bearing = by_pn["PRT-BRG-608ZZ"]
    assert bearing.parent_mfg_part_number == "ASM-EXO-HIP"
    assert bearing.quantity == 2.0
    assert bearing.flattened_from == []


def test_cycle_detection_raises_value_error() -> None:
    cyclic_ebom = [
        EBOMItem(part_number="ASM-ROOT", name="Root", parent_part_number=None),
        EBOMItem(part_number="PH-A", name="Phantom A", parent_part_number="ASM-ROOT", is_phantom=True),
        EBOMItem(part_number="PH-B", name="Phantom B", parent_part_number="PH-A", is_phantom=True),
        EBOMItem(part_number="PH-A", name="Phantom A Cycle", parent_part_number="PH-B", is_phantom=True),
    ]

    with pytest.raises(ValueError, match="Cycle detected"):
        flatten_ebom_to_mbom(cyclic_ebom, root_part_number="ASM-ROOT")


def test_multi_view_and_mfg_part_map() -> None:
    ebom = _sample_ebom_with_nested_phantoms()
    plant_b_map = {
        "ASM-EXO-HIP": "MFG-TW-HIP-01",
        "PRT-STR-CARBON": "MFG-TW-CARBON-01",
    }

    view_a, _ = flatten_ebom_to_mbom(ebom, "ASM-EXO-100", view_name="MBOM-PLANT-A")
    view_b, _ = flatten_ebom_to_mbom(
        ebom,
        "ASM-EXO-100",
        view_name="MBOM-PLANT-B",
        mfg_part_map=plant_b_map,
    )

    assert view_a.view_id != view_b.view_id
    assert view_a.mfg_view_name == "MBOM-PLANT-A"
    assert view_b.mfg_view_name == "MBOM-PLANT-B"

    by_mfg_b = {item.mfg_part_number: item for item in view_b.items}
    assert "MFG-TW-CARBON-01" in by_mfg_b
    assert by_mfg_b["MFG-TW-CARBON-01"].source_ebom_part_number == "PRT-STR-CARBON"
    assert by_mfg_b["MFG-TW-HIP-01"].source_ebom_part_number == "ASM-EXO-HIP"
    # Child of mapped subassembly must point to mapped parent_mfg_part_number
    assert by_mfg_b["PRT-BRG-608ZZ"].parent_mfg_part_number == "MFG-TW-HIP-01"


def test_non_destructive_ebom_to_mbom_sync() -> None:
    initial_ebom = _sample_ebom_with_nested_phantoms()
    base_mbom, _ = flatten_ebom_to_mbom(
        initial_ebom,
        root_part_number="ASM-EXO-100",
        mfg_part_map={"PRT-STR-CARBON": "MFG-STR-CUSTOM"},
    )

    # Manufacturing engineering adds custom operation codes, notes, and shop-floor fixtures/consumables
    for item in base_mbom.items:
        if item.mfg_part_number == "MFG-STR-CUSTOM":
            item.operation_code = "OP15"
            item.notes = "Autoclave cure required"
        if item.mfg_part_number == "PRT-BRG-608ZZ":
            item.operation_code = "OP20"

    fixture = MBOMItem(
        mbom_item_id="MFG:FIX-HIP-JIG",
        mfg_part_number="FIX-HIP-JIG-01",
        source_ebom_part_number=None,
        name="Hip Alignment Fixture",
        parent_mfg_part_number="ASM-EXO-HIP",
        quantity=1.0,
        origin="manufacturing",
        item_category="fixture",
        operation_code="OP20",
        locked_by_mfg=True,
        notes="Calibrate before shift",
    )
    consumable = MBOMItem(
        mbom_item_id="MFG:CON-LOCTITE",
        mfg_part_number="CON-LOCTITE-243",
        source_ebom_part_number=None,
        name="Threadlocker Blue 243",
        parent_mfg_part_number="ASM-EXO-100",
        quantity=0.05,
        origin="manufacturing",
        item_category="consumable",
        operation_code="OP30",
        locked_by_mfg=True,
        notes="Apply 1 drop per M3 screw",
    )
    base_mbom.items.extend([fixture, consumable])

    # Draft initial routing so operations explicitly reference PRT-BRG-608ZZ (which will be removed)
    routed_mbom = draft_routing_and_op_bom(base_mbom)

    # Updated EBOM: update PRT-STR-CARBON qty (1 -> 2, so 2*2=4), remove PRT-BRG-608ZZ, add PRT-MCU-CTRL
    updated_ebom = [
        item for item in initial_ebom if item.part_number != "PRT-BRG-608ZZ"
    ]
    for idx, item in enumerate(updated_ebom):
        if item.part_number == "PRT-STR-CARBON":
            updated_ebom[idx] = EBOMItem(
                part_number="PRT-STR-CARBON",
                name="Carbon Fiber Leg Strut Rev B",
                parent_part_number="PH-LEG-KIT",
                quantity=2.0,
                rev="B",
                make_or_buy="make",
            )
    updated_ebom.append(
        EBOMItem(
            part_number="PRT-MCU-CTRL",
            name="Main Control PCB",
            parent_part_number="ASM-EXO-100",
            quantity=1.0,
            make_or_buy="buy",
        )
    )

    synced_mbom, diff = sync_ebom_to_mbom(routed_mbom, updated_ebom)

    assert diff.added_from_ebom == ["PRT-MCU-CTRL"]
    assert diff.updated_from_ebom == ["PRT-STR-CARBON"]
    assert diff.removed_ebom_items == ["PRT-BRG-608ZZ"]
    assert diff.flattened_phantoms == ["PH-LEG-KIT", "PH-FASTENER-PACK"]
    assert diff.preserved_mfg_items == ["FIX-HIP-JIG-01", "CON-LOCTITE-243"]
    assert diff.orphaned_operation_links == ["OP20:PRT-BRG-608ZZ"]

    synced_by_mfg = {item.mfg_part_number: item for item in synced_mbom.items}

    # Retained EBOM item keeps custom mfg_part_number, operation_code, notes while updating qty & name
    strut = synced_by_mfg["MFG-STR-CUSTOM"]
    assert strut.quantity == 4.0
    assert strut.name == "Carbon Fiber Leg Strut Rev B"
    assert strut.operation_code == "OP15"
    assert strut.notes == "Autoclave cure required"

    # Manufacturing-origin items are strictly preserved untouched
    kept_fixture = synced_by_mfg["FIX-HIP-JIG-01"]
    assert kept_fixture.origin == "manufacturing"
    assert kept_fixture.locked_by_mfg is True
    assert kept_fixture.operation_code == "OP20"
    assert kept_fixture.notes == "Calibrate before shift"

    kept_consumable = synced_by_mfg["CON-LOCTITE-243"]
    assert kept_consumable.origin == "manufacturing"
    assert kept_consumable.locked_by_mfg is True
    assert kept_consumable.operation_code == "OP30"

    # Removed EBOM part is gone from items and cleaned from OP20 consumed parts
    assert "PRT-BRG-608ZZ" not in synced_by_mfg
    op20 = next(op for op in synced_mbom.operations if op.op_code == "OP20")
    assert "PRT-BRG-608ZZ" not in op20.consumed_part_numbers
    assert "FIX-HIP-JIG-01" in op20.assigned_fixtures


def test_draft_routing_and_op_bom_preserves_preassigned_ops() -> None:
    ebom = _sample_ebom_with_nested_phantoms()
    mbom_view, _ = flatten_ebom_to_mbom(ebom, root_part_number="ASM-EXO-100")

    # Pre-assign one item to OP40 to verify existing non-null operation_code is preserved
    for item in mbom_view.items:
        if item.mfg_part_number == "PRT-BRG-608ZZ":
            item.operation_code = "OP40"

    # Add a fixture (unassigned) and a tooling item (unassigned)
    mbom_view.items.append(
        MBOMItem(
            mbom_item_id="MFG:FIX-01",
            mfg_part_number="FIX-SUBASM-01",
            source_ebom_part_number=None,
            name="Sub-Assembly Alignment Jig",
            parent_mfg_part_number="ASM-EXO-HIP",
            quantity=1.0,
            origin="manufacturing",
            item_category="fixture",
        )
    )
    mbom_view.items.append(
        MBOMItem(
            mbom_item_id="MFG:TOOL-01",
            mfg_part_number="TOOL-CNC-MOLD",
            source_ebom_part_number=None,
            name="Carbon Layup Mold",
            parent_mfg_part_number="PRT-STR-CARBON",
            quantity=1.0,
            origin="manufacturing",
            item_category="tooling",
        )
    )

    routed = draft_routing_and_op_bom(mbom_view)

    assert [op.op_code for op in routed.operations] == ["OP10", "OP20", "OP30", "OP40"]
    ops = {op.op_code: op for op in routed.operations}
    items = {item.mfg_part_number: item for item in routed.items}

    # OP10 Fabrication: make part + tooling fixture
    assert items["PRT-STR-CARBON"].operation_code == "OP10"
    assert "PRT-STR-CARBON" in ops["OP10"].consumed_part_numbers
    assert "TOOL-CNC-MOLD" in ops["OP10"].assigned_fixtures

    # OP20 Sub-Assembly: sub-assembly + fixture
    assert items["ASM-EXO-HIP"].operation_code == "OP20"
    assert "ASM-EXO-HIP" in ops["OP20"].consumed_part_numbers
    assert "FIX-SUBASM-01" in ops["OP20"].assigned_fixtures

    # OP30 Final Assembly: bought part & top-level assembly
    assert items["PRT-FST-M3X12"].operation_code == "OP30"
    assert "PRT-FST-M3X12" in ops["OP30"].consumed_part_numbers
    assert "ASM-EXO-100" in ops["OP30"].consumed_part_numbers

    # Pre-assigned OP40 on PRT-BRG-608ZZ must NOT be overwritten
    assert items["PRT-BRG-608ZZ"].operation_code == "OP40"
    assert "PRT-BRG-608ZZ" in ops["OP40"].consumed_part_numbers
    assert "PRT-BRG-608ZZ" not in ops["OP30"].consumed_part_numbers

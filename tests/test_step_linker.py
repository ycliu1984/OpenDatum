"""Unit tests for STEP AP203/AP214 parsing and CAD-to-EBOM linking."""

from __future__ import annotations

from pathlib import Path

from opendatum.cad import (
    IDENTITY_4X4,
    link_assembly_to_ebom,
    normalize_part_number,
    parse_step_file,
    parse_step_text,
)

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "examples" / "openexo" / "asm_exo_100.step"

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


def test_parse_asm_exo_100_step_fixture() -> None:
    tree = parse_step_file(FIXTURE_PATH)

    assert tree.root_id == "#10"
    # 1 root + 5 level-1 occurrences + 7 level-2 occurrences = 13 nodes
    assert len(tree.nodes) == 13

    root = tree.get_node("#10")
    assert root is not None
    assert root.part_number == "ASM-EXO-100"
    assert root.parent_id is None
    assert root.transform_4x4 == list(IDENTITY_4X4)

    level1 = tree.children_of("#10")
    assert [n.node_id for n in level1] == ["#101", "#102", "#103", "#104", "#105"]
    assert [n.part_number for n in level1] == [
        "ASM-EXO-HIP",
        "ASM-EXO-KNEE",
        "prt-str-carbon-rev",
        "ASM-CTRL-BOX",
        "PRT-CAD-JIG-999",
    ]

    ctrl_children = tree.children_of("#104")
    assert [n.part_number for n in ctrl_children] == [
        "PRT-MCU-CTRL",
        " PRT-CBL-HARN_REV ",
        "PRT-FST-M3X12",
    ]


def test_parse_step_text_comments_multiline_and_direct_product_nauo() -> None:
    step_text = """
    ISO-10303-21;
    DATA;
    /* Multiline entity and escaped quotes */
    #1 = PRODUCT(
        'ASM-MINI-1',
        'Mini''s Assembly',
        '',
        ()
    );
    #2 = PRODUCT('PRT-MINI-2', 'Bracket', '', ());
    #3 = NEXT_ASSEMBLY_USAGE_OCCURRENCE('U1', 'Bracket Instance', '', #1, #2, $);
    ENDSEC;
    END-ISO-10303-21;
    """
    tree = parse_step_text(step_text)

    assert tree.root_id == "#1"
    assert len(tree.nodes) == 2
    assert tree.nodes[0].name == "Mini's Assembly"
    assert tree.nodes[1].node_id == "#3"
    assert tree.nodes[1].parent_id == "#1"
    assert tree.nodes[1].part_number == "PRT-MINI-2"


def test_normalize_part_number() -> None:
    assert normalize_part_number(" prt-str-carbon-rev ") == "PRT-STR-CARBON"
    assert normalize_part_number("PRT-CBL-HARN_REV") == "PRT-CBL-HARN"
    assert normalize_part_number("prt-cbl-harn-rev-a") == "PRT-CBL-HARN"
    assert normalize_part_number("PRT-CBL-HARN_REV02") == "PRT-CBL-HARN"
    assert normalize_part_number("PRT-REVERB") == "PRT-REVERB"


def test_link_assembly_exact_normalized_orphan_and_missing() -> None:
    tree = parse_step_file(FIXTURE_PATH)
    report = link_assembly_to_ebom(tree, ASM_EXO_100_BOM_PARTS)

    match_by_node = {m.cad_node_id: m for m in report.matches}

    # Exact matches
    assert match_by_node["#10"].match_type == "exact"
    assert match_by_node["#10"].bom_part_number == "ASM-EXO-100"
    assert match_by_node["#401"].match_type == "exact"
    assert match_by_node["#401"].bom_part_number == "PRT-MCU-CTRL"

    # Normalized matches (lowercase + -REV, whitespace + _REV)
    assert match_by_node["#103"].match_type == "normalized"
    assert match_by_node["#103"].bom_part_number == "PRT-STR-CARBON"
    assert match_by_node["#302"].match_type == "normalized"
    assert match_by_node["#302"].bom_part_number == "PRT-CBL-HARN"
    assert match_by_node["#402"].match_type == "normalized"
    assert match_by_node["#402"].bom_part_number == "PRT-CBL-HARN"

    # Deliberate orphan 3D part
    assert match_by_node["#105"].match_type == "unmatched"
    assert match_by_node["#105"].bom_part_number is None
    assert report.orphan_3d_nodes == ["#105"]

    # Deliberate missing 3D BOM part
    assert report.missing_3d_bom_parts == ["ASM-SEC-FW"]

    assert report.summary_stats == {
        "total_cad_nodes": 13,
        "total_bom_parts": 10,
        "exact_matches": 9,
        "normalized_matches": 3,
        "matched_cad_nodes": 12,
        "orphan_3d_nodes": 1,
        "missing_3d_bom_parts": 1,
        "ecn_impacted_nodes": 0,
        "acl_restricted_nodes": 0,
    }


def test_link_assembly_propagates_ecn_and_acl_flags() -> None:
    tree = parse_step_file(FIXTURE_PATH)
    report = link_assembly_to_ebom(
        tree,
        ASM_EXO_100_BOM_PARTS,
        impacted_part_numbers={"PRT-STR-CARBON", "PRT-CBL-HARN"},
        restricted_part_numbers={"ASM-CTRL-BOX", "PRT-MCU-CTRL"},
    )

    match_by_node = {m.cad_node_id: m for m in report.matches}

    # ECN impact propagates through normalized CAD part numbers
    assert match_by_node["#103"].ecn_impacted is True
    assert match_by_node["#302"].ecn_impacted is True
    assert match_by_node["#402"].ecn_impacted is True
    assert match_by_node["#101"].ecn_impacted is False

    # ACL restriction propagates to restricted nodes only
    assert match_by_node["#104"].acl_restricted is True
    assert match_by_node["#401"].acl_restricted is True
    assert match_by_node["#10"].acl_restricted is False

    assert report.summary_stats["ecn_impacted_nodes"] == 3
    assert report.summary_stats["acl_restricted_nodes"] == 2

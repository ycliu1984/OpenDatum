"""Integrity tests for the clean-room robotics PLM demo dataset (Item / ItemRevision model)."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pytest

DATASET_DIR = Path(__file__).resolve().parent.parent / "examples" / "datasets"

EXPECTED_EDGE_HEADER = [
    "parent_item_id",
    "parent_major_rev",
    "parent_minor_seq",
    "child_item_id",
    "find_no",
    "qty",
    "unit",
    "is_phantom",
]


def _json(name: str) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = json.loads((DATASET_DIR / name).read_text(encoding="utf-8"))
    return data


def _edges() -> list[dict[str, str]]:
    with (DATASET_DIR / "bom_edges.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _parents_of() -> dict[str, set[str]]:
    parents: dict[str, set[str]] = defaultdict(set)
    for row in _edges():
        parents[row["child_item_id"]].add(row["parent_item_id"])
    return parents


def _ancestors(item_id: str) -> set[str]:
    parents = _parents_of()
    seen: set[str] = set()
    stack = [item_id]
    while stack:
        for parent in parents.get(stack.pop(), ()):
            if parent not in seen:
                seen.add(parent)
                stack.append(parent)
    return seen


def test_dataset_files_exist_and_legacy_parts_removed() -> None:
    expected = (
        "items.json",
        "item_revisions.json",
        "bom_edges.csv",
        "suppliers.json",
        "ecn_history.json",
        "SOURCES.md",
    )
    for filename in expected:
        assert (DATASET_DIR / filename).is_file(), f"Missing dataset file: {filename}"
    assert not (DATASET_DIR / "parts.json").exists()


def test_files_are_utf8_without_bom_and_lf() -> None:
    for path in DATASET_DIR.iterdir():
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{path.name} has a UTF-8 BOM"
        assert b"\r\n" not in raw, f"{path.name} contains CRLF"


def test_bom_edges_are_non_exact_format() -> None:
    with (DATASET_DIR / "bom_edges.csv").open(encoding="utf-8", newline="") as handle:
        assert csv.DictReader(handle).fieldnames == EXPECTED_EDGE_HEADER
    assert "child_rev" not in EXPECTED_EDGE_HEADER


def test_revision_model_and_referential_integrity() -> None:
    item_ids = {item["item_id"] for item in _json("items.json")}
    revisions = _json("item_revisions.json")
    keys = [(r["item_id"], r["major_rev"], r["minor_seq"]) for r in revisions]
    assert len(keys) == len(set(keys)), "duplicate (item_id, major_rev, minor_seq)"
    key_set = set(keys)

    in_work = Counter(r["item_id"] for r in revisions if r["lifecycle_state"] == "In-Work")
    assert all(count == 1 for count in in_work.values()), "max one In-Work per item"
    for rev in revisions:
        assert rev["item_id"] in item_ids
        assert isinstance(rev["minor_seq"], int) and rev["minor_seq"] >= 1
        if rev["parent_major_rev"] is not None:
            assert (rev["item_id"], rev["parent_major_rev"], rev["parent_minor_seq"]) in key_set
    assert {r["item_id"] for r in revisions} == item_ids

    suppliers = {s["supplier_id"] for s in _json("suppliers.json")}
    assert all(i["supplier_id"] in suppliers for i in _json("items.json") if i["supplier_id"])

    for row in _edges():
        parent_key = (row["parent_item_id"], row["parent_major_rev"], int(row["parent_minor_seq"]))
        assert parent_key in key_set
        assert row["child_item_id"] in item_ids
        assert float(row["qty"]) > 0
    find_nos = Counter(
        (r["parent_item_id"], r["parent_major_rev"], r["parent_minor_seq"], r["find_no"])
        for r in _edges()
    )
    assert max(find_nos.values()) == 1, "UQ (parent revision, find_no)"


def test_bom_dag_acyclicity() -> None:
    adjacency: dict[str, list[str]] = defaultdict(list)
    for row in _edges():
        adjacency[row["parent_item_id"]].append(row["child_item_id"])
    state: dict[str, int] = {}

    def dfs(node: str) -> None:
        state[node] = 1
        for nxt in adjacency.get(node, []):
            assert state.get(nxt, 0) != 1, f"Cycle detected at {node} -> {nxt}"
            if state.get(nxt, 0) == 0:
                dfs(nxt)
        state[node] = 2

    for node in list(adjacency):
        if state.get(node, 0) == 0:
            dfs(node)


def test_edge_case_1_shared_parts() -> None:
    parents = _parents_of()
    assert parents["ASM-CTRL-BOX"] == {"ASM-ARM-101", "ASM-EXO-100"}
    assert len(parents["PRT-BRG-608ZZ"]) >= 4
    assert parents["PRT-BRG-608ZZ"] >= {
        "ASM-ARM-BASE",
        "ASM-ARM-JNT",
        "ASM-EXO-HIP",
        "ASM-EXO-KNEE",
    }


def test_edge_case_2_multi_level_ecn_chain() -> None:
    assert _parents_of()["PRT-MCU-CTRL"] == {"ASM-CTRL-BOX"}
    assert {"ASM-CTRL-BOX", "ASM-ARM-101", "ASM-EXO-100"} <= _ancestors("PRT-MCU-CTRL")
    ecn = next(e for e in _json("ecn_history.json") if e["target_item_id"] == "PRT-MCU-CTRL")
    assert set(ecn["affected_top_assemblies"]) == {"ASM-ARM-101", "ASM-EXO-100"}


def test_edge_case_3_unchanged_blueprint_trap() -> None:
    links = {
        (r["major_rev"], r["minor_seq"]): r
        for r in _json("item_revisions.json")
        if r["item_id"] == "PRT-LNK-UPPER"
    }
    rev_a, rev_b = links[("A", 1)], links[("B", 1)]
    assert rev_a["lifecycle_state"] == "Frozen"
    assert rev_b["lifecycle_state"] == "In-Work"
    assert rev_a["blueprint_sha256"] == rev_b["blueprint_sha256"]
    assert (rev_b["parent_major_rev"], rev_b["parent_minor_seq"]) == ("A", 1)


def test_edge_case_4_acl_restricted_node() -> None:
    items = {i["item_id"]: i for i in _json("items.json")}
    assert items["ASM-SEC-FW"]["acl_level"] == "restricted"
    assert sum(1 for i in items.values() if i["acl_level"] == "restricted") >= 1


@pytest.mark.parametrize("name", ["items.json", "item_revisions.json", "ecn_history.json"])
def test_json_files_end_with_newline_and_parse(name: str) -> None:
    text = (DATASET_DIR / name).read_text(encoding="utf-8")
    assert text.endswith("\n") and json.loads(text)

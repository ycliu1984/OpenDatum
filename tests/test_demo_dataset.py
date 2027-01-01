"""Integrity tests for the clean-room robotics PLM demo dataset."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

DATASET_DIR = Path(__file__).resolve().parent.parent / "examples" / "datasets"


def test_dataset_files_exist() -> None:
    expected = ("parts.json", "bom_edges.csv", "suppliers.json", "ecn_history.json", "SOURCES.md")
    for filename in expected:
        assert (DATASET_DIR / filename).is_file(), f"Missing dataset file: {filename}"


def test_bom_referential_integrity_and_dag_acyclicity() -> None:
    parts = json.loads((DATASET_DIR / "parts.json").read_text(encoding="utf-8"))
    part_keys = {(p["part_id"], p["revision"]) for p in parts}

    adjacency: dict[str, list[str]] = defaultdict(list)
    where_used: Counter[str] = Counter()

    with (DATASET_DIR / "bom_edges.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) > 0
    for row in rows:
        parent = (row["parent_part_id"], row["parent_rev"])
        child = (row["child_part_id"], row["child_rev"])
        assert parent in part_keys, f"Unknown parent node: {parent}"
        assert child in part_keys, f"Unknown child node: {child}"
        assert int(row["qty"]) > 0
        adjacency[row["parent_part_id"]].append(row["child_part_id"])
        where_used[row["child_part_id"]] += 1

    state: dict[str, int] = {}

    def dfs(node: str) -> None:
        state[node] = 1
        for nxt in adjacency.get(node, []):
            nxt_state = state.get(nxt, 0)
            assert nxt_state != 1, f"Cycle detected in BOM at {node} -> {nxt}"
            if nxt_state == 0:
                dfs(nxt)
        state[node] = 2

    for node in list(adjacency):
        if state.get(node, 0) == 0:
            dfs(node)

    assert where_used["PRT-BRG-608ZZ"] >= 4
    assert where_used["ASM-CTRL-BOX"] >= 2
    restricted_nodes = [p for p in parts if p["acl_level"] == "restricted"]
    assert len(restricted_nodes) >= 1
    upper_links = [p for p in parts if p["part_id"] == "PRT-LNK-UPPER"]
    assert len(upper_links) == 2
    assert upper_links[0]["blueprint_sha256"] == upper_links[1]["blueprint_sha256"]

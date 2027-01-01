"""Unit tests for STEP-to-glTF 2.0 (.glb) converters."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import struct

import pytest

from opendatum.cad import (
    CADConverter,
    ConverterUnavailableError,
    FallbackStepConverter,
    OpenCascadeConverter,
    get_default_converter,
)

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "examples" / "openexo" / "asm_exo_100.step"

GLB_CHUNK_JSON = 0x4E4F534A
GLB_CHUNK_BIN = 0x004E4942


def _parse_glb(raw: bytes) -> tuple[bytes, int, int, int, bytes, int, bytes]:
    """Unpack GLB header and its JSON + BIN chunks for structural assertions."""
    assert len(raw) >= 28
    magic = raw[0:4]
    version, total_length = struct.unpack("<II", raw[4:12])

    json_len, json_type = struct.unpack("<II", raw[12:20])
    json_end = 20 + json_len
    json_bytes = raw[20:json_end]

    bin_len, bin_type = struct.unpack("<II", raw[json_end : json_end + 8])
    bin_start = json_end + 8
    bin_end = bin_start + bin_len
    bin_bytes = raw[bin_start:bin_end]

    assert bin_end == len(raw)
    return magic, version, total_length, json_type, json_bytes, bin_type, bin_bytes


def test_opencascade_converter_unavailable_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)

    assert OpenCascadeConverter.is_available() is False
    converter = OpenCascadeConverter()
    assert isinstance(converter, CADConverter)

    with pytest.raises(ConverterUnavailableError, match="unavailable"):
        converter.convert_step_to_glb(FIXTURE_PATH, tmp_path / "asm_exo_100.glb")


def test_fallback_step_converter_writes_valid_glb(tmp_path: Path) -> None:
    out_glb = tmp_path / "asm_exo_100.glb"
    converter = FallbackStepConverter()
    assert isinstance(converter, CADConverter)

    tree = converter.convert_step_to_glb(FIXTURE_PATH, out_glb)
    assert out_glb.is_file()

    raw = out_glb.read_bytes()
    magic, version, total_length, json_type, json_bytes, bin_type, bin_bytes = _parse_glb(raw)

    assert magic == b"glTF"
    assert version == 2
    assert total_length == len(raw)

    assert json_type == GLB_CHUNK_JSON
    assert len(json_bytes) % 4 == 0
    assert bin_type == GLB_CHUNK_BIN
    assert len(bin_bytes) % 4 == 0
    assert len(bin_bytes) == 96 + 72  # 8 float32 vertices + 36 uint16 indices

    gltf = json.loads(json_bytes.decode("utf-8"))
    assert gltf["asset"]["version"] == "2.0"

    gltf_nodes = gltf["nodes"]
    assert len(gltf_nodes) == len(tree.nodes) == 13
    assert [n["name"] for n in gltf_nodes] == [n.name for n in tree.nodes]

    translations: set[tuple[float, float, float]] = set()
    for gltf_node, cad_node in zip(gltf_nodes, tree.nodes, strict=True):
        assert gltf_node["mesh"] == 0
        assert gltf_node["extras"]["node_id"] == cad_node.node_id
        assert gltf_node["extras"]["part_number"] == cad_node.part_number
        t = tuple(gltf_node["translation"])
        assert len(t) == 3
        translations.add(t)

    # All node placements must be unique and non-overlapping
    assert len(translations) == len(tree.nodes)


def test_get_default_converter_converts_fixture_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)

    converter = get_default_converter()
    assert isinstance(converter, FallbackStepConverter)

    out_glb = tmp_path / "default_asm_exo_100.glb"
    tree = converter.convert_step_to_glb(FIXTURE_PATH, out_glb)

    assert tree.root_id == "#10"
    assert len(tree.nodes) == 13
    raw = out_glb.read_bytes()
    assert raw[:4] == b"glTF"
    assert struct.unpack("<II", raw[4:12]) == (2, len(raw))

    # Explicit prefer_opencascade=False also yields FallbackStepConverter
    assert isinstance(get_default_converter(prefer_opencascade=False), FallbackStepConverter)

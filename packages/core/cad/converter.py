"""STEP-to-glTF 2.0 (.glb) converter abstraction and pure-Python fallback implementation."""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
from pathlib import Path
import struct
from typing import Protocol, runtime_checkable

from .schema import AssemblyTree
from .step_parser import parse_step_file

GLB_MAGIC = b"glTF"
GLB_VERSION = 2
GLB_CHUNK_JSON = 0x4E4F534A  # b"JSON" (little-endian)
GLB_CHUNK_BIN = 0x004E4942  # b"BIN\x00" (little-endian)

# Shared unit cube centered at origin: 8 float32 vertices (96 bytes) + 36 uint16 indices (72 bytes).
_UNIT_CUBE_VERTICES: tuple[float, ...] = (
    # Front face (+Z)
    -0.5, -0.5, 0.5,
    0.5, -0.5, 0.5,
    0.5, 0.5, 0.5,
    -0.5, 0.5, 0.5,
    # Back face (-Z)
    -0.5, -0.5, -0.5,
    0.5, -0.5, -0.5,
    0.5, 0.5, -0.5,
    -0.5, 0.5, -0.5,
)

_UNIT_CUBE_INDICES: tuple[int, ...] = (
    # Front (+Z)
    0, 1, 2, 0, 2, 3,
    # Back (-Z)
    5, 4, 7, 5, 7, 6,
    # Right (+X)
    1, 5, 6, 1, 6, 2,
    # Left (-X)
    4, 0, 3, 4, 3, 7,
    # Top (+Y)
    3, 2, 6, 3, 6, 7,
    # Bottom (-Y)
    4, 5, 1, 4, 1, 0,
)

_VERTEX_BYTES: bytes = struct.pack(f"<{len(_UNIT_CUBE_VERTICES)}f", *_UNIT_CUBE_VERTICES)
_INDEX_BYTES: bytes = struct.pack(f"<{len(_UNIT_CUBE_INDICES)}H", *_UNIT_CUBE_INDICES)
_CUBE_BIN_BYTES: bytes = _VERTEX_BYTES + _INDEX_BYTES  # 96 + 72 = 168 bytes

_GRID_SPACING = 2.0


class ConverterUnavailableError(RuntimeError):
    """Raised when a requested CAD-to-glTF converter backend is not installed or usable."""


@runtime_checkable
class CADConverter(Protocol):
    """Protocol for converters turning STEP assemblies into glTF 2.0 (.glb) assets."""

    def convert_step_to_glb(self, step_path: Path, output_glb_path: Path) -> AssemblyTree:
        """Convert step_path to a binary glTF (.glb) at output_glb_path and return its tree."""
        ...


class OpenCascadeConverter:
    """Optional OpenCascade-backed STEP-to-GLB converter using cascadio or OCP."""

    @classmethod
    def is_available(cls) -> bool:
        """Return True if either 'cascadio' or 'OCP' is discoverable in the environment."""
        return (
            importlib.util.find_spec("cascadio") is not None
            or importlib.util.find_spec("OCP") is not None
        )

    def convert_step_to_glb(self, step_path: Path, output_glb_path: Path) -> AssemblyTree:
        """Convert STEP to GLB using OpenCascade when installed; otherwise raise."""
        if not self.is_available():
            raise ConverterUnavailableError(
                "OpenCascade STEP-to-GLB backend is unavailable: neither 'cascadio' "
                "nor 'OCP' is installed. Install an optional OpenCascade backend or "
                "use FallbackStepConverter."
            )

        src = Path(step_path)
        dst = Path(output_glb_path)
        dst.parent.mkdir(parents=True, exist_ok=True)

        if importlib.util.find_spec("cascadio") is not None:
            cascadio = importlib.import_module("cascadio")
            if hasattr(cascadio, "step_to_glb"):
                cascadio.step_to_glb(str(src), str(dst))
                return parse_step_file(src)

        raise ConverterUnavailableError(
            "OpenCascade binding was detected, but no supported STEP-to-GLB entrypoint "
            "(cascadio.step_to_glb) is available in this environment."
        )


def _pad_chunk(data: bytes, pad_byte: bytes) -> bytes:
    """Pad a GLB chunk payload to 4-byte alignment using the specified single-byte filler."""
    remainder = len(data) % 4
    if remainder == 0:
        return data
    return data + (pad_byte * (4 - remainder))


def _build_placeholder_glb(tree: AssemblyTree) -> bytes:
    """Serialize an AssemblyTree into a valid minimal glTF 2.0 binary (.glb) buffer."""
    node_count = len(tree.nodes)
    cols = max(1, math.ceil(math.sqrt(node_count))) if node_count > 0 else 1

    gltf_nodes: list[dict[str, object]] = []
    for idx, cad_node in enumerate(tree.nodes):
        col = idx % cols
        row = idx // cols
        gltf_nodes.append(
            {
                "name": cad_node.name,
                "mesh": 0,
                "translation": [col * _GRID_SPACING, 0.0, row * _GRID_SPACING],
                "extras": {
                    "node_id": cad_node.node_id,
                    "part_number": cad_node.part_number,
                    "parent_id": cad_node.parent_id,
                },
            }
        )

    gltf_doc: dict[str, object] = {
        "asset": {
            "version": "2.0",
            "generator": "OpenDatum FallbackStepConverter",
        },
        "scene": 0,
        "scenes": [
            {
                "name": "AssemblyScene",
                "nodes": list(range(node_count)),
            }
        ],
        "nodes": gltf_nodes,
        "meshes": [
            {
                "name": "PlaceholderUnitCube",
                "primitives": [
                    {
                        "attributes": {"POSITION": 0},
                        "indices": 1,
                        "mode": 4,
                    }
                ],
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "byteOffset": 0,
                "componentType": 5126,
                "count": 8,
                "type": "VEC3",
                "min": [-0.5, -0.5, -0.5],
                "max": [0.5, 0.5, 0.5],
            },
            {
                "bufferView": 1,
                "byteOffset": 0,
                "componentType": 5123,
                "count": 36,
                "type": "SCALAR",
                "min": [0],
                "max": [7],
            },
        ],
        "bufferViews": [
            {
                "buffer": 0,
                "byteOffset": 0,
                "byteLength": len(_VERTEX_BYTES),
                "target": 34962,
            },
            {
                "buffer": 0,
                "byteOffset": len(_VERTEX_BYTES),
                "byteLength": len(_INDEX_BYTES),
                "target": 34963,
            },
        ],
        "buffers": [
            {
                "byteLength": len(_CUBE_BIN_BYTES),
            }
        ],
    }

    json_bytes = json.dumps(
        gltf_doc,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    json_chunk_data = _pad_chunk(json_bytes, b"\x20")
    bin_chunk_data = _pad_chunk(_CUBE_BIN_BYTES, b"\x00")

    json_chunk_header = struct.pack("<II", len(json_chunk_data), GLB_CHUNK_JSON)
    bin_chunk_header = struct.pack("<II", len(bin_chunk_data), GLB_CHUNK_BIN)

    total_length = (
        12
        + len(json_chunk_header)
        + len(json_chunk_data)
        + len(bin_chunk_header)
        + len(bin_chunk_data)
    )
    glb_header = GLB_MAGIC + struct.pack("<II", GLB_VERSION, total_length)

    return glb_header + json_chunk_header + json_chunk_data + bin_chunk_header + bin_chunk_data


class FallbackStepConverter:
    """Deterministic pure-Python STEP-to-GLB converter emitting placeholder unit cubes."""

    def convert_step_to_glb(self, step_path: Path, output_glb_path: Path) -> AssemblyTree:
        """Parse step_path and write a valid minimal binary glTF 2.0 (.glb) file."""
        src = Path(step_path)
        dst = Path(output_glb_path)
        tree = parse_step_file(src)
        glb_payload = _build_placeholder_glb(tree)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(glb_payload)
        return tree


def get_default_converter(prefer_opencascade: bool = True) -> CADConverter:
    """Return OpenCascadeConverter when preferred and available, else FallbackStepConverter."""
    if prefer_opencascade and OpenCascadeConverter.is_available():
        return OpenCascadeConverter()
    return FallbackStepConverter()

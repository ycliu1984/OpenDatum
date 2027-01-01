"""Data structures for CAD assembly parsing and CAD-to-EBOM linking."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

MatchType = Literal["exact", "normalized", "unmatched"]

VALID_MATCH_TYPES: frozenset[str] = frozenset({"exact", "normalized", "unmatched"})

IDENTITY_4X4: tuple[float, ...] = (
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
)


def default_identity_4x4() -> list[float]:
    """Return a fresh 16-float row-major 4x4 identity matrix."""
    return list(IDENTITY_4X4)


@dataclass(slots=True)
class CADNode:
    """Single node (part or subassembly occurrence) in a 3D CAD assembly tree."""

    node_id: str
    name: str
    part_number: str
    parent_id: str | None = None
    transform_4x4: list[float] = field(default_factory=default_identity_4x4)

    def __post_init__(self) -> None:
        if len(self.transform_4x4) != 16:
            raise ValueError(
                f"transform_4x4 must have exactly 16 floats, got {len(self.transform_4x4)}"
            )


@dataclass(slots=True)
class AssemblyTree:
    """Hierarchical representation of a parsed CAD assembly."""

    root_id: str | None
    nodes: list[CADNode] = field(default_factory=list)

    def get_node(self, node_id: str) -> CADNode | None:
        """Return the CADNode matching node_id, or None if not found."""
        for node in self.nodes:
            if node.node_id == node_id:
                return node
        return None

    def children_of(self, parent_id: str) -> list[CADNode]:
        """Return direct child nodes of the given parent_id."""
        return [node for node in self.nodes if node.parent_id == parent_id]


@dataclass(slots=True)
class LinkMatch:
    """Mapping result between a single CADNode and an EBOM part number."""

    cad_node_id: str
    bom_part_number: str | None
    match_type: MatchType
    ecn_impacted: bool = False
    acl_restricted: bool = False

    def __post_init__(self) -> None:
        if self.match_type not in VALID_MATCH_TYPES:
            raise ValueError(
                f"Invalid match_type {self.match_type!r}; expected one of {sorted(VALID_MATCH_TYPES)}"
            )


@dataclass(slots=True)
class LinkReport:
    """Summary report from linking a CAD AssemblyTree to an EBOM part list."""

    matches: list[LinkMatch] = field(default_factory=list)
    orphan_3d_nodes: list[str] = field(default_factory=list)
    missing_3d_bom_parts: list[str] = field(default_factory=list)
    summary_stats: dict[str, int] = field(default_factory=dict)

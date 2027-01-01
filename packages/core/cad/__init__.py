"""Deterministic STEP CAD assembly parser and CAD-to-EBOM linker."""

from .linker import link_assembly_to_ebom, normalize_part_number
from .schema import (
    IDENTITY_4X4,
    AssemblyTree,
    CADNode,
    LinkMatch,
    LinkReport,
    MatchType,
)
from .step_parser import parse_step_file, parse_step_text

__all__ = [
    "IDENTITY_4X4",
    "AssemblyTree",
    "CADNode",
    "LinkMatch",
    "LinkReport",
    "MatchType",
    "link_assembly_to_ebom",
    "normalize_part_number",
    "parse_step_file",
    "parse_step_text",
]

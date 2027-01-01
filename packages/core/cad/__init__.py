"""Deterministic STEP CAD assembly parser and CAD-to-EBOM linker."""

from .converter import (
    CADConverter,
    ConverterUnavailableError,
    FallbackStepConverter,
    OpenCascadeConverter,
    get_default_converter,
)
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
from .viewer import render_3d_ecn_viewer_html

__all__ = [
    "CADConverter",
    "ConverterUnavailableError",
    "FallbackStepConverter",
    "IDENTITY_4X4",
    "OpenCascadeConverter",
    "AssemblyTree",
    "CADNode",
    "LinkMatch",
    "LinkReport",
    "MatchType",
    "get_default_converter",
    "link_assembly_to_ebom",
    "normalize_part_number",
    "parse_step_file",
    "parse_step_text",
    "render_3d_ecn_viewer_html",
]

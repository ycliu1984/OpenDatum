"""Deterministic CAD AssemblyTree to EBOM part-number linker."""

from __future__ import annotations

from collections.abc import Iterable
import re

from .schema import AssemblyTree, LinkMatch, LinkReport, MatchType

# Matches trailing -REV / _REV suffixes, including optional short revision codes
# such as -REV, _REV, -REV-A, _REV_01, -REVA, -REV2, without mangling words like REVERB.
_REV_SUFFIX_RE = re.compile(r"[-_]REV(?:[-_.][A-Z0-9]{1,3}|[0-9]{1,3}|[A-Z])?$")


def normalize_part_number(part_number: str) -> str:
    """Normalize a CAD/EBOM part number for fallback matching.

    Applies whitespace stripping, uppercasing, and trailing -REV/_REV suffix removal.
    """
    cleaned = part_number.strip().upper()
    cleaned = _REV_SUFFIX_RE.sub("", cleaned)
    return cleaned.strip()


def _build_flag_lookup(part_numbers: Iterable[str] | None) -> tuple[set[str], set[str]]:
    """Build exact and normalized lookup sets for flag propagation."""
    if not part_numbers:
        return set(), set()
    exact: set[str] = set()
    normalized: set[str] = set()
    for pn in part_numbers:
        exact.add(pn)
        normalized.add(normalize_part_number(pn))
    return exact, normalized


def _is_flagged(
    cad_part_number: str,
    matched_bom: str | None,
    exact_set: set[str],
    normalized_set: set[str],
) -> bool:
    """Return True if either the matched BOM part or raw CAD part is in the flag set."""
    if matched_bom is not None:
        if matched_bom in exact_set or normalize_part_number(matched_bom) in normalized_set:
            return True
    if cad_part_number in exact_set or normalize_part_number(cad_part_number) in normalized_set:
        return True
    return False


def link_assembly_to_ebom(
    assembly_tree: AssemblyTree,
    bom_part_numbers: Iterable[str],
    impacted_part_numbers: Iterable[str] | None = None,
    restricted_part_numbers: Iterable[str] | None = None,
) -> LinkReport:
    """Link parsed CAD assembly nodes to EBOM part numbers.

    Matching strategy:
    1. Exact string match against bom_part_numbers.
    2. Normalized match (uppercase, stripped whitespace, trailing -REV/_REV removed).
    3. Otherwise flagged as unmatched and recorded in orphan_3d_nodes.

    Any EBOM part number not linked by at least one CAD node is recorded in
    missing_3d_bom_parts. ECN impact and ACL restriction flags are propagated onto
    each LinkMatch.
    """
    unique_bom_parts = sorted(set(bom_part_numbers))
    exact_bom_set: set[str] = set(unique_bom_parts)
    normalized_bom_map: dict[str, str] = {}
    for bom_pn in unique_bom_parts:
        norm_pn = normalize_part_number(bom_pn)
        normalized_bom_map.setdefault(norm_pn, bom_pn)

    impacted_exact, impacted_norm = _build_flag_lookup(impacted_part_numbers)
    restricted_exact, restricted_norm = _build_flag_lookup(restricted_part_numbers)

    matches: list[LinkMatch] = []
    orphan_3d_nodes: list[str] = []
    matched_bom_parts: set[str] = set()

    exact_count = 0
    normalized_count = 0
    ecn_impacted_count = 0
    acl_restricted_count = 0

    for node in assembly_tree.nodes:
        raw_pn = node.part_number
        matched_bom: str | None
        match_type: MatchType

        if raw_pn in exact_bom_set:
            matched_bom = raw_pn
            match_type = "exact"
            exact_count += 1
            matched_bom_parts.add(matched_bom)
        else:
            norm_pn = normalize_part_number(raw_pn)
            if norm_pn in normalized_bom_map:
                matched_bom = normalized_bom_map[norm_pn]
                match_type = "normalized"
                normalized_count += 1
                matched_bom_parts.add(matched_bom)
            else:
                matched_bom = None
                match_type = "unmatched"
                orphan_3d_nodes.append(node.node_id)

        ecn_impacted = _is_flagged(raw_pn, matched_bom, impacted_exact, impacted_norm)
        acl_restricted = _is_flagged(raw_pn, matched_bom, restricted_exact, restricted_norm)

        if ecn_impacted:
            ecn_impacted_count += 1
        if acl_restricted:
            acl_restricted_count += 1

        matches.append(
            LinkMatch(
                cad_node_id=node.node_id,
                bom_part_number=matched_bom,
                match_type=match_type,
                ecn_impacted=ecn_impacted,
                acl_restricted=acl_restricted,
            )
        )

    missing_3d_bom_parts = sorted(exact_bom_set - matched_bom_parts)

    summary_stats: dict[str, int] = {
        "total_cad_nodes": len(assembly_tree.nodes),
        "total_bom_parts": len(unique_bom_parts),
        "exact_matches": exact_count,
        "normalized_matches": normalized_count,
        "matched_cad_nodes": exact_count + normalized_count,
        "orphan_3d_nodes": len(orphan_3d_nodes),
        "missing_3d_bom_parts": len(missing_3d_bom_parts),
        "ecn_impacted_nodes": ecn_impacted_count,
        "acl_restricted_nodes": acl_restricted_count,
    }

    return LinkReport(
        matches=matches,
        orphan_3d_nodes=orphan_3d_nodes,
        missing_3d_bom_parts=missing_3d_bom_parts,
        summary_stats=summary_stats,
    )

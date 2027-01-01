"""Blueprint adversarial review perspectives mapped to review scale tiers.

Per AGENTS.md:
* Small / single-part blueprint -> ``Extraction Skeptic``
* Multi-sheet / assembly        -> ``+ PLM Config Guard``
* Cross-system / high-risk      -> ``+ Hallucination Guard``
"""

from __future__ import annotations

from opendatum.blueprint.schemas import BlueprintPacket, DeterministicReport
from opendatum.review.schemas import PerspectiveSpec, ScaleTier

EXTRACTION_SKEPTIC = PerspectiveSpec(
    name="Extraction Skeptic",
    prompt_version="blueprint-skeptic-v1",
    activation_tier=ScaleTier.SINGLE_PART,
    system_prompt=(
        "You are the Extraction Skeptic lens. Challenge every extracted title-block field, "
        "BOM quantity, unit, overflow-stitched description, and PDF annotation conflict against "
        "the deterministic facts. Return strict JSON: {\"findings\": [...]}."
    ),
)

PLM_CONFIG_GUARD = PerspectiveSpec(
    name="PLM Config Guard",
    prompt_version="blueprint-plm-guard-v1",
    activation_tier=ScaleTier.ASSEMBLY,
    system_prompt=(
        "You are the PLM Config Guard lens. Audit BOM sequence continuity (find_no gaps or "
        "duplicates), unchanged blueprint SHA-256 fingerprint traps, and shared-part blast "
        "radius (where_used_count > 1). Return strict JSON: {\"findings\": [...]}."
    ),
)

HALLUCINATION_GUARD = PerspectiveSpec(
    name="Hallucination Guard",
    prompt_version="blueprint-hallucination-guard-v1",
    activation_tier=ScaleTier.HIGH_RISK,
    system_prompt=(
        "You are the Hallucination Guard lens. Reject any fabricated part numbers, unsupported "
        "ECN claims, or speculated sub-components underneath [RESTRICTED SUB-ASSEMBLY] ghost "
        "placeholders. Return strict JSON: {\"findings\": [...]}."
    ),
)

BLUEPRINT_PERSPECTIVES: tuple[PerspectiveSpec, ...] = (
    EXTRACTION_SKEPTIC,
    PLM_CONFIG_GUARD,
    HALLUCINATION_GUARD,
)


def infer_scale_tier(packet: BlueprintPacket, report: DeterministicReport) -> ScaleTier:
    """Choose the review scale tier (1..3 lenses) from packet & deterministic findings."""
    has_shared_or_restricted = bool(report.restricted_item_ids) or any(
        "Shared part" in issue.message for issue in report.issues
    )
    if packet.page_count > 1 or packet.diff_regions or has_shared_or_restricted:
        return ScaleTier.HIGH_RISK
    if len(report.masked_rows) > 0:
        return ScaleTier.ASSEMBLY
    return ScaleTier.SINGLE_PART

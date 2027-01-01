"""Pydantic v2 contracts of the domain-agnostic adversarial review engine."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ReviewSeverity(StrEnum):
    BLOCKER = "blocker"
    WARNING = "warning"
    INFO = "info"


class VerdictStatus(StrEnum):
    """PASS -> green (proceed), CONTESTED -> yellow (human review), REJECT -> red (retry)."""

    PASS = "PASS"
    CONTESTED = "CONTESTED"
    REJECT = "REJECT"


class FindingDisposition(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"


class ScaleTier(StrEnum):
    """Review scale: decides how many perspectives (1..3) are activated."""

    SINGLE_PART = "single_part"
    ASSEMBLY = "assembly"
    HIGH_RISK = "high_risk"


class PerspectiveStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


SCALE_TIER_RANK: dict[ScaleTier, int] = {
    ScaleTier.SINGLE_PART: 1,
    ScaleTier.ASSEMBLY: 2,
    ScaleTier.HIGH_RISK: 3,
}


class DeterministicFact(BaseModel):
    """A fact established by deterministic code; ground truth for the Lead Judgment."""

    model_config = ConfigDict(frozen=True)

    fact_id: str
    statement: str
    severity: ReviewSeverity = ReviewSeverity.INFO
    violated: bool = False
    node_ref: str | None = None


class ReviewTarget(BaseModel):
    """What is reviewed: an opaque, already-masked subject plus the deterministic facts."""

    target_id: str
    input_sha256: str = Field(min_length=64, max_length=64)
    intent: str
    subject: str
    deterministic_facts: list[DeterministicFact] = Field(default_factory=list)
    scale_tier: ScaleTier = ScaleTier.SINGLE_PART
    known_node_refs: list[str] = Field(default_factory=list)


class PerspectiveSpec(BaseModel):
    """One adversarial lens; activated when the target's scale tier reaches ``activation_tier``."""

    model_config = ConfigDict(frozen=True)

    name: str
    system_prompt: str
    prompt_version: str
    activation_tier: ScaleTier = ScaleTier.SINGLE_PART


class ReviewFinding(BaseModel):
    """Severity-ranked finding with node reference, lens, violated rule and actionable fix."""

    finding_id: str = ""
    perspective: str = ""
    severity: ReviewSeverity
    node_ref: str
    lens: str = ""
    violated_rule: str
    message: str = ""
    fix: str
    fact_refs: list[str] = Field(default_factory=list)


class LeadDecision(BaseModel):
    """Lead Judgment of one finding: accept / reject plus exactly one sentence of rationale."""

    finding_id: str
    disposition: FindingDisposition
    rationale: str

    @field_validator("rationale")
    @classmethod
    def _single_sentence(cls, value: str) -> str:
        text = value.strip()
        if not text or "\n" in text or len(text) > 300:
            raise ValueError("rationale must be one non-empty line of at most 300 characters")
        return text


class PerspectiveResult(BaseModel):
    """Outcome of one perspective; failures are recorded, never skipped silently."""

    perspective: str
    status: PerspectiveStatus
    findings: list[ReviewFinding] = Field(default_factory=list)
    error: str | None = None
    degraded_isolation: bool = False
    cache_hit: bool = False
    provider_family: str | None = None
    model_id: str | None = None
    tokens_spent: int = 0


class ReviewVerdict(BaseModel):
    """Final structured verdict (PASS / CONTESTED / REJECT)."""

    target_id: str
    input_sha256: str
    intent: str
    verdict: VerdictStatus
    findings: list[ReviewFinding]
    lead_judgment: list[LeadDecision]
    perspective_results: list[PerspectiveResult]
    degraded_isolation: bool = False
    locked_reasons: list[str] = Field(default_factory=list)

    @property
    def accepted_findings(self) -> list[ReviewFinding]:
        accepted = {
            d.finding_id for d in self.lead_judgment if d.disposition == FindingDisposition.ACCEPT
        }
        return [f for f in self.findings if f.finding_id in accepted]

    @property
    def failed_perspectives(self) -> list[PerspectiveResult]:
        return [r for r in self.perspective_results if r.status == PerspectiveStatus.FAILED]

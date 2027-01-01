"""Domain-agnostic adversarial review engine."""

from opendatum.review.breaker import (
    MAX_EXTRA_PROMPT_CHARS,
    TRIP_THRESHOLD,
    BreakerDecision,
    CircuitBreaker,
    build_extra_prompt,
)
from opendatum.review.engine import (
    AdversarialReviewEngine,
    FactCheckingLeadJudge,
    LeadJudge,
    PerspectiveResponse,
    RawFinding,
)
from opendatum.review.routing import (
    ADVERSARIAL_ISOLATION_PREFIX,
    HeterogeneousRouter,
    ProviderTimeoutError,
    ReviewerProvider,
    RouteDecision,
    RoutingError,
)
from opendatum.review.schemas import (
    DeterministicFact,
    FindingDisposition,
    LeadDecision,
    PerspectiveResult,
    PerspectiveSpec,
    PerspectiveStatus,
    ReviewFinding,
    ReviewSeverity,
    ReviewTarget,
    ReviewVerdict,
    ScaleTier,
    VerdictStatus,
)

__all__ = [
    "ADVERSARIAL_ISOLATION_PREFIX",
    "AdversarialReviewEngine",
    "BreakerDecision",
    "CircuitBreaker",
    "DeterministicFact",
    "FactCheckingLeadJudge",
    "FindingDisposition",
    "HeterogeneousRouter",
    "LeadDecision",
    "LeadJudge",
    "MAX_EXTRA_PROMPT_CHARS",
    "PerspectiveResponse",
    "PerspectiveResult",
    "PerspectiveSpec",
    "PerspectiveStatus",
    "ProviderTimeoutError",
    "RawFinding",
    "ReviewFinding",
    "ReviewSeverity",
    "ReviewTarget",
    "ReviewVerdict",
    "ReviewerProvider",
    "RouteDecision",
    "RoutingError",
    "ScaleTier",
    "TRIP_THRESHOLD",
    "VerdictStatus",
    "build_extra_prompt",
]

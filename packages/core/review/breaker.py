"""CircuitBreaker: bounded retries with compact extra_prompt; trips after 2 consecutive REJECTs."""

from __future__ import annotations

from dataclasses import dataclass

from opendatum.review.engine import SEVERITY_RANK
from opendatum.review.schemas import (
    ReviewFinding,
    ReviewSeverity,
    ReviewVerdict,
    VerdictStatus,
)

MAX_EXTRA_PROMPT_CHARS = 1000
TRIP_THRESHOLD = 2


@dataclass(frozen=True)
class BreakerDecision:
    """What to do after a verdict."""

    verdict: VerdictStatus
    consecutive_rejects: int
    retry_allowed: bool
    tripped: bool
    escalate_to_human: bool
    extra_prompt: str | None = None


def build_extra_prompt(
    findings: list[ReviewFinding], limit: int = MAX_EXTRA_PROMPT_CHARS
) -> str:
    """Compress accepted blocker/warning findings into at most ``limit`` characters."""
    relevant = sorted(
        (f for f in findings if f.severity in (ReviewSeverity.BLOCKER, ReviewSeverity.WARNING)),
        key=lambda f: -SEVERITY_RANK[f.severity],
    )
    header = "Fix these verified issues and re-extract:"
    lines = [
        f"- [{f.severity.value}] {f.node_ref}: {f.violated_rule} -> {f.fix}".replace("\n", " ")
        for f in relevant
    ]
    text = header
    for line in lines:
        candidate = f"{text}\n{line}"
        if len(candidate) <= limit:
            text = candidate
            continue
        room = limit - len(text) - 2  # newline + ellipsis
        if room > 20:
            text = f"{text}\n{line[:room]}…"
        break
    return text[:limit]


class CircuitBreaker:
    """Stops automatic retries after two consecutive REJECT verdicts."""

    def __init__(self, *, trip_threshold: int = TRIP_THRESHOLD) -> None:
        self.trip_threshold = trip_threshold
        self.consecutive_rejects = 0
        self.tripped = False

    def record(self, verdict: ReviewVerdict) -> BreakerDecision:
        status = verdict.verdict
        if self.tripped:
            return BreakerDecision(status, self.consecutive_rejects, False, True, True)
        if status != VerdictStatus.REJECT:
            self.consecutive_rejects = 0
            return BreakerDecision(
                status,
                0,
                retry_allowed=False,
                tripped=False,
                escalate_to_human=status == VerdictStatus.CONTESTED,
            )
        self.consecutive_rejects += 1
        if self.consecutive_rejects >= self.trip_threshold:
            self.tripped = True
            return BreakerDecision(status, self.consecutive_rejects, False, True, True)
        return BreakerDecision(
            status,
            self.consecutive_rejects,
            retry_allowed=True,
            tripped=False,
            escalate_to_human=False,
            extra_prompt=build_extra_prompt(verdict.accepted_findings),
        )

"""Provider abstraction and heterogeneous routing with mandatory content-addressed caching."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, replace
from typing import Protocol, TypeVar, runtime_checkable

from opendatum.cache.store import CachedCall, InferenceCache, ModelRequest, ModelResponse

T = TypeVar("T")

REASONING_TIER = 3
PRIMARY_TIER = 2

ADVERSARIAL_ISOLATION_PREFIX = (
    "You are an adversarial reviewer in a FRESH, isolated context. You have never seen the "
    "producer's reasoning or any earlier conversation. Assume the candidate output is wrong "
    "until the evidence proves otherwise, and do not defer to it.\n\n"
)


class RoutingError(Exception):
    """No usable provider is configured."""


class ProviderTimeoutError(TimeoutError):
    """A provider did not answer within the allotted time."""


@runtime_checkable
class ReviewerProvider(Protocol):
    """A model endpoint. ``tier``: 1 fast, 2 primary multimodal/coding, 3 high reasoning."""

    family: str
    model_id: str
    tier: int

    def complete(self, request: ModelRequest) -> ModelResponse: ...


@dataclass(frozen=True)
class RouteDecision:
    """Where the review goes and whether heterogeneity could be guaranteed."""

    provider: ReviewerProvider
    heterogeneous: bool
    degraded_isolation: bool
    reason: str


def call_with_timeout(fn: Callable[[], T], timeout_s: float | None) -> T:
    """Run ``fn`` in a worker thread and raise :class:`ProviderTimeoutError` on expiry."""
    if timeout_s is None:
        return fn()
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(fn)
    try:
        return future.result(timeout=timeout_s)
    except FutureTimeoutError as exc:
        raise ProviderTimeoutError(f"provider call exceeded {timeout_s}s") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


class HeterogeneousRouter:
    """Routes reviews to a Tier 3 model of a *different family* than the generator.

    * >= 2 provider families and a Tier 3 provider outside the generator family exist:
      the review is forced onto that heterogeneous Tier 3 model.
    * Otherwise (single key / single family / no foreign Tier 3): degrade gracefully to a
      fresh zero-history isolated context with an adversarial system prompt and flag
      ``degraded_isolation=True``.

    Every inference goes through :class:`InferenceCache` (identical input replays at zero token).
    """

    def __init__(
        self,
        providers: Sequence[ReviewerProvider],
        cache: InferenceCache,
        *,
        timeout_s: float | None = 60.0,
    ) -> None:
        if not providers:
            raise RoutingError("At least one provider must be configured.")
        self.providers = sorted(providers, key=lambda p: (p.family, p.model_id))
        self.cache = cache
        self.timeout_s = timeout_s

    @property
    def families(self) -> set[str]:
        return {p.family for p in self.providers}

    def select_primary(self) -> ReviewerProvider:
        """Tier 2 primary model (used by extraction); falls back to the closest tier."""
        return min(self.providers, key=lambda p: (abs(p.tier - PRIMARY_TIER), p.family, p.model_id))

    def select_reviewer(self, generator_family: str | None = None) -> RouteDecision:
        if len(self.families) >= 2:
            candidates = [
                p
                for p in self.providers
                if p.tier >= REASONING_TIER
                and (generator_family is None or p.family != generator_family)
            ]
            if candidates:
                chosen = candidates[0]
                return RouteDecision(
                    provider=chosen,
                    heterogeneous=True,
                    degraded_isolation=False,
                    reason=f"heterogeneous Tier 3 reviewer {chosen.family}/{chosen.model_id}",
                )
            reason = "no Tier 3 provider outside the generator family"
        else:
            reason = "single provider family (single key)"
        best = max(self.providers, key=lambda p: (p.tier, p.family, p.model_id))
        return RouteDecision(
            provider=best,
            heterogeneous=False,
            degraded_isolation=True,
            reason=f"degraded to fresh isolated context: {reason}",
        )

    def prepare_request(self, decision: RouteDecision, request: ModelRequest) -> ModelRequest:
        """Force a zero-history isolated context; degraded mode adds the adversarial prefix."""
        system_prompt = request.system_prompt
        if decision.degraded_isolation and not system_prompt.startswith(
            ADVERSARIAL_ISOLATION_PREFIX
        ):
            system_prompt = ADVERSARIAL_ISOLATION_PREFIX + system_prompt
        return replace(request, system_prompt=system_prompt, isolated=True)

    def invoke(self, decision: RouteDecision, request: ModelRequest) -> CachedCall:
        """Cached, time-boxed call. Raises on provider errors / timeouts (never swallowed)."""
        prepared = self.prepare_request(decision, request)
        provider = decision.provider

        def _invoke(req: ModelRequest) -> ModelResponse:
            return call_with_timeout(lambda: provider.complete(req), self.timeout_s)

        return self.cache.call(provider.model_id, prepared, _invoke)

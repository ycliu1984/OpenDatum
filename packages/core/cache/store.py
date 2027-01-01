"""Content-addressed inference cache service.

Every LLM / VLM call in OpenDatum must pass through :meth:`InferenceCache.call`, so identical
inputs replay deterministically at zero token cost. The cache key is
``(content_hash, prompt_version, model_id, params_hash)``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from opendatum.cache.models import InferenceCacheEntry


def canonical_json(payload: Any) -> str:
    """Sorted, compact JSON used for every hash in the project."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class ModelRequest:
    """Provider-agnostic model call (fresh context: there is never any chat history)."""

    system_prompt: str
    user_prompt: str
    prompt_version: str
    attachments: tuple[bytes, ...] = ()
    params: Mapping[str, Any] = field(default_factory=dict)
    isolated: bool = True

    def content_hash(self) -> str:
        return sha256_hex(
            canonical_json(
                {
                    "system": self.system_prompt,
                    "user": self.user_prompt,
                    "attachments": [sha256_hex(blob) for blob in self.attachments],
                }
            )
        )

    def params_hash(self) -> str:
        return sha256_hex(canonical_json(dict(self.params)))


@dataclass(frozen=True)
class ModelResponse:
    """Raw provider answer with the tokens it consumed."""

    payload: str
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class CachedCall:
    """Result of a cached call. ``tokens_spent`` is 0 on a cache hit."""

    model_id: str
    payload: str
    cache_hit: bool
    tokens_spent: int
    input_tokens: int
    output_tokens: int


class InferenceCache:
    """Read-through cache over the ``inference_cache`` table."""

    def __init__(self, session: Session, *, commit: bool = True) -> None:
        self.session = session
        self.commit = commit
        self.hits = 0
        self.misses = 0
        self.tokens_saved = 0

    def _lookup(self, model_id: str, request: ModelRequest) -> InferenceCacheEntry | None:
        return self.session.scalars(
            select(InferenceCacheEntry).where(
                InferenceCacheEntry.content_hash == request.content_hash(),
                InferenceCacheEntry.prompt_version == request.prompt_version,
                InferenceCacheEntry.model_id == model_id,
                InferenceCacheEntry.params_hash == request.params_hash(),
            )
        ).one_or_none()

    def call(
        self,
        model_id: str,
        request: ModelRequest,
        invoke: Callable[[ModelRequest], ModelResponse],
    ) -> CachedCall:
        """Replay a stored answer for identical input, otherwise invoke and store it."""
        entry = self._lookup(model_id, request)
        if entry is not None:
            self.hits += 1
            self.tokens_saved += entry.input_tokens + entry.output_tokens
            return CachedCall(
                model_id=model_id,
                payload=entry.response_payload,
                cache_hit=True,
                tokens_spent=0,
                input_tokens=entry.input_tokens,
                output_tokens=entry.output_tokens,
            )

        self.misses += 1
        response = invoke(request)
        if response.payload and response.payload.strip():  # never cache empty answers
            self.session.add(
                InferenceCacheEntry(
                    content_hash=request.content_hash(),
                    prompt_version=request.prompt_version,
                    model_id=model_id,
                    params_hash=request.params_hash(),
                    response_payload=response.payload,
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                )
            )
            if self.commit:
                self.session.commit()
            else:
                self.session.flush()
        return CachedCall(
            model_id=model_id,
            payload=response.payload,
            cache_hit=False,
            tokens_spent=response.input_tokens + response.output_tokens,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )

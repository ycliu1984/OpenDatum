"""Tier 2 ROI-only VLM blueprint extractor backed by content-addressed inference caching."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from opendatum.blueprint.schemas import BlueprintPacket, RawExtractionResult
from opendatum.cache.store import InferenceCache, ModelRequest, ModelResponse, canonical_json

EXTRACT_SYSTEM_PROMPT = (
    "You are an engineering blueprint extractor. Inspect ONLY the supplied cropped Title Block "
    "and BOM Table ROI images and return strict JSON matching RawExtractionResult "
    '({"title_block": {...}, "bom_rows": [...]}). Do not invent parts or rows.'
)

DEFAULT_EXTRACT_PROMPT_VERSION = "blueprint-extract-v1"


@runtime_checkable
class VlmExtractorProvider(Protocol):
    """Tier 2 primary multimodal endpoint that reads cropped blueprint ROIs."""

    family: str
    model_id: str
    tier: int

    def extract(self, request: ModelRequest) -> ModelResponse: ...


class BlueprintExtractor:
    """Sends ONLY cropped ROI images to the Tier 2 primary VLM via :class:`InferenceCache`."""

    def __init__(
        self,
        provider: VlmExtractorProvider,
        cache: InferenceCache,
        *,
        prompt_version: str = DEFAULT_EXTRACT_PROMPT_VERSION,
    ) -> None:
        self.provider = provider
        self.cache = cache
        self.prompt_version = prompt_version

    def extract(
        self,
        packet: BlueprintPacket,
        *,
        extra_prompt: str | None = None,
    ) -> RawExtractionResult:
        """Extract draft title block & BOM rows from cropped ROIs with deterministic caching."""
        if not packet.rois:
            raise ValueError("BlueprintPacket has no cropped ROIs to send to the extractor.")

        # Attachments contain ONLY the cropped ROI PNGs (never the full uncropped sheet).
        attachments = tuple(roi.png_bytes for roi in packet.rois)
        roi_manifest = [
            {
                "index": idx,
                "name": roi.name.value,
                "strategy": roi.strategy,
                "bbox": roi.bbox.model_dump(mode="json"),
                "width_px": roi.width_px,
                "height_px": roi.height_px,
            }
            for idx, roi in enumerate(packet.rois)
        ]
        user_payload: dict[str, object] = {
            "source_name": packet.source_name,
            "source_sha256": packet.source_sha256,
            "page_index": packet.page_index,
            "rois": roi_manifest,
        }
        if extra_prompt and extra_prompt.strip():
            user_payload["retry_guidance"] = extra_prompt.strip()

        request = ModelRequest(
            system_prompt=EXTRACT_SYSTEM_PROMPT,
            user_prompt=canonical_json(user_payload),
            prompt_version=self.prompt_version,
            attachments=attachments,
            params={"temperature": 0, "has_extra_prompt": bool(extra_prompt)},
            isolated=True,
        )
        cached = self.cache.call(self.provider.model_id, request, self.provider.extract)
        parsed = RawExtractionResult.model_validate_json(cached.payload)
        return parsed.model_copy(
            update={
                "model_id": self.provider.model_id,
                "provider_family": self.provider.family,
                "cache_hit": cached.cache_hit,
                "tokens_spent": cached.tokens_spent,
            }
        )

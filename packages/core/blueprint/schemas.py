"""Pydantic v2 contracts of the scanned-PDF dual-layer blueprint verification pipeline."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from opendatum.review.breaker import BreakerDecision
from opendatum.review.schemas import ReviewSeverity, ReviewVerdict, VerdictStatus


class BBox(BaseModel):
    """Axis-aligned box with coordinates normalized to 0..1 (origin top-left)."""

    model_config = ConfigDict(frozen=True)

    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> BBox:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("BBox requires x1 >= x0 and y1 >= y0")
        return self

    @classmethod
    def clamped(cls, x0: float, y0: float, x1: float, y1: float) -> BBox:
        def c(v: float) -> float:
            return min(1.0, max(0.0, v))

        a, b, c_, d = c(x0), c(y0), c(x1), c(y1)
        return cls(x0=min(a, c_), y0=min(b, d), x1=max(a, c_), y1=max(b, d))

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2)

    def contains_point(self, x: float, y: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1

    def intersection_area(self, other: BBox) -> float:
        w = min(self.x1, other.x1) - max(self.x0, other.x0)
        h = min(self.y1, other.y1) - max(self.y0, other.y0)
        return max(0.0, w) * max(0.0, h)

    def overlaps(self, other: BBox, min_ratio: float = 0.0) -> bool:
        """True if the intersection covers more than ``min_ratio`` of the smaller box."""
        inter = self.intersection_area(other)
        smaller = min(self.area, other.area)
        if inter <= 0.0:
            return False
        return smaller <= 0.0 or inter / smaller > min_ratio

    def union(self, other: BBox) -> BBox:
        return BBox(
            x0=min(self.x0, other.x0),
            y0=min(self.y0, other.y0),
            x1=max(self.x1, other.x1),
            y1=max(self.y1, other.y1),
        )


class NativeWord(BaseModel):
    """Layer A: one word of the PDF's native text layer."""

    text: str
    bbox: BBox


class PdfAnnotation(BaseModel):
    """Layer A: one PDF annotation / markup."""

    kind: str
    bbox: BBox
    content: str = ""
    stroke_color: tuple[float, ...] | None = None
    fill_color: tuple[float, ...] | None = None


class AnnotationDiffRegion(BaseModel):
    """Region whose pixels differ between the annotation-free base and the flattened page."""

    page_index: int = 0
    bbox: BBox
    changed_pixels: int
    mean_delta: float
    annotation_kinds: list[str] = Field(default_factory=list)


class RoiName(StrEnum):
    TITLE_BLOCK = "title_block"
    BOM_TABLE = "bom_table"


class RoiCrop(BaseModel):
    """Cropped region of interest, with the transform needed to get back to page coordinates."""

    name: RoiName
    bbox: BBox  # normalized page coordinates (original, un-deskewed frame)
    strategy: Literal["grid_contour", "quadrant_fallback"]
    png_bytes: bytes = Field(default=b"", exclude=True, repr=False)
    width_px: int
    height_px: int
    # crop rectangle inside the *deskewed* raster, in pixels
    origin_px: tuple[int, int]
    raster_size_px: tuple[int, int]
    # affine matrix (2x3, row-major) mapping deskewed raster pixels -> original raster pixels
    deskew_inverse: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)

    def local_to_page(self, local: BBox) -> BBox:
        """Convert a box normalized to this crop into normalized page coordinates."""
        raster_w, raster_h = self.raster_size_px
        a, b, tx, c, d, ty = self.deskew_inverse
        xs: list[float] = []
        ys: list[float] = []
        corners = (
            (local.x0, local.y0),
            (local.x1, local.y0),
            (local.x0, local.y1),
            (local.x1, local.y1),
        )
        for lx, ly in corners:
            px = self.origin_px[0] + lx * self.width_px
            py = self.origin_px[1] + ly * self.height_px
            ox = a * px + b * py + tx
            oy = c * px + d * py + ty
            xs.append(ox / raster_w)
            ys.append(oy / raster_h)
        return BBox.clamped(min(xs), min(ys), max(xs), max(ys))


class BlueprintPacket(BaseModel):
    """Proofreading package produced by ingestion (temporary draft material, never persisted)."""

    source_name: str
    source_sha256: str
    page_index: int = 0
    page_count: int = 1
    page_width_pt: float
    page_height_pt: float
    dpi: int
    has_native_text: bool
    native_words: list[NativeWord] = Field(default_factory=list)
    annotations: list[PdfAnnotation] = Field(default_factory=list)
    diff_regions: list[AnnotationDiffRegion] = Field(default_factory=list)
    skew_angle_deg: float = 0.0
    rois: list[RoiCrop] = Field(default_factory=list)

    def roi(self, name: RoiName) -> RoiCrop | None:
        return next((r for r in self.rois if r.name == name), None)

    def words_in(self, bbox: BBox) -> list[NativeWord]:
        """Native words whose centre lies inside ``bbox``."""
        return [w for w in self.native_words if bbox.contains_point(*w.bbox.center)]


class TitleBlockDraft(BaseModel):
    item_id: str | None = None
    major_rev: str | None = None
    minor_seq: int | None = None
    name: str | None = None
    material: str | None = None
    bbox: BBox | None = None


class BomRowDraft(BaseModel):
    find_no: int | None = None
    child_item_id: str | None = None
    name: str | None = None
    qty: float | None = None
    unit: str | None = None
    notes: str | None = None
    bbox: BBox | None = None
    stitched_from_overflow: bool = False


class RawExtractionResult(BaseModel):
    """What the Tier 2 VLM read from the ROI crops (before any deterministic repair)."""

    title_block: TitleBlockDraft
    bom_rows: list[BomRowDraft] = Field(default_factory=list)
    model_id: str = ""
    provider_family: str = ""
    cache_hit: bool = False
    tokens_spent: int = 0


class DeterministicIssue(BaseModel):
    issue_id: str
    rule_id: str
    severity: ReviewSeverity
    message: str
    node_ref: str
    fix: str = ""


class DeterministicReport(BaseModel):
    """Outcome of the four zero-LLM hard rules."""

    checked_rules: list[str]
    issues: list[DeterministicIssue] = Field(default_factory=list)
    stitched_rows: list[BomRowDraft] = Field(default_factory=list)
    masked_title_block: TitleBlockDraft
    masked_rows: list[BomRowDraft] = Field(default_factory=list)
    restricted_item_ids: list[str] = Field(default_factory=list)

    @property
    def has_blocker(self) -> bool:
        return any(i.severity == ReviewSeverity.BLOCKER for i in self.issues)

    def issues_for(self, rule_id: str) -> list[DeterministicIssue]:
        return [i for i in self.issues if i.rule_id == rule_id]


class AttemptRecord(BaseModel):
    """One extract -> guard -> review round."""

    attempt: int
    extra_prompt: str | None
    extraction: RawExtractionResult
    report: DeterministicReport
    verdict: ReviewVerdict
    breaker: BreakerDecisionModel


class BreakerDecisionModel(BaseModel):
    """Serializable mirror of :class:`opendatum.review.breaker.BreakerDecision`."""

    verdict: VerdictStatus
    consecutive_rejects: int
    retry_allowed: bool
    tripped: bool
    escalate_to_human: bool
    extra_prompt: str | None = None

    @classmethod
    def from_decision(cls, decision: BreakerDecision) -> BreakerDecisionModel:
        return cls(
            verdict=decision.verdict,
            consecutive_rejects=decision.consecutive_rejects,
            retry_allowed=decision.retry_allowed,
            tripped=decision.tripped,
            escalate_to_human=decision.escalate_to_human,
            extra_prompt=decision.extra_prompt,
        )


AttemptRecord.model_rebuild()


class BlueprintVerificationBundle(BaseModel):
    """Standardized output for the CLI and the single-file HTML report."""

    bundle_version: str = "1"
    source_name: str
    source_sha256: str
    light: Literal["green", "yellow", "red"]
    verdict: VerdictStatus
    escalate_to_human: bool
    circuit_breaker_tripped: bool
    packet: BlueprintPacket
    attempts: list[AttemptRecord]
    final_extraction: RawExtractionResult
    final_report: DeterministicReport
    final_verdict: ReviewVerdict

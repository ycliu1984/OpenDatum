"""Dual-layer PDF ingestion, OpenCV annotation-diff detection, deskew, and ROI cropping.

Layer A: PyMuPDF native text words + PDF annotations.
Layer B: High-DPI rendered pure base image (annots=False) vs flattened image (annots=True),
         OpenCV pixel-difference mask for covered / red-pen modifications, deskew, and
         grid-contour ROI cropping with standard engineering quadrant fallback.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
import pymupdf
from numpy.typing import NDArray

from opendatum.blueprint.schemas import (
    AnnotationDiffRegion,
    BBox,
    BlueprintPacket,
    NativeWord,
    PdfAnnotation,
    RoiCrop,
    RoiName,
)

DEFAULT_DPI = 180
DEFAULT_DIFF_THRESHOLD = 18
DEFAULT_MIN_DIFF_PIXELS = 12

# Standard engineering-drawing fallback quadrants (normalized 0..1)
FALLBACK_TITLE_BLOCK = BBox(x0=0.55, y0=0.72, x1=0.99, y1=0.99)
FALLBACK_BOM_TABLE = BBox(x0=0.50, y0=0.02, x1=0.99, y1=0.68)


def _norm_rect(rect: pymupdf.Rect, page_w: float, page_h: float) -> BBox:
    if page_w <= 0 or page_h <= 0:
        return BBox(x0=0.0, y0=0.0, x1=0.0, y1=0.0)
    return BBox.clamped(rect.x0 / page_w, rect.y0 / page_h, rect.x1 / page_w, rect.y1 / page_h)


def _pixmap_to_rgb(pix: pymupdf.Pixmap) -> NDArray[np.uint8]:
    arr: NDArray[np.uint8] = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n
    )
    if pix.n == 4:
        return np.asarray(cv2.cvtColor(arr, cv2.COLOR_RGBA2RGB), dtype=np.uint8)
    return arr.copy()


def _extract_layer_a(
    page: pymupdf.Page, page_w: float, page_h: float
) -> tuple[list[NativeWord], list[PdfAnnotation]]:
    words: list[NativeWord] = []
    for raw in page.get_text("words"):
        x0, y0, x1, y1 = float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3])
        text = str(raw[4])
        cleaned = text.strip()
        if not cleaned:
            continue
        words.append(
            NativeWord(
                text=cleaned,
                bbox=BBox.clamped(x0 / page_w, y0 / page_h, x1 / page_w, y1 / page_h),
            )
        )

    annotations: list[PdfAnnotation] = []
    annots = page.annots()
    if annots is not None:
        for annot in annots:
            kind = str(annot.type[1]) if annot.type and len(annot.type) > 1 else "Unknown"
            colors = annot.colors or {}
            stroke_raw = colors.get("stroke")
            fill_raw = colors.get("fill")
            stroke = tuple(float(c) for c in stroke_raw) if stroke_raw else None
            fill = tuple(float(c) for c in fill_raw) if fill_raw else None
            info = annot.info or {}
            annotations.append(
                PdfAnnotation(
                    kind=kind,
                    bbox=_norm_rect(annot.rect, page_w, page_h),
                    content=str(info.get("content") or ""),
                    stroke_color=stroke,
                    fill_color=fill,
                )
            )
    return words, annotations


def detect_annotation_diff_regions(
    base_rgb: NDArray[np.uint8],
    flat_rgb: NDArray[np.uint8],
    annotations: list[PdfAnnotation],
    *,
    page_index: int = 0,
    pixel_threshold: int = DEFAULT_DIFF_THRESHOLD,
    min_pixels: int = DEFAULT_MIN_DIFF_PIXELS,
) -> list[AnnotationDiffRegion]:
    """Detect regions modified by annotations via OpenCV absdiff + morphological grouping."""
    h, w = base_rgb.shape[:2]
    diff = np.asarray(cv2.absdiff(base_rgb, flat_rgb), dtype=np.uint8)
    max_delta: NDArray[np.uint8] = np.asarray(diff.max(axis=2), dtype=np.uint8)
    mask: NDArray[np.uint8] = (max_delta > pixel_threshold).astype(np.uint8) * 255
    if not np.any(mask):
        return []

    # Group strokes within the same modified cell into one coherent region.
    k_w = max(9, int(round(w * 0.014)))
    k_h = max(9, int(round(h * 0.014)))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k_w, k_h))
    grouped = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    grouped = cv2.dilate(grouped, kernel, iterations=1)

    contours, _ = cv2.findContours(grouped, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions: list[AnnotationDiffRegion] = []
    for contour in contours:
        x, y, cw, ch = cv2.boundingRect(contour)
        roi_mask = mask[y : y + ch, x : x + cw] > 0
        changed = int(np.count_nonzero(roi_mask))
        if changed < min_pixels:
            continue
        roi_delta = max_delta[y : y + ch, x : x + cw]
        mean_delta = float(roi_delta[roi_mask].mean())
        bbox = BBox.clamped(x / w, y / h, (x + cw) / w, (y + ch) / h)
        matched_kinds = sorted({a.kind for a in annotations if bbox.overlaps(a.bbox)})
        regions.append(
            AnnotationDiffRegion(
                page_index=page_index,
                bbox=bbox,
                changed_pixels=changed,
                mean_delta=round(mean_delta, 2),
                annotation_kinds=matched_kinds,
            )
        )
    regions.sort(key=lambda r: (r.bbox.y0, r.bbox.x0))
    return regions


def estimate_skew_angle(rgb: NDArray[np.uint8]) -> float:
    """Estimate small drawing skew in degrees within [-15, 15] using Hough line segments."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    h, w = gray.shape[:2]
    min_len = max(40, int(min(h, w) * 0.12))
    lines = cv2.HoughLinesP(
        edges, 1, np.pi / 180.0, threshold=80, minLineLength=min_len, maxLineGap=10
    )
    if lines is None:
        return 0.0

    angles: list[float] = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        dx, dy = int(x2) - int(x1), int(y2) - int(y1)
        if dx == 0 and dy == 0:
            continue
        deg = math.degrees(math.atan2(dy, dx))
        # Fold near-vertical lines onto near-horizontal offset.
        if abs(deg) > 45.0:
            deg = deg - 90.0 if deg > 0 else deg + 90.0
        if -15.0 <= deg <= 15.0:
            angles.append(deg)
    if not angles:
        return 0.0
    median = float(np.median(angles))
    return 0.0 if abs(median) < 0.25 else round(median, 3)


def deskew_image(
    rgb: NDArray[np.uint8],
) -> tuple[NDArray[np.uint8], float, tuple[float, float, float, float, float, float]]:
    """Deskew ``rgb`` when skew >= 0.25 deg; return (deskewed, angle_deg, inverse_2x3)."""
    angle = estimate_skew_angle(rgb)
    if angle == 0.0:
        return rgb, 0.0, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)

    h, w = rgb.shape[:2]
    center = (w / 2.0, h / 2.0)
    rot = cv2.getRotationMatrix2D(center, angle, 1.0)
    deskewed: NDArray[np.uint8] = np.asarray(
        cv2.warpAffine(
            rgb,
            rot,
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(255, 255, 255),
        ),
        dtype=np.uint8,
    )
    inv = cv2.invertAffineTransform(rot)
    inv_tuple = (
        float(inv[0, 0]),
        float(inv[0, 1]),
        float(inv[0, 2]),
        float(inv[1, 0]),
        float(inv[1, 1]),
        float(inv[1, 2]),
    )
    return deskewed, angle, inv_tuple


def _detect_grid_boxes(rgb: NDArray[np.uint8]) -> list[tuple[int, int, int, int]]:
    """Find pixel bounding boxes (x, y, cw, ch) of ruled tables/title blocks via OpenCV."""
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    _, binary = cv2.threshold(gray, 220, 255, cv2.THRESH_BINARY_INV)

    h_len = max(25, w // 35)
    v_len = max(20, h // 35)
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len))

    horiz = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel)
    vert = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel)

    # Suppress outermost page border (within 2.5% of each edge) so interior tables stay distinct.
    margin_x = max(8, int(w * 0.025))
    margin_y = max(8, int(h * 0.025))
    for mask in (horiz, vert):
        mask[:margin_y, :] = 0
        mask[h - margin_y :, :] = 0
        mask[:, :margin_x] = 0
        mask[:, w - margin_x :] = 0

    # Dilate slightly before computing intersections to handle 1px line offsets.
    join_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    intersections = cv2.bitwise_and(cv2.dilate(horiz, join_kernel), cv2.dilate(vert, join_kernel))
    grid = cv2.dilate(cv2.bitwise_or(horiz, vert), join_kernel)

    contours, _ = cv2.findContours(grid, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes: list[tuple[int, int, int, int]] = []
    for contour in contours:
        x, y, cw, ch = cv2.boundingRect(contour)
        if cw < w * 0.12 or ch < h * 0.06:
            continue
        if cw > w * 0.85 and ch > h * 0.85:
            continue
        # Count distinct grid intersections inside this candidate box.
        roi_inter = intersections[y : y + ch, x : x + cw]
        num_labels, _ = cv2.connectedComponents(roi_inter)
        if num_labels - 1 >= 6:  # at least a 2x3 or 3x2 ruled grid
            boxes.append((x, y, cw, ch))
    return boxes


def _encode_png(rgb: NDArray[np.uint8]) -> bytes:
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".png", bgr)
    if not ok:
        raise RuntimeError("OpenCV failed to encode ROI crop as PNG.")
    return bytes(buf.tobytes())


def _build_roi_crop(
    deskewed_rgb: NDArray[np.uint8],
    name: RoiName,
    rect_px: tuple[int, int, int, int],
    strategy: Literal["grid_contour", "quadrant_fallback"],
    deskew_inverse: tuple[float, float, float, float, float, float],
    *,
    pad_px: int = 6,
) -> RoiCrop:
    h, w = deskewed_rgb.shape[:2]
    x, y, cw, ch = rect_px
    x0 = max(0, x - pad_px)
    y0 = max(0, y - pad_px)
    x1 = min(w, x + cw + pad_px)
    y1 = min(h, y + ch + pad_px)
    crop = deskewed_rgb[y0:y1, x0:x1]
    crop_h, crop_w = crop.shape[:2]
    png_bytes = _encode_png(crop)

    # Compute normalized bounding box in original page frame via the inverse deskew matrix.
    provisional = RoiCrop(
        name=name,
        bbox=BBox(x0=0.0, y0=0.0, x1=1.0, y1=1.0),
        strategy=strategy,
        png_bytes=png_bytes,
        width_px=crop_w,
        height_px=crop_h,
        origin_px=(x0, y0),
        raster_size_px=(w, h),
        deskew_inverse=deskew_inverse,
    )
    page_bbox = provisional.local_to_page(BBox(x0=0.0, y0=0.0, x1=1.0, y1=1.0))
    return provisional.model_copy(update={"bbox": page_bbox})


def extract_rois(
    deskewed_rgb: NDArray[np.uint8],
    deskew_inverse: tuple[float, float, float, float, float, float],
) -> list[RoiCrop]:
    """Locate and crop the Title Block and BOM Table ROIs (grid contour + quadrant fallback)."""
    h, w = deskewed_rgb.shape[:2]
    candidates = _detect_grid_boxes(deskewed_rgb)

    title_box: tuple[int, int, int, int] | None = None
    bom_box: tuple[int, int, int, int] | None = None

    # Title block sits in the bottom-right quadrant; BOM table sits in the upper-right / right half.
    tb_candidates = [
        box
        for box in candidates
        if (box[0] + box[2] / 2) / w >= 0.45 and (box[1] + box[3] / 2) / h >= 0.65
    ]
    if tb_candidates:
        title_box = max(tb_candidates, key=lambda b: b[2] * b[3])

    bom_candidates = [
        box
        for box in candidates
        if box != title_box
        and (box[0] + box[2] / 2) / w >= 0.40
        and (box[1] + box[3] / 2) / h < 0.70
    ]
    if bom_candidates:
        bom_box = max(bom_candidates, key=lambda b: b[2] * b[3])

    rois: list[RoiCrop] = []
    if title_box is not None:
        rois.append(
            _build_roi_crop(
                deskewed_rgb, RoiName.TITLE_BLOCK, title_box, "grid_contour", deskew_inverse
            )
        )
    else:
        fb = FALLBACK_TITLE_BLOCK
        fb_px = (int(fb.x0 * w), int(fb.y0 * h), int(fb.width * w), int(fb.height * h))
        rois.append(
            _build_roi_crop(
                deskewed_rgb,
                RoiName.TITLE_BLOCK,
                fb_px,
                "quadrant_fallback",
                deskew_inverse,
                pad_px=0,
            )
        )

    if bom_box is not None:
        rois.append(
            _build_roi_crop(
                deskewed_rgb, RoiName.BOM_TABLE, bom_box, "grid_contour", deskew_inverse
            )
        )
    else:
        fb = FALLBACK_BOM_TABLE
        fb_px = (int(fb.x0 * w), int(fb.y0 * h), int(fb.width * w), int(fb.height * h))
        rois.append(
            _build_roi_crop(
                deskewed_rgb,
                RoiName.BOM_TABLE,
                fb_px,
                "quadrant_fallback",
                deskew_inverse,
                pad_px=0,
            )
        )
    return rois


def ingest_pdf(
    source: Path | bytes,
    *,
    source_name: str | None = None,
    page_index: int = 0,
    dpi: int = DEFAULT_DPI,
) -> BlueprintPacket:
    """Ingest a PDF blueprint into a dual-layer :class:`BlueprintPacket`."""
    if isinstance(source, Path):
        pdf_bytes = source.read_bytes()
        resolved_name = source_name or source.name
    else:
        pdf_bytes = source
        resolved_name = source_name or "blueprint.pdf"

    source_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        page_count = len(doc)
        if page_index < 0 or page_index >= page_count:
            raise IndexError(f"page_index {page_index} out of range for {page_count}-page PDF.")
        page = doc[page_index]
        page_w = float(page.rect.width)
        page_h = float(page.rect.height)

        native_words, annotations = _extract_layer_a(page, page_w, page_h)

        # Layer B: pure base without annotations vs flattened full page with annotations.
        base_pix = page.get_pixmap(dpi=dpi, annots=False, colorspace=pymupdf.csRGB)
        flat_pix = page.get_pixmap(dpi=dpi, annots=True, colorspace=pymupdf.csRGB)
        base_rgb = _pixmap_to_rgb(base_pix)
        flat_rgb = _pixmap_to_rgb(flat_pix)
    finally:
        doc.close()

    diff_regions = detect_annotation_diff_regions(
        base_rgb, flat_rgb, annotations, page_index=page_index
    )
    deskewed_rgb, skew_angle, deskew_inverse = deskew_image(flat_rgb)
    rois = extract_rois(deskewed_rgb, deskew_inverse)

    return BlueprintPacket(
        source_name=resolved_name,
        source_sha256=source_sha256,
        page_index=page_index,
        page_count=page_count,
        page_width_pt=page_w,
        page_height_pt=page_h,
        dpi=dpi,
        has_native_text=bool(native_words),
        native_words=native_words,
        annotations=annotations,
        diff_regions=diff_regions,
        skew_angle_deg=skew_angle,
        rois=rois,
    )

"""Decide when a page is a picture with a little text on it (cover, part
opener, chapter opener) rather than text with pictures in it.

Such a page is kept whole in the Markdown: the full page image first, then the
OCR text under it. Two measures feed the decision:

* ``text_area_ratio`` — the share of the page covered by text blocks (layout
  bboxes), so the "text is at most 15 % of the page" rule is literal;
* graphic coverage — either the share covered by figure blocks or, because a
  dark page background is not a figure block to the layout model, the share
  of pixels that are not near-white.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

#: Text blocks may cover at most this share of the page.
FULL_PAGE_TEXT_MAX_RATIO = 0.15
#: Figure blocks covering at least this share make the page a picture page.
FULL_PAGE_FIGURE_MIN_RATIO = 0.5
#: Pixels that are not near-white covering at least this share do too (a text
#: page is ~0.05-0.12; a dark opener in a viewer with white margins ~0.58).
FULL_PAGE_INK_MIN_RATIO = 0.45
#: A pixel is "ink" when its brightest channel is below this (0-255).
INK_LEVEL = 225
#: Saved page images are scaled down to this width at most.
FULL_PAGE_IMAGE_MAX_WIDTH = 1600
FULL_PAGE_IMAGE_QUALITY = 85

FIGURE_TYPES = frozenset({"Picture", "Figure", "FigureGroup", "PictureGroup"})
#: Reader chrome is neither text nor figure for this decision.
IGNORED_TYPES = frozenset({"PageHeader", "PageFooter", "PageNumber"})


def _area(bbox: Iterable[float]) -> float:
    x0, y0, x1, y1 = (float(v) for v in list(bbox)[:4])
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def page_area(chunks: list[dict], page_size: tuple[float, float] | None) -> float:
    """Area the ratios are measured against: ``page_size`` when the layout
    bboxes fit inside it, else the union of all bboxes (units unknown)."""
    boxes = [c["bbox"] for c in chunks if c.get("bbox")]
    if page_size and page_size[0] > 0 and page_size[1] > 0:
        w, h = page_size
        if all(float(b[2]) <= w * 1.05 and float(b[3]) <= h * 1.05 for b in boxes):
            return float(w) * float(h)
    if not boxes:
        return 0.0
    x0 = min(float(b[0]) for b in boxes)
    y0 = min(float(b[1]) for b in boxes)
    x1 = max(float(b[2]) for b in boxes)
    y1 = max(float(b[3]) for b in boxes)
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def block_area_ratios(
    chunks: list[dict], page_size: tuple[float, float] | None = None
) -> tuple[float, float]:
    """(text ratio, figure ratio) of the page area covered by layout blocks."""
    total = page_area(chunks, page_size)
    if total <= 0:
        return 0.0, 0.0
    text = 0.0
    figure = 0.0
    for c in chunks:
        if not c.get("bbox"):
            continue
        kind = str(c.get("block_type") or "")
        if kind in IGNORED_TYPES:
            continue
        if kind in FIGURE_TYPES:
            figure += _area(c["bbox"])
        else:
            text += _area(c["bbox"])
    return min(1.0, text / total), min(1.0, figure / total)


def ink_coverage(image: Any, *, sample: int = 160) -> float:
    """Share of pixels that are not near-white, on a thumbnail (fast enough
    to run on every page). ``image`` is a PIL image or a path."""
    from PIL import Image, ImageChops

    im = Image.open(image) if isinstance(image, (str, Path)) else image
    thumb = im.convert("RGB")
    thumb.thumbnail((sample, sample))
    # Brightest channel per pixel: white paper stays white, any colour or
    # dark background counts as graphic.
    r, g, b = thumb.split()
    brightest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    hist = brightest.histogram()
    total = sum(hist)
    if not total:
        return 0.0
    return sum(hist[:INK_LEVEL]) / total


def is_full_page_image(
    chunks: list[dict],
    *,
    page_size: tuple[float, float] | None = None,
    ink: float | None = None,
) -> tuple[bool, dict[str, float]]:
    """True when the page should be kept as one image with its text under it.

    Text blocks cover at most ``FULL_PAGE_TEXT_MAX_RATIO`` of the page and the
    graphics cover most of it: figure blocks ≥ ``FULL_PAGE_FIGURE_MIN_RATIO``
    or non-white pixels ≥ ``FULL_PAGE_INK_MIN_RATIO`` (``ink`` from
    :func:`ink_coverage`; skipped when None)."""
    text_ratio, figure_ratio = block_area_ratios(chunks, page_size)
    stats = {"text_ratio": round(text_ratio, 3), "figure_ratio": round(figure_ratio, 3)}
    if ink is not None:
        stats["ink_ratio"] = round(float(ink), 3)
    if text_ratio > FULL_PAGE_TEXT_MAX_RATIO:
        return False, stats
    graphic = figure_ratio >= FULL_PAGE_FIGURE_MIN_RATIO or (
        ink is not None and float(ink) >= FULL_PAGE_INK_MIN_RATIO
    )
    return graphic, stats


def full_page_image_name(page_num: int) -> str:
    return f"page_{int(page_num):04d}.jpg"


def save_full_page_image(image: Any, assets_dir: Path, page_num: int, *, trim=None) -> str:
    """Write the page as ``assets/page_NNNN.jpg`` (trimmed by ``trim`` when
    given, scaled to at most ``FULL_PAGE_IMAGE_MAX_WIDTH``); return the path
    relative to the Markdown file."""
    from PIL import Image

    from core.datalab_ocr import ASSETS_DIRNAME

    im = Image.open(image) if isinstance(image, (str, Path)) else image
    with im.convert("RGB") as rgb:
        out = rgb
        if trim is not None and getattr(trim, "is_active", lambda: False)():
            from core.image_pdf import crop_image_by_trim_ratios

            out = crop_image_by_trim_ratios(rgb, trim)
        if out.width > FULL_PAGE_IMAGE_MAX_WIDTH:
            ratio = FULL_PAGE_IMAGE_MAX_WIDTH / out.width
            out = out.resize((FULL_PAGE_IMAGE_MAX_WIDTH, int(out.height * ratio)))
        assets_dir = Path(assets_dir)
        assets_dir.mkdir(parents=True, exist_ok=True)
        name = full_page_image_name(page_num)
        out.save(assets_dir / name, "JPEG", quality=FULL_PAGE_IMAGE_QUALITY, optimize=True)
    return f"{ASSETS_DIRNAME}/{name}"


def full_page_sections(sections: list[dict[str, str]], image_rel_path: str, page_num: int) -> list[dict[str, str]]:
    """The page image first, then the text sections; the figure crops are
    dropped because the page image already shows them."""
    kept = [s for s in sections if s.get("type") != "figure"]
    return [{"type": "figure", "text": f"![p.{int(page_num)}]({image_rel_path})"}] + kept

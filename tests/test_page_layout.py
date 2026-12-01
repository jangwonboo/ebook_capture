"""Picture-dominant pages (cover, part / chapter opener) are kept whole."""

from __future__ import annotations

from PIL import Image, ImageDraw

from core import datalab_ocr as dl
from core import page_layout as pl


def _opener_image(w: int = 400, h: int = 600) -> Image.Image:
    """Dark book page in a viewer with white margins, like an Aladin capture."""
    im = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(im).rectangle([40, 40, w - 40, h - 40], fill=(40, 10, 60))
    return im


def _text_image(w: int = 400, h: int = 600) -> Image.Image:
    im = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(im)
    for y in range(60, h - 60, 24):
        d.rectangle([50, y, w - 50, y + 2], fill="black")  # text lines (~8 % ink)
    return im


def test_ink_coverage_separates_dark_opener_from_text_page() -> None:
    assert pl.ink_coverage(_opener_image()) > pl.FULL_PAGE_INK_MIN_RATIO
    assert pl.ink_coverage(_text_image()) < 0.3


def test_part_opener_by_figure_block() -> None:
    chunks = [
        {"block_type": "Picture", "html": "", "bbox": [20, 20, 380, 580]},
        {"block_type": "SectionHeader", "html": "<h1>PART 1</h1>", "bbox": [150, 80, 250, 110]},
        {"block_type": "SectionHeader", "html": "<h2>간파</h2>", "bbox": [160, 160, 240, 200]},
    ]
    full, stats = pl.is_full_page_image(chunks, page_size=(400, 600))
    assert full and stats["figure_ratio"] > 0.8 and stats["text_ratio"] < 0.05


def test_chapter_opener_by_ink_when_background_is_not_a_figure_block() -> None:
    # Datalab only crops the ornaments; the dark page itself is not a Picture.
    chunks = [
        {"block_type": "Picture", "html": "", "bbox": [100, 60, 300, 110]},
        {"block_type": "SectionHeader", "html": "<h1>손자의 부전승</h1>", "bbox": [120, 150, 280, 180]},
        {"block_type": "Text", "html": "<p>이긴 뒤에 싸우는 자가 이긴다</p>", "bbox": [120, 190, 280, 205]},
        {"block_type": "Text", "html": "<p>이 책은 싸움의 책이다.</p>", "bbox": [80, 420, 320, 460]},
    ]
    assert pl.is_full_page_image(chunks, page_size=(400, 600))[0] is False
    full, stats = pl.is_full_page_image(chunks, page_size=(400, 600), ink=0.58)
    assert full and stats["ink_ratio"] == 0.58


def test_text_page_with_a_large_figure_stays_split() -> None:
    chunks = [
        {"block_type": "Picture", "html": "", "bbox": [20, 20, 380, 330]},
        {"block_type": "Text", "html": "<p>본문</p>", "bbox": [20, 340, 380, 580]},
    ]
    assert pl.is_full_page_image(chunks, page_size=(400, 600), ink=0.6)[0] is False


def test_page_structure_keeps_picture_page_whole(tmp_path) -> None:
    import base64
    import io

    buf = io.BytesIO()
    Image.new("RGB", (120, 80), "grey").save(buf, "PNG")
    crop = base64.b64encode(buf.getvalue()).decode()
    chunks = [
        {"block_type": "Picture", "html": "", "bbox": [100, 60, 300, 110],
         "images": {"_page_0_Picture_1.png": crop}},
        {"block_type": "SectionHeader", "html": "<h1>손자의 부전승</h1>", "bbox": [120, 150, 280, 180]},
        {"block_type": "Text", "html": "<p>이 책은 싸움의 책이다.</p>", "bbox": [80, 420, 320, 460]},
    ]
    assets = tmp_path / "assets"
    page = dl.chunks_to_page_structure(chunks, 19, assets, page_image=_opener_image())
    assert page["full_page_image"] == "assets/page_0019.jpg"
    assert (assets / "page_0019.jpg").is_file()
    # page image first, then text; the ornament crop is not repeated.
    assert page["sections"][0] == {"type": "figure", "text": "![p.19](assets/page_0019.jpg)"}
    assert [s["type"] for s in page["sections"][1:]] == ["caption", "body"]  # heading under a figure
    assert page["layout"]["ink_ratio"] > 0.45
    # a rebuild from blocks_raw keeps the decision without the image
    rebuilt = dl.rebuild_page_structure(page)
    assert rebuilt["sections"] == page["sections"]

    text_page = dl.chunks_to_page_structure(
        [{"block_type": "Text", "html": "<p>본문</p>", "bbox": [20, 20, 380, 580]}],
        20, assets, page_image=_text_image(),
    )
    assert "full_page_image" not in text_page
    assert text_page["sections"] == [{"type": "body", "text": "본문"}]


def test_full_page_image_is_trimmed_and_scaled(tmp_path) -> None:
    from core.config import PdfTrim

    rel = pl.save_full_page_image(
        Image.new("RGB", (2000, 1000), "white"), tmp_path, 3, trim=PdfTrim(top=0.1, bottom=0.1)
    )
    assert rel == "assets/page_0003.jpg"
    with Image.open(tmp_path / "page_0003.jpg") as im:
        assert im.width == pl.FULL_PAGE_IMAGE_MAX_WIDTH
        assert im.height == 640  # 800 of 1000 rows kept, then scaled by 0.8

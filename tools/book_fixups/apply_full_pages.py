"""Retrofit picture-dominant pages (cover, part / chapter openers) into an
already assembled book: the whole page image goes in, the Datalab crops of
that page go out, the OCR text stays under the image.

usage: python apply_full_pages.py <md> <pdf> <ocr.txt> [--apply]
Without .ocr.json the decision uses the PDF page pixels (ink coverage) and the
OCR text length of the page as a stand-in for text area.
"""
from __future__ import annotations

import io
import re
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).parent))

import fitz  # noqa: E402
from PIL import Image  # noqa: E402

import fix_books as fb  # noqa: E402
from core import page_layout as pl  # noqa: E402

INK_FULL = pl.FULL_PAGE_INK_MIN_RATIO      # 0.45: dark page in the viewer
INK_COVER = 0.25                           # lighter covers with little text
CHARS_FULL = 0.80                          # of the median text page
CHARS_COVER = 0.50


def page_chars(chunks: list[str]) -> int:
    return sum(len(c) for c in chunks if not c.startswith("!["))


def embedded_page_image(doc, index: int) -> Image.Image:
    infos = doc[index].get_images(full=True)
    if infos:
        data = doc.extract_image(infos[0][0])["image"]
        im = Image.open(io.BytesIO(data))
        im.load()
        return im
    pix = doc[index].get_pixmap(dpi=150)
    return Image.open(io.BytesIO(pix.tobytes("png")))


def find_anchor_span(blocks, chunks: list[str], cursor: int) -> list[int]:
    """Indexes of the md blocks holding this page's text. The first chunk is
    searched forward from ``cursor``; later chunks only just after it. Among
    several containing blocks the one closest in length wins, so a short
    title does not land on a long paragraph that quotes it."""
    j0 = None
    idxs: list[int] = []
    for ch in chunks:
        k = fb.norm(ch)
        if len(k) < 4:
            continue
        lo = max(0, cursor - 5) if j0 is None else j0
        hi = min(len(blocks), cursor + 800 if j0 is None else j0 + 40)
        cands = []
        for j in range(lo, hi):
            b = blocks[j]
            if b.is_image or not b.key:
                continue
            bk = b.key
            if k == bk or (len(k) >= 8 and k[:40] in bk) or (len(bk) >= 8 and bk[:40] in k):
                cands.append(j)
        if not cands:
            continue
        j = min(cands, key=lambda j: (abs(len(blocks[j].key) - len(k)), j))
        if j0 is None:
            j0 = j
        idxs.append(j)
    return idxs


def main() -> None:
    md_path, pdf_path, ocr_path = (Path(a) for a in sys.argv[1:4])
    apply = "--apply" in sys.argv
    assets_dir = md_path.parent / "assets"

    text = md_path.read_text(encoding="utf-8")
    m = re.match(r"^(.*?\n---\n\n)(.*)$", text[text.index("## 목차"):], re.S)
    head = text[: text.index("## 목차")] + m.group(1)
    blocks = fb.split_blocks(m.group(2))

    pages = fb.load_pages(ocr_path)
    title_key = fb.norm(md_path.stem.split("_")[0])
    chars = {n: page_chars([c for c in ch if fb.norm(c) != title_key]) for n, ch in pages.items()}
    median = statistics.median([c for c in chars.values() if c > 0])

    doc = fitz.open(str(pdf_path))
    selected: list[tuple[int, float, int]] = []
    for i in range(len(doc)):
        n = i + 1
        thumb = Image.open(io.BytesIO(doc[i].get_pixmap(dpi=30).tobytes("png")))
        ink = pl.ink_coverage(thumb)
        c = chars.get(n, 0)
        if (ink >= INK_FULL and c <= CHARS_FULL * median) or (ink >= INK_COVER and c <= CHARS_COVER * median):
            selected.append((n, ink, c))
    print(f"median chars/page={median}; picture pages: {len(selected)}")

    log: list[str] = []
    owned: set[int] = set()  # id(block) already covered by a page image
    cursor = 0
    inserted = 0
    for n, ink, c in selected:
        raw = pages[n]
        if any(m in ch for ch in raw for m in fb.END_OVERLAY):
            log.append(f"  p{n}: end-of-book overlay page -> skipped")
            continue
        chunks = [ch for ch in raw if fb.norm(ch) != title_key and not ch.startswith("![")]
        idxs = find_anchor_span(blocks, chunks, cursor)
        if not idxs:
            log.append(f"  p{n}: no text anchor (ink={ink:.2f}, chars={c}) -> skipped")
            continue
        start, end = min(idxs), max(idxs)
        if any(id(blocks[j]) in owned for j in idxs):
            log.append(f"  p{n}: same page as an earlier capture -> skipped")
            continue
        # drop this page's figure crops: the run right before, inside, and right after its text
        remove = set()
        j = start - 1
        while j >= 0 and blocks[j].is_image and id(blocks[j]) not in owned:
            remove.add(j)
            j -= 1
        for j in range(start, end + 1):
            if blocks[j].is_image:
                remove.add(j)
        j = end + 1
        trailing = 0
        while j < len(blocks) and blocks[j].is_image and trailing < 2:
            remove.add(j)
            trailing += 1
            j += 1
        rel = pl.save_full_page_image(embedded_page_image(doc, n - 1), assets_dir, n) if apply else f"assets/{pl.full_page_image_name(n)}"
        img = fb.Block(f"![p.{n}]({rel})", page=n, inserted=True)
        for j in range(start, end + 1):
            owned.add(id(blocks[j]))
        owned.add(id(img))
        # keep an h2 (PART / chapter rule) as the first block; the image goes under it
        at = start + 1 if (blocks[start].is_heading and blocks[start].level == 2) else start
        at -= sum(1 for j in remove if j < at)
        blocks = [b for j, b in enumerate(blocks) if j not in remove]
        blocks.insert(at, img)
        cursor = at
        inserted += 1
        after = blocks[at + 1].text[:30] if at + 1 < len(blocks) else ""
        before = blocks[at - 1].text[:30] if at > 0 else ""
        log.append(f"  p{n}: ink={ink:.2f} chars={c:4d} crops-={len(remove)}  {before!r} | IMG | {after!r}")

    out = head + "\n\n".join(b.text for b in blocks) + "\n"
    print("\n".join(log))
    print(f"inserted page images: {inserted}")
    if apply:
        backup = Path(__file__).with_name(md_path.name + ".bak2")
        shutil.copy2(md_path, backup)
        md_path.write_text(out, encoding="utf-8", newline="\n")
        print(f"written {md_path} (backup {backup})")
    else:
        preview = Path(__file__).with_name(md_path.stem + ".fullpage.preview.md")
        preview.write_text(out, encoding="utf-8", newline="\n")
        print(f"preview -> {preview}")


if __name__ == "__main__":
    main()

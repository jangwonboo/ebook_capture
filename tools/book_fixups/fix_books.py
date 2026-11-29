"""Repair assembled ebook markdown: restore pages dropped behind the viewer menu
overlay, remove duplicated page captures, and normalise the heading hierarchy
(PART -> h2, titles under it -> h3, boxes stay h4). Regenerates the TOC.

usage: python fix_books.py <md> <ocr.txt> [--apply]
"""
from __future__ import annotations

import difflib
import re
import shutil
import sys
import unicodedata
from pathlib import Path

UI_LINES = {
    "책장", "목차", "독서노트", "검색", "설정", "이전", "다음", "맑음", "[HEADER]",
    "- □ X", "- □ ×", "-□×", "□", "×", "X", "구름많음", "흐림", "비",
}
UI_RE = [
    re.compile(r"^\d+\s*/\s*\d+$"),
    re.compile(r"^-?\d+°C$"),
    re.compile(r"^-?\d+°C\s*(맑음|흐림|구름많음|비)$"),
    re.compile(r"^세계.학전집\s*[:：]"),
    re.compile(r"^Q\s*검색"),
    re.compile(r"^.{0,4}검색.{0,4}설정.{0,4}$"),
    re.compile(r"^[-•·□×X\s]+$"),
]
END_OVERLAY = ("마지막 페이지 입니다", "첫 페이지로 >", "책장으로 >", "다음 권 구매하기 >", "평점을 남겨 주세요")
TERMINAL = tuple(".?!”」』)]…*")
TOP_LEVEL = {"PROLOGUE", "EPILOGUE", "부록"}
BOX_TITLES = {"INSIGHT", "리허설"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"[\s\W_]+", "", s).lower()


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text.strip().lower())
    slug = re.sub(r"[^\w\s-]", "", normalized, flags=re.UNICODE)
    slug = re.sub(r"[\s_]+", "-", slug).strip("-")
    return slug or "section"


class Block:
    def __init__(self, text: str, page: int | None = None, inserted: bool = False):
        self.text = text.strip("\n")
        self.page = page
        self.inserted = inserted

    @property
    def is_image(self) -> bool:
        return self.text.startswith("![")

    @property
    def is_heading(self) -> bool:
        return bool(re.match(r"^#{1,6} ", self.text))

    @property
    def level(self) -> int:
        m = re.match(r"^(#{1,6}) ", self.text)
        return len(m.group(1)) if m else 0

    @property
    def title(self) -> str:
        return re.sub(r"^#{1,6} ", "", self.text).strip()

    @property
    def key(self) -> str:
        return "IMG" if self.is_image else norm(self.text)

    def __repr__(self) -> str:
        return f"<{self.text[:40]!r} p{self.page}>"


def split_blocks(body: str) -> list[Block]:
    return [Block(c) for c in re.split(r"\n\s*\n", body.strip("\n")) if c.strip()]


def similar(a: Block, b: Block) -> bool:
    if a.is_image or b.is_image:
        return a.is_image and b.is_image
    ka, kb = a.key, b.key
    if ka == kb:
        return True
    if not ka or not kb:
        return False
    if abs(len(ka) - len(kb)) > max(8, 0.2 * max(len(ka), len(kb))):
        return False
    return difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.85


# --------------------------------------------------------------------------- OCR pages
def load_pages(path: Path) -> dict[int, list[str]]:
    text = path.read_text(encoding="utf-8")
    parts = re.split(r"^=== page (\d+) ===\n", text, flags=re.M)
    pages: dict[int, list[str]] = {}
    for i in range(1, len(parts), 2):
        chunks = []
        for raw in re.split(r"\n\s*\n", parts[i + 1]):
            lines = [ln.strip() for ln in raw.split("\n")]
            lines = [ln for ln in lines if ln and not is_ui_line(ln)]
            if not lines:
                continue
            lines = [re.sub(r"^[•·]\s*", "- ", ln) for ln in lines]
            if lines[0].startswith("- ") or lines[0].startswith("!["):
                chunks.append("\n".join(lines) if all(l.startswith("- ") for l in lines) else " ".join(lines))
            else:
                chunks.append(" ".join(lines))
        pages[int(parts[i])] = chunks
    return pages


UI_WORDS = {"책장", "목차", "독서노트", "검색", "설정", "이전", "다음", "맑음", "흐림", "구름많음", "비"}


def is_ui_line(line: str) -> bool:
    if line in UI_LINES:
        return True
    if len(line) <= 20:
        words = re.findall(r"[가-힣]+", line)
        if words and all(w in UI_WORDS for w in words):
            return True
    return any(r.match(line) for r in UI_RE)


def page_is_overlay(path: Path) -> set[int]:
    text = path.read_text(encoding="utf-8")
    parts = re.split(r"^=== page (\d+) ===\n", text, flags=re.M)
    return {int(parts[i]) for i in range(1, len(parts), 2) if parts[i + 1].lstrip().startswith("[HEADER]")}


# --------------------------------------------------------------------------- restore
def find_block(blocks: list[Block], chunk: str, start: int = 0) -> int | None:
    k = norm(chunk)
    if len(k) < 12:
        return None
    probe = k[:50]
    for i in range(start, len(blocks)):
        if probe in blocks[i].key:
            return i
    return None


def format_inserted(chunks: list[str], book_title_key: str, h2_names: set[str]) -> list[str]:
    """Turn cleaned OCR chunks of one page into markdown blocks."""
    out: list[str] = []
    i = 0
    while i < len(chunks):
        c = chunks[i]
        nxt = chunks[i + 1] if i + 1 < len(chunks) else ""
        nxt2 = chunks[i + 2] if i + 2 < len(chunks) else ""
        if norm(c) == book_title_key and i == 0:
            i += 1
            continue
        prev_is_booklist = bool(out) and out[-1].startswith("- ") and any(q in out[-1] for q in "「『")
        if prev_is_booklist and len(c) <= 40 and not c.startswith(("- ", "![", "“")) and not re.fullmatch(r"\d{1,2}", c) and c not in BOX_TITLES:
            out[-1] = out[-1] + " " + c  # continuation line of a reading-list item
        elif c.startswith("- ") and c.rstrip().endswith("?") and "\n" not in c:
            out.append("— " + c[2:])  # checklist question, same style as the rest of the book
        elif c.startswith("지은이"):
            out.append(f"#### {c}")
        elif c.lower().startswith("design"):
            out.append(c)
        elif c.upper() in TOP_LEVEL or c in h2_names or re.match(r"^PART\s*\d", c, re.I):
            out.append(f"## {c}")
        elif c in BOX_TITLES:
            out.append(f"#### {c}")
        elif re.fullmatch(r"\d{1,2}", c) and nxt and is_titleish(nxt):
            if re.fullmatch(r"[A-Za-z][A-Za-z .'\-]+", nxt):
                out.append(c)  # chapter opener numbering, name follows as h3
            else:
                out.append(f"### {c} {nxt}")
                i += 2
                continue
        elif re.fullmatch(r"[A-Za-z][A-Za-z .'\-]+", c) and len(c) <= 40 and i > 0 and re.fullmatch(r"\d{1,2}", chunks[i - 1]):
            out.append(f"### {c}")  # person name after chapter number
        elif is_titleish(c) and nxt and is_titleish(nxt) and re.fullmatch(r"\d{1,2}", nxt2 or ""):
            out.append(f"*{c}*")  # chapter opener title, subtitle follows
        elif is_titleish(c) and (not nxt or len(norm(nxt)) >= 25):
            # sub-labels of 1-4 chars (감정/우연/이성) are h4 like the existing text
            out.append(f"#### {c}" if len(c) <= 2 else f"### {c}")
        else:
            out.append(c)
        i += 1
    return out


def is_titleish(c: str) -> bool:
    if not (1 <= len(c) <= 30) or c.endswith(TERMINAL) or re.fullmatch(r"\d+", c):
        return False
    if c.startswith(("- ", "• ", "![", "“", "\"", "—", "-", "『", "「", "난이도")) or "★" in c or "더 읽기" in c:
        return False
    return True


def restore_missing(blocks: list[Block], pages: dict[int, list[str]], overlay: set[int], title_key: str, h2_names: set[str], log: list[str]) -> list[Block]:
    all_text = "\n".join(b.key for b in blocks)
    missing: list[int] = []
    for n in sorted(overlay):
        chunks = [c for c in pages.get(n, []) if norm(c) != title_key]
        long_ = [c for c in chunks if len(norm(c)) >= 25]
        probes = long_ or [c for c in chunks if len(norm(c)) >= 8]
        if not probes:
            continue
        found = sum(1 for c in probes if norm(c)[:50] in all_text)
        if found == 0:
            missing.append(n)
    log.append(f"missing overlay pages: {len(missing)} -> {missing}")

    for n in missing:
        chunks = [c for c in pages[n] if norm(c) != title_key]
        new_blocks = [Block(t, page=n, inserted=True) for t in format_inserted(chunks, title_key, h2_names)]
        # anchor: first block in md belonging to a later, present page
        anchor = None
        m = n + 1
        while m in pages and anchor is None and m <= n + 6:
            if m not in missing:
                for c in pages[m]:
                    idx = find_block(blocks, c)
                    if idx is not None:
                        # step back over this page's leading short/image chunks
                        lead = pages[m][: pages[m].index(c)]
                        j = idx
                        for lc in reversed(lead):
                            if j - 1 >= 0 and (blocks[j - 1].is_image and lc.startswith("![") or norm(lc) and norm(lc) in blocks[j - 1].key or blocks[j - 1].key and blocks[j - 1].key in norm(lc)):
                                j -= 1
                            else:
                                break
                        anchor = j
                        break
            m += 1
        if anchor is None:
            # fallback: after last block of previous page
            m = n - 1
            while m >= 1 and anchor is None:
                for c in reversed(pages.get(m, [])):
                    idx = find_block(blocks, c)
                    if idx is not None:
                        anchor = idx + 1
                        break
                m -= 1
        if anchor is None:
            log.append(f"  page {n}: NO ANCHOR, appended at end")
            anchor = len(blocks)
        if anchor > 0 and blocks[anchor - 1].text == "---" and new_blocks and not new_blocks[0].is_heading:
            anchor -= 1  # keep the chapter rule right before the next h2
        # join split paragraphs across the page break
        prev = blocks[anchor - 1] if anchor > 0 else None
        if prev is not None and new_blocks and not prev.is_image and not prev.is_heading and not new_blocks[0].is_heading and not new_blocks[0].is_image \
                and not prev.text.endswith(TERMINAL) and not new_blocks[0].text.startswith(("- ", "*", "“")) and len(prev.key) > 40:
            prev.text = prev.text.rstrip() + " " + new_blocks[0].text.lstrip()
            new_blocks = new_blocks[1:]
        nxt = blocks[anchor] if anchor < len(blocks) else None
        if nxt is not None and new_blocks and not nxt.is_image and not nxt.is_heading and not new_blocks[-1].is_heading and not new_blocks[-1].is_image \
                and not new_blocks[-1].text.endswith(TERMINAL) and not nxt.text.startswith(("- ", "*", "“", "!")) and len(new_blocks[-1].key) > 40:
            nxt.text = new_blocks[-1].text.rstrip() + " " + nxt.text.lstrip()
            new_blocks = new_blocks[:-1]
        blocks[anchor:anchor] = new_blocks
        log.append(f"  page {n}: inserted {len(new_blocks)} blocks before {blocks[anchor + len(new_blocks)].text[:30]!r}: " + " | ".join(b.text[:28] for b in new_blocks))
    return blocks


# --------------------------------------------------------------------------- dedupe
def _match_run(blocks: list[Block], j: int, i: int) -> int | None:
    """If the text blocks of blocks[j:i] repeat (in order) from i on, return the
    end index of that repeat. Images are skipped on both sides (re-captured
    pages carry different image files)."""
    a_text = [b for b in blocks[j:i] if not b.is_image]
    if not a_text or sum(len(b.key) for b in a_text) < 10:
        return None
    p = i
    for x in a_text:
        while p < len(blocks) and blocks[p].is_image:
            p += 1
        if p >= len(blocks) or blocks[p].is_image or not similar(x, blocks[p]):
            return None
        p += 1
    # the first run's trailing figures were re-captured too: drop as many
    tail_imgs = 0
    for b in reversed(blocks[j:i]):
        if not b.is_image:
            break
        tail_imgs += 1
    while tail_imgs and p < len(blocks) and blocks[p].is_image:
        p += 1
        tail_imgs -= 1
    return p


def dedupe(blocks: list[Block], log: list[str], max_run: int = 60) -> list[Block]:
    i = 1
    removed = 0
    while i < len(blocks):
        if blocks[i].is_image:
            i += 1
            continue
        hit = None
        for j in range(i - 1, max(-1, i - max_run - 1), -1):
            if blocks[j].is_image or not similar(blocks[j], blocks[i]):
                continue
            end = _match_run(blocks, j, i)
            if end is not None:
                hit = end
                break
        if hit:
            log.append(f"  dup run x{hit - i} at block {i}: " + " | ".join(x.text[:30] for x in blocks[i:hit]))
            del blocks[i:hit]
            removed += hit - i
            continue  # stay: the same run may repeat again
        i += 1
    log.append(f"removed duplicate blocks: {removed}")
    return blocks


def strip_end_overlay(blocks: list[Block], log: list[str]) -> list[Block]:
    tail_start = max(0, len(blocks) - 20)
    marker_idx = [i for i in range(tail_start, len(blocks)) if any(m in blocks[i].text for m in END_OVERLAY)]
    if marker_idx:
        # find the duplicated closing heading nearest before the marker
        cut = None
        for i in range(marker_idx[0], tail_start - 1, -1):
            if blocks[i].is_heading and any(blocks[j].is_heading and similar(blocks[i], blocks[j]) for j in range(0, i)):
                cut = i
                break
        if cut is None:
            cut = marker_idx[0]
        log.append(f"end-of-book overlay: dropped {len(blocks) - cut} tail blocks from {blocks[cut].text[:30]!r}")
        del blocks[cut:]
    before = len(blocks)
    blocks = [b for b in blocks if not any(m in b.text for m in END_OVERLAY)]
    if len(blocks) != before:
        log.append(f"dropped {before - len(blocks)} overlay blocks elsewhere")
    return blocks


# --------------------------------------------------------------------------- hierarchy
def fix_hierarchy(blocks: list[Block], front_heading: str, back_heading: str | None, h2_names: set[str], log: list[str]) -> list[Block]:
    out: list[Block] = []
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.is_heading and b.level == 2 and i == 0:
            pass
        if b.is_heading and re.fullmatch(r"PART\s*\d+", b.title, re.I) and b.level == 3:
            # "### PART n" + "### 간파" -> "## PART n 간파"
            if i + 1 < len(blocks) and blocks[i + 1].is_heading and blocks[i + 1].level == 3:
                merged = f"## {b.title} {blocks[i + 1].title}"
                log.append(f"  merged part heading: {merged}")
                out.append(Block(merged, page=b.page))
                i += 2
                continue
            out.append(Block(f"## {b.title}", page=b.page))
            i += 1
            continue
        if b.is_heading and b.level == 2 and b.title == front_heading:
            out.append(Block("## Front matter", page=b.page))
            i += 1
            continue
        if b.is_heading and b.level >= 3 and (b.title.upper() in TOP_LEVEL or b.title in h2_names):
            out.append(Block(f"## {b.title}", page=b.page))
            i += 1
            continue
        out.append(b)
        i += 1
    if back_heading:
        for j, b in enumerate(out):
            if b.is_heading and b.title == back_heading:
                out.insert(j, Block("## Back matter"))
                out[j + 1] = Block(f"### {b.title}")
                log.append(f"  back matter starts at {b.title!r}")
                break
    return out


# --------------------------------------------------------------------------- toc
def build_toc(blocks: list[Block], pages: dict[int, list[str]]) -> str:
    # map h2 heading -> page by searching the next long paragraph in OCR pages
    page_of_key: dict[str, int] = {}
    for n, chunks in pages.items():
        for c in chunks:
            k = norm(c)
            if len(k) >= 20:
                page_of_key.setdefault(k[:50], n)
    lines = []
    seen: dict[str, int] = {}
    for idx, b in enumerate(blocks):
        if not (b.is_heading and b.level == 2):
            continue
        slug = slugify(b.title)
        seen[slug] = seen.get(slug, 0) + 1
        if seen[slug] > 1:
            slug = f"{slug}-{seen[slug]}"
        page = None
        for nb in blocks[idx + 1: idx + 40]:
            if not nb.is_image and len(nb.key) >= 20 and nb.key[:50] in page_of_key:
                page = page_of_key[nb.key[:50]]
                break
        suffix = f" *(p.{page})*" if page else ""
        lines.append(f"- [{b.title}](#{slug}){suffix}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- main
def main() -> None:
    md_path = Path(sys.argv[1])
    ocr_path = Path(sys.argv[2])
    apply = "--apply" in sys.argv
    text = md_path.read_text(encoding="utf-8")
    m = re.match(r"^(---\n.*?\n---\n)(.*)$", text, re.S)
    front, body = (m.group(1), m.group(2)) if m else ("", text)

    # split body: "# title" / "## 목차" ... "---" / rest
    mt = re.match(r"\s*(# [^\n]+)\n+## 목차\n(.*?)\n---\n(.*)$", body, re.S)
    if not mt:
        sys.exit("unexpected body layout")
    h1, rest = mt.group(1), mt.group(3)
    book_title = h1[2:].strip()
    title_key = norm(book_title.split("_")[0])

    cfg = {
        "싸움의교양_905": dict(front_heading="싸움의교양_905", back_heading="싸움의 교양", h2_names={"다음 판 앞에서"}),
        "죽음리허설_622": dict(front_heading="죽음리허설_622", back_heading=None, h2_names=set()),
    }[book_title]

    pages = load_pages(ocr_path)
    overlay = page_is_overlay(ocr_path)
    blocks = split_blocks(rest)
    log: list[str] = [f"blocks before: {len(blocks)}"]

    blocks = restore_missing(blocks, pages, overlay, title_key, cfg["h2_names"], log)
    blocks = strip_end_overlay(blocks, log)
    blocks = dedupe(blocks, log)
    blocks = fix_hierarchy(blocks, cfg["front_heading"], cfg["back_heading"], cfg["h2_names"], log)
    blocks = dedupe(blocks, log)
    log.append(f"blocks after: {len(blocks)}")

    toc = build_toc(blocks, pages)
    out = front + f"{h1}\n\n## 목차\n\n{toc}\n\n---\n\n" + "\n\n".join(b.text for b in blocks) + "\n"

    report = Path(__file__).with_name(md_path.stem + ".report.txt")
    report.write_text("\n".join(log), encoding="utf-8")
    print("\n".join(log[:1] + [l for l in log if not l.startswith("  dup run")][-12:]))
    print(f"dup runs: {sum(1 for l in log if l.startswith('  dup run'))}; report -> {report}")
    if apply:
        backup = Path(__file__).with_name(md_path.name + ".bak")
        shutil.copy2(md_path, backup)
        md_path.write_text(out, encoding="utf-8")
        print(f"written {md_path} (backup {backup})")
    else:
        preview = Path(__file__).with_name(md_path.stem + ".preview.md")
        preview.write_text(out, encoding="utf-8")
        print(f"preview -> {preview}")


if __name__ == "__main__":
    main()

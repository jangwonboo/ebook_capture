"""Apply the chapter hierarchy of 싸움의교양 PART 1 ch.01 (hand-edited) to a book:

  ## PART n ...                     (unchanged)
  ![p.N](assets/page_NNNN.jpg)      chapter opener image (carries the number)
  ### *NN 제목*                      chapter: h3, italic, 2-digit number per PART
  부제 (plain) / *Author* (italic) / intro paragraph
  #### 소제목                         sections (were ###)
  ##### INSIGHT | 리허설               boxes and sub-sections (were ####)

usage: python chapter_levels.py <md> <ocr.txt> [--apply]
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fix_books as fb  # noqa: E402

BOX = {"insight", "리허설"}
AUTHOR_RE = re.compile(r"^[A-Z][A-Za-zÀ-ɏ.\-' ]+$")
GLUED_RE = re.compile(r"^([A-Z][A-Za-zÀ-ɏ.\-' ]+?) ([가-힣“\"].*)$", re.S)


def strip_md(s: str) -> str:
    s = re.sub(r"^#{1,6}\s+", "", s.strip())
    s = re.sub(r"^\*(.+)\*$", r"\1", s)
    return re.sub(r"^\d{2}\s+", "", s).strip()


def key(s: str) -> str:
    return fb.norm(strip_md(s))


def heading_level(text: str) -> int:
    m = re.match(r"^(#{1,6}) ", text)
    return len(m.group(1)) if m else 0


def main() -> None:
    md_path, ocr_path = Path(sys.argv[1]), Path(sys.argv[2])
    apply = "--apply" in sys.argv
    text = md_path.read_text(encoding="utf-8")
    m = re.match(r"^(.*?\n---\n\n)(.*)$", text[text.index("## 목차"):], re.S)
    head = text[: text.index("## 목차")] + m.group(1)
    blocks = [b.text for b in fb.split_blocks(m.group(2))]
    pages = fb.load_pages(ocr_path)
    book_key = fb.norm(md_path.stem.split("_")[0])

    out: list[str] = []
    log: list[str] = []
    in_part = False
    part_title = ""
    chapter = 0
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.startswith("## "):
            in_part = b.startswith("## PART")
            part_title = re.sub(r"^## PART \d+\s*", "", b)
            chapter = 0
            out.append(b)
            i += 1
            continue
        pm = re.match(r"^!\[p\.(\d+)\]", b)
        if not (in_part and pm):
            out.append(b)
            i += 1
            continue
        n = int(pm.group(1))
        nxt = next((j for j in range(i + 1, min(i + 4, len(blocks))) if not blocks[j].startswith("![")), None)
        if nxt is None or key(blocks[nxt]) == fb.norm(part_title) or out[-1].startswith("## PART"):
            # PART opener: keep image; drop a repeated part title / subtitle after it
            out.append(b)
            i += 1
            while i < len(blocks) and (key(blocks[i]) == fb.norm(part_title) or (len(out) > 1 and key(blocks[i]) == key(out[-2]))):
                log.append(f"  p{n}: drop repeated part title/subtitle {blocks[i][:30]!r}")
                i += 1
            if i < len(blocks) and not blocks[i].startswith(("![", "#", "*", "-")):
                # the part subtitle comes right after the opener image
                out.append(blocks[i])
                i += 1
            # anything else before the first chapter opener is the previous
            # chapter's tail that was assembled out of order: move it up
            tail = []
            while i < len(blocks) and not blocks[i].startswith("![p.") and not blocks[i].startswith("## "):
                tail.append(blocks[i])
                i += 1
            if tail:
                for j, t in enumerate(tail):
                    lvl = heading_level(t)
                    if lvl == 3:
                        tail[j] = "#### " + strip_md(t)
                    elif lvl == 4 and strip_md(t).lower() in BOX:
                        tail[j] = "##### " + strip_md(t)
                h2 = max(j for j, t in enumerate(out) if t.startswith("## PART"))
                out[h2:h2] = tail
                log.append(f"  p{n}: moved {len(tail)} blocks ({tail[0][:24]!r} ...) before the PART heading")
            continue
        # chapter opener
        chapter += 1
        chunks = [c for c in pages.get(n, []) if not c.startswith("![") and fb.norm(c) != book_key]
        title_k = key(chunks[0]) if chunks else key(blocks[nxt])
        sub_k = key(chunks[1]) if len(chunks) > 1 else ""
        # the author line may sit on the next (duplicate) capture of the opener
        more = chunks + [c for c in pages.get(n + 1, []) if not c.startswith("![")]
        author = next((c for c in more[:12] if AUTHOR_RE.match(c.strip())), "")
        author_k = fb.norm(author)
        out.append(b)
        i += 1
        seen_title = seen_author = seen_sub = False
        rendered = []
        # head region: until the first section heading that is not title/subtitle/author
        while i < len(blocks):
            t = blocks[i]
            k = key(t)
            lvl = heading_level(t)
            if t.startswith("![p.") or t.startswith("## "):
                break
            if k == title_k:
                if not seen_title:
                    title = strip_md(t)
                    new = f"### *{chapter:02d} {title}*"
                    seen_title = True
                else:
                    log.append(f"  p{n}: drop repeated title {t[:30]!r}")
                    i += 1
                    continue
            elif sub_k and k == sub_k:
                if seen_sub:
                    log.append(f"  p{n}: drop repeated subtitle {t[:30]!r}")
                    i += 1
                    continue
                new = strip_md(t)
                seen_sub = True
            elif re.fullmatch(r"\d{2}", t.strip()):
                i += 1
                continue
            elif (author_k and k == author_k) or AUTHOR_RE.match(strip_md(t)):
                new = f"*{strip_md(t)}*"
                seen_author = True
            elif not seen_author and lvl == 0 and not t.startswith("*") and GLUED_RE.match(t.strip()) and (
                not author_k or k.startswith(author_k)
            ):
                name, rest = GLUED_RE.match(t.strip()).groups()
                out.append(f"*{name.strip()}*")
                rendered.append(out[-1])
                new = rest.strip()
                seen_author = True
            elif lvl >= 3:
                break
            elif re.fullmatch(r"\*[^*]+\*", t) and seen_title:
                new = "#### " + strip_md(t)  # section title that OCR set in italics
            else:
                new = t
            out.append(new)
            rendered.append(new)
            i += 1
        log.append(f"  p{n} ch{chapter:02d}: " + " | ".join(r[:26] for r in rendered[:5]))
        # body: shift levels
        prev_orig_h3 = False
        while i < len(blocks):
            t = blocks[i]
            if t.startswith("![p.") or t.startswith("## "):
                break
            lvl = heading_level(t)
            if lvl:
                name = strip_md(t)
                if name.lower() in BOX:
                    t = "##### " + name
                elif lvl == 3:
                    t = "#### " + name
                    prev_orig_h3 = True
                elif lvl == 4:
                    if prev_orig_h3:
                        t = "##### " + name
                    prev_orig_h3 = False if not prev_orig_h3 else True
                if lvl == 3:
                    prev_orig_h3 = True
            elif re.fullmatch(r"\*[^*]+\*", t) and not out[-1].startswith("!["):
                t = "#### " + strip_md(t)
                log.append(f"  p{n}: italic -> section {t[:30]!r}")
            out.append(t)
            i += 1

    result = head + "\n\n".join(out) + "\n"
    print("\n".join(log))
    if apply:
        shutil.copy2(md_path, Path(__file__).with_name(md_path.name + ".bak4"))
        md_path.write_text(result, encoding="utf-8", newline="\n")
        print(f"written {md_path}")
    else:
        prev = Path(__file__).with_name(md_path.stem + ".levels.preview.md")
        prev.write_text(result, encoding="utf-8", newline="\n")
        print(f"preview -> {prev}")


if __name__ == "__main__":
    main()

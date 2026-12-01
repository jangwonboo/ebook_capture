# Assembled-book fixups (2026-11-29)

One-off scripts used on `D:\ebook\싸움의교양` and `D:\ebook\죽음리허설` after
assembly. They work on the Markdown + `_ocr.txt` + PDF only (no `.ocr.json`).
See CONTEXT.md §11.

- `fix_books.py <md> <ocr.txt>` — drop duplicated captures, restore pages that
  were skipped because the viewer menu was open, PART → `##` / titles → `###`,
  rebuild the TOC.
- `apply_full_pages.py <md> <pdf> <ocr.txt> [--apply]` — picture-dominant pages
  (cover, PART / chapter openers) become `![p.N](assets/page_NNNN.jpg)` + text.
- `dedupe_runs.py <md> [--apply]` — second copy of a text run whose block
  boundaries differ from the first (heading glued to the paragraph, extra
  chapter number).

Each writes a backup next to the script before changing the book.
- `chapter_levels.py <md> <ocr.txt> [--apply]` — chapter hierarchy inside
  PARTs: `### *NN 제목*` (number per PART, taken from the opener), subtitle /
  `*Author*` / intro, sections `####`, INSIGHT·리허설 boxes and sub-items
  `#####`; drops repeated opener title/subtitle and stray number blocks.

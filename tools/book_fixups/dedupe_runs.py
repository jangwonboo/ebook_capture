"""Remove a second copy of a text run whose block boundaries differ from the
first (e.g. 'Thomas Schelling' as its own heading vs. glued to the paragraph).
usage: python dedupe_runs.py <md> [--apply]"""
import re, shutil, sys, difflib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import fix_books as fb

MIN_CHARS = 40
MAX_BLOCKS = 14

def main():
    md = Path(sys.argv[1]); apply = "--apply" in sys.argv
    text = md.read_text(encoding="utf-8")
    m = re.match(r"^(.*?\n---\n\n)(.*)$", text[text.index("## 목차"):], re.S)
    head = text[: text.index("## 목차")] + m.group(1)
    blocks = fb.split_blocks(m.group(2))
    keys = [None if b.is_image else fb.norm(b.text) for b in blocks]
    remove = set(); log = []
    i = 0
    while i < len(blocks):
        if keys[i] is None or len(keys[i]) < 4 or i in remove:
            i += 1; continue
        hit = None
        for L in range(1, MAX_BLOCKS + 1):
            if i + L > len(blocks): break
            a_blocks = [j for j in range(i, i + L) if keys[j]]
            if not a_blocks or keys[i + L - 1] is None: continue
            A = "".join(keys[j] for j in a_blocks)
            if len(A) < MIN_CHARS: continue
            # second copy starts after A (skipping images)
            s = i + L
            while s < len(blocks) and keys[s] is None: s += 1
            if s >= len(blocks) or s in remove: continue
            B = ""; e = s; used = []
            while e < len(blocks) and len(B) < len(A) * 1.15 and e - s < MAX_BLOCKS + 4:
                if keys[e]: B += keys[e]; used.append(e)
                e += 1
                if len(B) >= len(A) * 0.85 and B[:20] == A[:20]:
                    r = difflib.SequenceMatcher(None, A, B).ratio()
                    if r >= 0.9:
                        hit = (L, s, e, r); break
            if hit: break
        if hit:
            L, s, e, r = hit
            span = list(range(s, e))
            # also the figure crops right after the duplicate (same capture's ornaments)
            while e < len(blocks) and blocks[e].is_image and not blocks[e].text.startswith("![p."):
                span.append(e); e += 1
            # never delete a page image or an h2
            span = [j for j in span if not blocks[j].text.startswith("![p.") and not (blocks[j].is_heading and blocks[j].level == 2)]
            remove.update(span)
            log.append(f"  blocks {i}-{i+L-1} repeated at {s}-{e-1} (ratio {r:.2f}): {blocks[i].text[:40]!r} ... -> drop {len(span)}")
            i = e
        else:
            i += 1
    out = head + "\n\n".join(b.text for j, b in enumerate(blocks) if j not in remove) + "\n"
    print("\n".join(log)); print(f"{md.name}: duplicate runs {len(log)}, blocks removed {len(remove)}")
    if apply:
        shutil.copy2(md, Path(__file__).with_name(md.name + ".bak3"))
        md.write_text(out, encoding="utf-8", newline="\n"); print("written")
main()

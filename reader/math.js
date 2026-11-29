/* Math in the reading view. app.js leaves each $…$ and $$…$$ in the page as
 *   <span class="tex" data-tex="…"><span class="tex-src">$…$</span></span>
 * and this file draws the formula next to the source with MathJax (the same typesetting the EPUB and
 * PDF exports use) and hides the source. The source text stays in the page on purpose: annotations
 * are anchored by the text of a block, so a formula must not change that text. The drawing is an
 * image, which adds no text of its own. Without a network the source simply stays visible. */
(() => {
  const reader = typeof Yeobaek !== 'undefined' && Yeobaek.reader;
  if (!reader || typeof YeobaekEpub === 'undefined' || !YeobaekEpub) return;
  const { els, hooks } = reader;

  const drawn = new Map(); // formula key -> <img> markup, or '' when TeX could not be parsed
  let working = false; let again = false;
  const keyOf = (el) => YeobaekEpub.mathKey(el.dataset.tex, el.hasAttribute('data-display'));
  const waiting = () => [...els.content.querySelectorAll('.tex:not(.done):not(.failed)')];

  function place(el) {
    const html = drawn.get(keyOf(el));
    if (html === undefined) return false;
    if (!html) { el.classList.add('failed'); return true; } // not valid TeX: the source stays as it is
    el.insertAdjacentHTML('beforeend', html);
    el.classList.add('done');
    return true;
  }
  const picture = (item) => `<img class="tex-img" alt="" src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(item.svg)}" style="${YeobaekEpub.mathStyle(item)}">`;

  async function render() {
    const need = new Map();
    for (const el of waiting()) {
      if (place(el)) continue;
      const key = keyOf(el);
      if (!need.has(key)) need.set(key, { tex: el.dataset.tex, display: el.hasAttribute('data-display') });
    }
    if (!need.size) return;
    if (working) { again = true; return; } // a page turn while typesetting: come back when it is done
    working = true;
    try {
      await YeobaekEpub.typeset(need);
      for (const [key, item] of need) drawn.set(key, item.failed ? '' : picture(item));
    } catch { /* MathJax could not be loaded: formulas stay as source text */ } finally { working = false; }
    waiting().forEach(place);
    if (again) { again = false; render(); }
  }

  const before = hooks.pageRendered;
  hooks.pageRendered = () => { before(); render(); };
  if (reader.state.book && reader.state.page >= 0) render();
})();

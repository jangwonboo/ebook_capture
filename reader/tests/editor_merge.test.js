// Block-level save: untouched text stays byte-identical even though the editor rewrites Markdown.
// Run: node reader/tests/editor_merge.test.js
// The "baseline" strings mimic what Vditor 4.0.1 actually returned for untouched input
// (measured 2026-11-25 on three real books): blank lines tightened, pipe tables padded,
// table rules resized, "01." renumbered to "1.". Math, code and HTML tables come back unchanged.
const assert = require('assert');
const E = require('../editor.js');

const source = [
  '## 2장 시작',
  '',
  '첫 문단입니다. 끊긴 문장이',
  '',
  '- 항목 하나',
  '',
  '- 항목 둘',
  '',
  '| 이름 | 값 |',
  '| --- | --- |',
  '| a | $x_1$ |',
  '',
  '$$',
  'P(c|x) = \\frac{P(c)P(x|c)}{P(x)}',
  '$$',
  '',
  '```python',
  'def f(x):',
  '',
  '    return x',
  '```',
  '',
  '<table><tr><td colspan="2">병합</td></tr></table>',
  '',
  '01. 첫 장 1',
  '02. 둘째 장 5',
  '',
  '마지막 문단입니다.',
  '',
].join('\n');

const baseline = [
  '## 2장 시작',
  '',
  '첫 문단입니다. 끊긴 문장이',
  '',
  '- 항목 하나',
  '- 항목 둘',
  '',
  '| 이름 | 값    |',
  '| ---- | ----- |',
  '| a    | $x_1$ |',
  '',
  '$$',
  'P(c|x) = \\frac{P(c)P(x|c)}{P(x)}',
  '$$',
  '',
  '```python',
  'def f(x):',
  '',
  '    return x',
  '```',
  '',
  '<table><tr><td colspan="2">병합</td></tr></table>',
  '',
  '1. 첫 장 1',
  '2. 둘째 장 5',
  '',
  '마지막 문단입니다.',
  '',
].join('\n');

const replaceLine = (text, from, to) => { assert.ok(text.includes(from), from); return text.replace(from, to); };
const diffLines = (a, b) => {
  const x = a.split('\n'); const y = b.split('\n');
  let s = 0; while (s < x.length && s < y.length && x[s] === y[s]) s += 1;
  let ex = x.length; let ey = y.length; while (ex > s && ey > s && x[ex - 1] === y[ey - 1]) { ex -= 1; ey -= 1; }
  return { removed: x.slice(s, ex), added: y.slice(s, ey) };
};
let passed = 0;
const test = (name, fn) => { fn(); passed += 1; console.log('ok -', name); };

test('split/join is lossless', () => {
  assert.strictEqual(E.joinBlocks(E.splitBlocks(source)), source);
  const u = E.splitUnits(source);
  assert.strictEqual(u.lead + u.units.map((x) => x.text + x.sep).join(''), source);
});

test('untouched: source comes back byte for byte', () => {
  assert.strictEqual(E.preserveSource(source, baseline, baseline).text, source);
});

test('editing one paragraph changes only that line', () => {
  const current = replaceLine(baseline, '첫 문단입니다. 끊긴 문장이', '첫 문단입니다. 끊긴 문장이 이어집니다.');
  const res = E.preserveSource(source, baseline, current);
  assert.deepStrictEqual(diffLines(source, res.text), { removed: ['첫 문단입니다. 끊긴 문장이'], added: ['첫 문단입니다. 끊긴 문장이 이어집니다.'] });
  assert.strictEqual(res.changed, 1); assert.strictEqual(res.unmatched, 0);
});

test('a table cell edit keeps the other rows and the loose list as in the source', () => {
  const current = replaceLine(baseline, '| a    | $x_1$ |', '| a    | $x_2$ |');
  const res = E.preserveSource(source, baseline, current);
  const d = diffLines(source, res.text);
  assert.deepStrictEqual(d.removed, ['| a | $x_1$ |']);
  assert.deepStrictEqual(d.added, ['| a    | $x_2$ |']);
  assert.ok(res.text.includes('- 항목 하나\n\n- 항목 둘'), 'loose list spacing kept');
  assert.ok(res.text.includes('01. 첫 장 1'), 'list numbers kept');
});

test('deleting a paragraph removes just that paragraph', () => {
  const current = replaceLine(baseline, '마지막 문단입니다.\n', '');
  const res = E.preserveSource(source, baseline, current);
  const d = diffLines(source, res.text);
  assert.ok(d.removed.includes('마지막 문단입니다.')); assert.ok(d.added.every((l) => !l.trim()));
});

test('inserting a paragraph adds just that paragraph', () => {
  const current = replaceLine(baseline, '마지막 문단입니다.', '새 문단.\n\n마지막 문단입니다.');
  const res = E.preserveSource(source, baseline, current);
  const d = diffLines(source, res.text);
  assert.deepStrictEqual(d.added.filter((l) => l.trim()), ['새 문단.']);
  assert.deepStrictEqual(d.removed.filter((l) => l.trim()), []);
});

test('math, code with blank lines and HTML tables stay one unit each', () => {
  const kinds = E.splitUnits(source).units.map((u) => u.text.split('\n')[0]);
  assert.ok(kinds.includes('$$')); assert.ok(kinds.includes('```python'));
  assert.ok(E.splitUnits(source).units.some((u) => u.text.includes('def f(x):\n\n    return x')));
});

// Paragraph breaks made in the editor are marked so the reader does not join them again.
// `isCut` stands in for the reader's rule: 40+ characters without closing punctuation.
const isCut = (text) => text.length >= 40 && !/[.?!”"]$/.test(text);
const long = '이 문단은 문장부호 없이 끝나는 충분히 긴 문단이라서 리더가 다음 문단과 이어 붙이려고 하는 문단';

test('a break the user made after an unfinished paragraph gets a hard-break mark', () => {
  const original = ['## 장', '', `${long} 그리고 이어지는 뒷부분입니다.`, '', '다음 문단.', ''].join('\n');
  const edited = ['## 장', '', long, '', '그리고 이어지는 뒷부분입니다.', '', '다음 문단.', ''].join('\n');
  const out = E.keepBreaks(original, edited, isCut);
  assert.strictEqual(out.marked, 1);
  assert.strictEqual(out.text.split('\n')[2], `${long}  `);
  assert.strictEqual(out.text.replace(`${long}  `, long), edited); // nothing else changes
});

test('breaks that were already in the source are left alone', () => {
  const original = ['## 장', '', long, '', '원래부터 따로 있던 문단.', ''].join('\n');
  const out = E.keepBreaks(original, original.replace('원래부터', '원래부터'), isCut);
  assert.strictEqual(out.marked, 0); assert.strictEqual(out.text, original);
});

test('finished paragraphs, headings, lists and code are never marked', () => {
  const original = '## 장\n\n처음.\n';
  const edited = ['## 장', '', '끝난 문장입니다.', '', '새 문단.', '', `- ${long}`, '', '뒤 문단', '', '```', long, '', 'code', '```', ''].join('\n');
  const out = E.keepBreaks(original, edited, isCut);
  assert.strictEqual(out.marked, 0); assert.strictEqual(out.text, edited);
});

test('a multi-line paragraph is judged as a whole and marked on its last line', () => {
  const original = '## 장\n\n처음.\n';
  const edited = ['## 장', '', '앞줄은 짧다', long, '', '새 문단.', ''].join('\n');
  const out = E.keepBreaks(original, edited, isCut);
  assert.strictEqual(out.marked, 1);
  assert.ok(out.text.split('\n')[3].endsWith('  ')); assert.ok(!out.text.split('\n')[2].endsWith(' '));
});

console.log(`${passed} passed`);

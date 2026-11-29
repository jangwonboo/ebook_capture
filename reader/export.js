/* Export menu: EPUB, PDF, To Kindle, To Google Drive.
 *
 * A page cannot hand a file to another service by itself, so the last two work like this:
 *  - To Kindle: the EPUB is downloaded and a Gmail message to the Kindle address opens (or Amazon's
 *    Send to Kindle page); the file is attached or dropped there. Addresses come from the local,
 *    untracked config.local.js or from the settings dialog, never from this file.
 *  - To Google Drive: the EPUB is downloaded and the Drive folder opens in the chosen account; or,
 *    when a folder synced by Google Drive for desktop was picked, the file is written straight into it.
 * PDF goes through the browser's print dialog: the whole book is laid out for print and the
 * destination "Save as PDF" writes the file with real text, embedded fonts and vector formulas. */
const YeobaekExport = (() => {
  const reader = typeof Yeobaek !== 'undefined' && Yeobaek.reader;
  if (!reader || typeof YeobaekEpub === 'undefined' || !YeobaekEpub) return null;
  const { state, esc, handles, store } = reader;
  // A notice disappears after a few seconds; the last one also stays at the bottom of the Export menu.
  const notify = (message) => {
    reader.notify(message);
    const last = $('#export-last');
    if (last) { last.textContent = `${new Date().toTimeString().slice(0, 5)} ${message}`; last.hidden = false; }
    try { console.info('[Export]', message); } catch { /* no console */ }
  };
  const $ = (selector) => document.querySelector(selector);
  const ui = {
    button: $('#export-button'), menu: $('#export-menu'), driveNote: $('#export-drive-note'), notesToggle: $('[data-export="notes-toggle"]'),
    driveDialog: $('#drive-settings'), driveFolder: $('#drive-folder'), driveAccount: $('#drive-account'), driveLocal: $('#drive-local'),
    driveLocalPick: $('#drive-local-pick'), driveLocalClear: $('#drive-local-clear'), driveSave: $('#drive-save'), driveCancel: $('#drive-cancel'),
    kindleNote: $('#export-kindle-note'), kindleDialog: $('#kindle-settings'), kindleMethod: $('#kindle-method'), kindleSender: $('#kindle-sender'), kindleReceiver: $('#kindle-receiver'),
    kindleSave: $('#kindle-save'), kindleCancel: $('#kindle-cancel'),
    kindleClient: $('#kindle-client'), kindleClientNote: $('#kindle-client-note'), driveClient: $('#drive-client'), driveClientNote: $('#drive-client-note'),
  };
  if (!ui.button || !ui.menu) return null;

  const G = typeof YeobaekGoogle !== 'undefined' ? YeobaekGoogle : null;
  /** Whether files can go straight to Google (client ID set, page served over http). */
  const direct = () => !!(G && G.available());
  /** A client ID is set but this page was opened as a file, where Google sign-in cannot run. */
  const directBlocked = () => !!(G && !G.served && G.settings().clientId);
  const DIRECT_HINT = ' 바로 보내려면 `python reader/serve.py`로 띄운 http://localhost:8765 에서 여세요(지금은 파일로 연 화면).';
  const LOCAL_URL = 'http://localhost:8765/';
  /** Whether the reader's local server (serve.py / start.bat) is running. */
  async function localServerUp() {
    try {
      const stop = new AbortController(); const timer = setTimeout(() => stop.abort(), 1500);
      await fetch(`${LOCAL_URL}robots.txt`, { mode: 'no-cors', cache: 'no-store', signal: stop.signal });
      clearTimeout(timer); return true;
    } catch { return false; }
  }
  function ask(text, choices) {
    const box = $('#edit-ask'); const actions = $('#edit-ask-actions');
    $('#edit-ask-text').textContent = text;
    actions.innerHTML = choices.map(([value, label, primary]) => `<button class="${primary ? 'primary-button' : 'quiet-button'}" type="button" data-value="${esc(value)}">${esc(label)}</button>`).join('');
    return new Promise((resolve) => {
      const pick = (event) => { const b = event.target.closest('[data-value]'); if (b) finish(b.dataset.value); };
      const cancel = () => finish('cancel');
      const finish = (value) => { actions.removeEventListener('click', pick); box.removeEventListener('close', cancel); if (box.open) box.close(); resolve(value); };
      actions.addEventListener('click', pick); box.addEventListener('close', cancel);
      box.showModal();
    });
  }
  /**
   * The page was opened as a file, where Google sign-in cannot run. Says so at the moment it matters and
   * offers the way out. Returns 'window' to go on the window-opening way, anything else to stop.
   */
  async function offerLocal(what) {
    const up = await localServerUp();
    const choice = await ask(up
      ? `${what}로 바로 보내기는 http://localhost:8765 에서만 됩니다. 지금은 파일로 연 화면(file://)이라 Google 로그인을 쓸 수 없습니다.

localhost로 옮겨 가서 책을 다시 열고 Export를 누르세요.`
      : `${what}로 바로 보내기는 http://localhost:8765 에서만 됩니다. 지금은 파일로 연 화면(file://)이고, 로컬 서버도 꺼져 있습니다.

reader 폴더의 start.bat을 실행하면 서버가 켜지고 localhost 화면이 열립니다.`,
    up ? [['go', 'localhost로 열기', true], ['window', '이번엔 창으로 보내기'], ['cancel', '취소']] : [['window', '이번엔 창으로 보내기', true], ['cancel', '취소']]);
    if (choice === 'go') location.href = LOCAL_URL;
    return choice;
  }
  const KINDLE_URL = 'https://www.amazon.com/sendtokindle';
  const DRIVE_URL = 'https://drive.google.com/drive/my-drive';
  const DRIVE_KEY = 'export-drive';
  const E = { busy: false, drive: null };

  /* ---------- Menu ---------- */

  const items = () => [...ui.menu.querySelectorAll('[role^="menuitem"]:not([hidden])')];
  function openMenu() {
    if (!state.book) { notify('먼저 책을 여세요.'); return; }
    ui.menu.hidden = false; ui.button.setAttribute('aria-expanded', 'true');
    items()[0]?.focus();
  }
  function closeMenu(focusButton = false) {
    if (ui.menu.hidden) return;
    ui.menu.hidden = true; ui.button.setAttribute('aria-expanded', 'false');
    if (focusButton) ui.button.focus();
  }
  ui.button.addEventListener('click', () => (ui.menu.hidden ? openMenu() : closeMenu()));
  document.addEventListener('pointerdown', (event) => { if (!ui.menu.hidden && !event.target.closest('.menu-wrap')) closeMenu(); });
  ui.menu.addEventListener('keydown', (event) => {
    const list = items(); const at = list.indexOf(document.activeElement);
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); closeMenu(true); }
    else if (event.key === 'ArrowDown') { event.preventDefault(); event.stopPropagation(); list[(at + 1) % list.length].focus(); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); event.stopPropagation(); list[(at - 1 + list.length) % list.length].focus(); }
    else if (event.key === 'Tab') closeMenu();
  });
  ui.menu.addEventListener('click', (event) => {
    const item = event.target.closest('[data-export]');
    if (!item) return;
    closeMenu();
    if (item.dataset.export === 'notes-toggle') { store.set('exportNotes', !store.get('exportNotes', true)); refreshNotesToggle(); notify(store.get('exportNotes', true) ? '내보낼 때 주석을 넣습니다.' : '내보낼 때 주석을 넣지 않습니다.'); return; }
    if (item.dataset.export === 'kindle-settings') { openKindleSettings(); return; }
    if (item.dataset.export === 'drive-settings') { openDriveSettings(); return; }
    const action = { epub: toEpub, pdf: toPdf, kindle: toKindle, drive: toDrive }[item.dataset.export];
    if (action) guarded(action);
  });

  async function guarded(action) {
    if (E.busy) { notify('내보내는 중입니다. 잠시만 기다리세요.'); return null; }
    if (document.body.classList.contains('editing')) { notify('편집을 끝낸 뒤 내보내세요.'); return null; }
    E.busy = true; ui.button.textContent = '만드는 중…'; ui.button.disabled = true;
    try { return await action(); } catch (error) {
      notify(`내보내지 못했습니다: ${error.message || error}`); return { error: String(error.message || error) };
    } finally { E.busy = false; ui.button.textContent = 'Export'; ui.button.disabled = false; }
  }
  /* ---------- EPUB ---------- */

  const toEpub = () => YeobaekEpub.run();

  /* ---------- To Kindle ---------- */

  /** Opens `url` in a new tab right away (while the click still counts) and cuts the link back to this page. */
  function openTab(url) {
    const tab = window.open(url, '_blank');
    if (tab) { try { tab.opener = null; } catch { /* already detached */ } }
    return !!tab;
  }
  // The Google client ID is one value shown in both settings dialogs.
  function fillClientId(input, note) {
    input.value = G ? G.settings().clientId : '';
    note.textContent = !G ? '' : !G.served ? '지금은 파일로 연 화면(file://)이라 바로 보내기를 쓸 수 없습니다. 배포 주소나 http://localhost:8765 로 여세요.'
      : G.available() ? '클라이언트 ID가 있어 Google로 바로 보냅니다.' : '비워 두면 새 창을 여는 방식으로 보냅니다.';
  }
  function saveClientId(input) {
    const value = input.value.trim();
    if (value && G && !G.validClientId(value)) { notify('클라이언트 ID는 …apps.googleusercontent.com 으로 끝나야 합니다.'); input.focus(); return false; }
    store.set('google', { clientId: value });
    if (G && G.available()) G.load().catch(() => {});
    return true;
  }

  // How the book reaches the Kindle. Defaults come from config.local.js (kept out of git because it
  // holds mail addresses); the settings dialog overrides them in this browser.
  const GMAIL_LIMIT = 25 * 1048576;
  const validMail = (value) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
  function kindleSettings() {
    const base = (window.YeobaekConfig && window.YeobaekConfig.kindle) || {};
    const saved = store.get('kindle', null) || {};
    const pick = (key) => String(saved[key] ?? base[key] ?? '').trim();
    const sender = pick('sender'); const receiver = pick('receiver');
    const method = (pick('method') || (receiver ? 'email' : 'web')) === 'email' && validMail(receiver) ? 'email' : 'web';
    return { method, sender, receiver };
  }
  /** Gmail's compose window, addressed to the Kindle and opened in the sender's account. */
  function gmailCompose({ sender, receiver }, title) {
    const params = new URLSearchParams({ view: 'cm', fs: '1', to: receiver, su: title });
    if (validMail(sender)) params.set('authuser', sender);
    return `https://mail.google.com/mail/?${params}`;
  }
  function refreshKindle() {
    const k = kindleSettings();
    ui.kindleNote.textContent = k.method !== 'email' ? 'EPUB을 내려받고 Send to Kindle 열기'
      : direct() ? `${k.receiver}로 EPUB을 바로 보내기` : `EPUB을 내려받고 ${k.receiver}로 보낼 메일 열기${directBlocked() ? ' · 바로 보내기는 localhost:8765에서' : ''}`;
  }
  // Send to Kindle drops embedded fonts on conversion, so the copy for the Kindle leaves them out (3MB less to mail).
  const KINDLE_EPUB = { fonts: false };
  /** Mails the EPUB to the Kindle address through Gmail, with no window to fill in. */
  async function mailToKindle(k) {
    let accessToken;
    try { accessToken = await G.token(G.SCOPES.mail, k.sender); } catch (error) { notify(`Google 로그인: ${error.message}`); return { error: error.message }; }
    const result = await YeobaekEpub.build(KINDLE_EPUB);
    if (!result || !result.blob) return result;
    if (result.bytes > GMAIL_LIMIT) {
      YeobaekEpub.download(result.blob, result.name);
      notify(`${result.name}은 ${(result.bytes / 1048576).toFixed(0)}MB라 Gmail 첨부 한도(25MB)를 넘어 내려받았습니다. To Kindle 설정에서 ‘Send to Kindle 웹’으로 바꾸세요.`);
      return { ...result, sent: false };
    }
    let sent = null;
    try {
      sent = await G.gmailSend({ accessToken, from: k.sender, to: k.receiver, subject: state.book.title, text: `${state.book.title} (Markdown Reader)`, blob: result.blob, name: result.name });
    } catch (error) {
      if (error.uncertain) { notify(error.message); return { ...result, sent: null, error: error.message }; }
      YeobaekEpub.download(result.blob, result.name);
      notify(`메일을 보내지 못해 ${result.name}을 내려받았습니다: ${error.message}`);
      return { ...result, sent: false, error: error.message };
    }
    notify(`Gmail이 ${k.receiver}로 ${result.name}을 보냈습니다 (${result.summary}). Gmail 보낸편지함에 있습니다. Kindle에 몇 분 안에 안 나타나면 Amazon의 승인된 발신 주소 목록에 보내는 주소가 있는지, Amazon이 보낸 오류 메일이 있는지 보세요.`);
    return { ...result, sent: true, method: 'gmail-api', messageId: sent && sent.id, via: sent && sent.via };
  }
  async function toKindle() {
    const k = kindleSettings(); const byMail = k.method === 'email';
    if (byMail && direct()) return mailToKindle(k);
    if (byMail && directBlocked() && (await offerLocal('Kindle')) !== 'window') return null;
    const opened = openTab(byMail ? gmailCompose(k, state.book.title) : KINDLE_URL);
    const result = await YeobaekEpub.build(KINDLE_EPUB);
    if (!result || !result.blob) return result;
    YeobaekEpub.download(result.blob, result.name);
    const where = byMail ? 'Gmail 작성 창' : 'Send to Kindle 창';
    let message = opened ? `${result.name}을 내려받았습니다. 열린 ${where}에 ${byMail ? '첨부해 보내세요' : '끌어다 놓으세요'}.`
      : `${result.name}을 내려받았습니다. 새 창이 막혔습니다. 팝업을 허용하고 다시 누르세요.`;
    if (byMail && result.bytes > GMAIL_LIMIT) message = `${result.name}은 ${(result.bytes / 1048576).toFixed(0)}MB라 Gmail 첨부 한도(25MB)를 넘습니다. To Kindle 설정에서 ‘Send to Kindle 웹’으로 바꾸세요.`;
    notify(message + (byMail && directBlocked() ? DIRECT_HINT : ''));
    return { ...result, opened, method: k.method };
  }
  function openKindleSettings() {
    const k = kindleSettings();
    ui.kindleMethod.value = k.method; ui.kindleSender.value = k.sender; ui.kindleReceiver.value = k.receiver;
    fillClientId(ui.kindleClient, ui.kindleClientNote);
    ui.kindleDialog.showModal();
  }
  ui.kindleCancel.addEventListener('click', () => ui.kindleDialog.close());
  ui.kindleSave.addEventListener('click', () => {
    const sender = ui.kindleSender.value.trim(); const receiver = ui.kindleReceiver.value.trim(); const method = ui.kindleMethod.value;
    if (method === 'email' && !validMail(receiver)) { notify('받는 Kindle 주소를 확인하세요 (예: 이름@kindle.com).'); ui.kindleReceiver.focus(); return; }
    if (sender && !validMail(sender)) { notify('보내는 Gmail 주소를 확인하세요.'); ui.kindleSender.focus(); return; }
    if (!saveClientId(ui.kindleClient)) return;
    store.set('kindle', { method, sender, receiver });
    ui.kindleDialog.close(); refreshKindle(); refreshDrive();
    notify('To Kindle 설정을 이 브라우저에 저장했습니다.');
  });

  /* ---------- To Google Drive ---------- */

  // Where the book goes on Drive. Defaults come from config.local.js (kept out of git: a folder link and
  // an account are personal); the settings dialog overrides them in this browser.
  //  - a folder on this PC synced by Google Drive for desktop, when one was chosen: the file is written there
  //  - otherwise the Drive folder is opened in the account and the file is downloaded for dropping in
  function driveSettings() {
    const base = (window.YeobaekConfig && window.YeobaekConfig.drive) || {};
    const saved = store.get('drive', null) || {};
    const pick = (key) => String(saved[key] ?? base[key] ?? '').trim();
    return { folder: pick('folder'), account: pick('account') };
  }
  /** Accepts a folder link or a bare folder id. */
  const driveFolderId = (value) => (/\/folders\/([A-Za-z0-9_-]{10,})/.exec(value) || /^([A-Za-z0-9_-]{10,})$/.exec(value) || [])[1] || '';
  function driveUrl({ folder, account }) {
    const id = driveFolderId(folder);
    const url = new URL(id ? `https://drive.google.com/drive/folders/${id}` : DRIVE_URL);
    if (validMail(account)) url.searchParams.set('authuser', account);
    return url.href;
  }
  async function refreshDrive() {
    E.drive = window.showDirectoryPicker ? await handles.get(DRIVE_KEY) : null;
    const d = driveSettings();
    ui.driveNote.textContent = E.drive ? `‘${E.drive.name}’ 폴더에 EPUB 저장`
      : direct() ? `Drive ${driveFolderId(d.folder) ? '폴더' : '내 드라이브'}에 EPUB을 바로 올리기${d.account ? ` (${d.account})` : ''}`
      : `${driveFolderId(d.folder) ? `EPUB을 내려받고 Drive 폴더 열기${d.account ? ` (${d.account})` : ''}` : 'EPUB을 내려받고 Google Drive 열기'}${directBlocked() ? ' · 바로 올리기는 localhost:8765에서' : ''}`;
  }
  async function writeInto(dir, result) {
    const file = await dir.getFileHandle(result.name, { create: true });
    const writable = await file.createWritable(); await writable.write(result.blob); await writable.close();
  }
  async function saveToDriveFolder(dir) {
    // Asked first, while the click still counts as a user action.
    let granted = false;
    try { granted = (await dir.queryPermission({ mode: 'readwrite' })) === 'granted' || (await dir.requestPermission({ mode: 'readwrite' })) === 'granted'; } catch { /* treated as refused */ }
    if (!granted) { notify('Drive 폴더에 쓸 권한이 없습니다.'); return { error: 'permission' }; }
    const result = await YeobaekEpub.build();
    if (!result || !result.blob) return result;
    await writeInto(dir, result);
    notify(`‘${dir.name}’ 폴더에 ${result.name}을 저장했습니다 (${result.summary}). Google Drive가 올립니다.`);
    return { ...result, folder: dir.name };
  }
  async function toDrive() {
    await refreshDrive();
    if (E.drive) return saveToDriveFolder(E.drive);
    const d = driveSettings();
    if (direct()) return uploadToDrive(d);
    if (directBlocked() && (await offerLocal('Google Drive')) !== 'window') return null;
    const opened = openTab(driveUrl(d));
    const result = await YeobaekEpub.build();
    if (!result || !result.blob) return result;
    YeobaekEpub.download(result.blob, result.name);
    const where = driveFolderId(d.folder) ? 'Drive 폴더 창' : 'Google Drive 창';
    notify((opened ? `${result.name}을 내려받았습니다. 열린 ${where}에 끌어다 놓으세요.` : `${result.name}을 내려받았습니다. 새 창이 막혔습니다. 팝업을 허용하고 다시 누르세요.`) + (directBlocked() ? DIRECT_HINT : ''));
    return { ...result, opened };
  }
  /**
   * Uploads the EPUB with the Drive API. It starts with the narrow permission (files this app made).
   * If the chosen folder cannot be written that way, the next try asks for full Drive access instead.
   */
  async function uploadToDrive(d) {
    const folderId = driveFolderId(d.folder);
    const wide = !!folderId && store.get('driveWide', '') === folderId;
    let accessToken;
    try { accessToken = await G.token(wide ? G.SCOPES.driveAll : G.SCOPES.driveFile, d.account); } catch (error) { notify(`Google 로그인: ${error.message}`); return { error: error.message }; }
    const result = await YeobaekEpub.build();
    if (!result || !result.blob) return result;
    try {
      const file = await G.driveUpload({ accessToken, blob: result.blob, name: result.name, folderId });
      notify(`Google Drive에 ${result.name}을 ${file.replaced ? '새 판으로 바꿨습니다' : '올렸습니다'} (${result.summary}).`);
      return { ...result, uploaded: true, replaced: !!file.replaced, fileId: file.id, link: file.webViewLink };
    } catch (error) {
      YeobaekEpub.download(result.blob, result.name);
      if (error.folderDenied && !wide) {
        store.set('driveWide', folderId);
        notify(`이 폴더는 ‘앱이 만든 파일’ 권한으로 쓸 수 없어 ${result.name}을 내려받았습니다. To Google Drive를 다시 누르면 Drive 전체 권한을 요청해 올립니다.`);
        return { ...result, uploaded: false, needsWide: true };
      }
      notify(`Drive에 올리지 못해 ${result.name}을 내려받았습니다: ${error.message}`);
      return { ...result, uploaded: false, error: error.message };
    }
  }
  function showDriveLocal() {
    ui.driveLocal.textContent = E.drive ? `PC 폴더 ‘${E.drive.name}’에 바로 저장합니다.` : 'PC 폴더를 정하지 않았습니다. Drive 폴더를 새 창으로 엽니다.';
    ui.driveLocalClear.hidden = !E.drive; ui.driveLocalPick.hidden = typeof window.showDirectoryPicker !== 'function';
  }
  async function openDriveSettings() {
    await refreshDrive();
    const d = driveSettings();
    ui.driveFolder.value = d.folder; ui.driveAccount.value = d.account;
    fillClientId(ui.driveClient, ui.driveClientNote);
    showDriveLocal();
    ui.driveDialog.showModal();
  }
  ui.driveCancel.addEventListener('click', () => ui.driveDialog.close());
  ui.driveLocalPick.addEventListener('click', async () => {
    let dir;
    try { dir = await window.showDirectoryPicker({ id: 'yeobaek-drive', mode: 'readwrite' }); } catch { return; }
    await handles.set(DRIVE_KEY, dir); await refreshDrive(); showDriveLocal();
  });
  ui.driveLocalClear.addEventListener('click', async () => { await handles.remove(DRIVE_KEY); await refreshDrive(); showDriveLocal(); });
  ui.driveSave.addEventListener('click', async () => {
    const folder = ui.driveFolder.value.trim(); const account = ui.driveAccount.value.trim();
    if (folder && !driveFolderId(folder)) { notify('Drive 폴더 주소를 확인하세요 (…/drive/folders/… 형태).'); ui.driveFolder.focus(); return; }
    if (account && !validMail(account)) { notify('Google 계정 주소를 확인하세요.'); ui.driveAccount.focus(); return; }
    if (!saveClientId(ui.driveClient)) return;
    store.set('drive', { folder, account });
    ui.driveDialog.close(); await refreshDrive(); refreshKindle();
    notify('To Google Drive 설정을 이 브라우저에 저장했습니다.');
  });

  /* ---------- PDF ---------- */

  /** Lays the whole book out in #print-root. Returns counts; nothing is printed yet. */
  async function preparePdf() {
    const book = state.book;
    const ids = new Map(book.nodes.map((n, k) => [n.id, `pdf-h${k + 1}`]));
    const formulas = new Map(); let pictures = 0; let missing = 0;
    const collect = {
      math(tex, display) { const key = YeobaekEpub.mathKey(tex, display); if (!formulas.has(key)) formulas.set(key, { tex: tex.trim(), display }); return ''; },
      image: () => '', link: () => '#', id: () => 'x',
    };
    book.pages.forEach((p, index) => reader.exportPage(index, collect));
    const failed = await YeobaekEpub.typeset(formulas, (done, total) => notify(`수식을 준비하는 중 ${done}/${total}`));
    for (const item of formulas.values()) {
      if (item.failed) { item.html = YeobaekEpub.rawMath(item); continue; }
      const svg = item.node.cloneNode(true);
      svg.removeAttribute('width'); svg.removeAttribute('height');
      svg.setAttribute('class', 'math'); svg.setAttribute('style', YeobaekEpub.mathStyle(item)); svg.setAttribute('aria-label', item.tex);
      item.html = item.display ? `<span class="math-display">${svg.outerHTML}</span>` : svg.outerHTML;
    }
    const render = {
      math: (tex, display) => formulas.get(YeobaekEpub.mathKey(tex, display)).html,
      image(src) { const url = reader.imageUrl(src); if (url) pictures += 1; else missing += 1; return url; },
      link: (target) => `#${ids.get(target.id)}`,
      id: (n) => ids.get(n.id),
    };
    // Annotations are placed in a document that loads nothing, then the markup moves to the page.
    const notes = YeobaekEpub.withNotes() ? { marked: 0, boxes: 0 } : null;
    const chapterHtml = (index) => {
      const html = reader.exportPage(index, render);
      if (!notes) return html;
      const doc = new DOMParser().parseFromString(`<!doctype html><html><body>${html}</body></html>`, 'text/html');
      const added = reader.notes.annotateForExport(doc.body, index); notes.marked += added.marked; notes.boxes += added.boxes;
      return doc.body.innerHTML;
    };
    const toc = (nodes) => (nodes.length ? `<ol>${nodes.map((n) => `<li><a href="#${n.container ? ids.get(book.pages[n.pageIndex].node.id) : ids.get(n.id)}">${esc(n.title)}</a>${toc(n.children)}</li>`).join('')}</ol>` : '');
    const today = new Date().toISOString().slice(0, 10);
    const html = `<section class="pdf-title"><h1>${esc(book.title)}</h1><p>Markdown Reader · ${today}</p></section>` +
      `<nav class="pdf-toc"><h2>차례</h2>${toc(book.roots)}</nav>` +
      book.pages.map((p, index) => `<section class="pdf-chapter">${chapterHtml(index)}</section>`).join('');

    donePdf();
    const root = document.createElement('div');
    root.id = 'print-root'; root.lang = 'ko'; root.innerHTML = html;
    root.querySelectorAll('img[loading]').forEach((img) => img.removeAttribute('loading'));
    root.querySelectorAll('a[target]').forEach((a) => a.removeAttribute('target'));
    document.body.appendChild(root); document.body.classList.add('printing-book');
    // Pictures must be decoded before the print dialog takes its snapshot.
    await Promise.all([...root.querySelectorAll('img')].map((img) => (img.complete ? null : new Promise((resolve) => { img.onload = resolve; img.onerror = resolve; setTimeout(resolve, 8000); }))));
    try { await document.fonts.ready; } catch { /* fonts fall back */ }
    E.title = document.title; document.title = YeobaekEpub.fileBase(book.title);
    return { chapters: book.pages.length, images: pictures, missingImages: missing, formulas: formulas.size, mathFailed: failed, notes: notes ? notes.boxes : 0, highlights: notes ? notes.marked : 0 };
  }
  function donePdf() {
    document.getElementById('print-root')?.remove(); document.body.classList.remove('printing-book');
    if (E.title) { document.title = E.title; E.title = ''; }
  }
  async function toPdf() {
    notify('PDF 준비 중입니다.');
    const stats = await preparePdf();
    const parts = [`장 ${stats.chapters}`, `그림 ${stats.images}`, `수식 ${stats.formulas - stats.mathFailed}`];
    if (stats.notes || stats.highlights) parts.push(`주석 ${stats.notes}(형광펜 ${stats.highlights})`);
    if (stats.missingImages) parts.push(`못 찾은 그림 ${stats.missingImages}`);
    if (stats.mathFailed) parts.push(`변환 못한 수식 ${stats.mathFailed}`);
    notify(`인쇄 창에서 대상을 ‘PDF로 저장’으로 고르세요 (${parts.join(' · ')}).`);
    await new Promise((resolve) => setTimeout(resolve, 150));
    window.addEventListener('afterprint', donePdf, { once: true });
    window.print(); // in Chrome this returns when the dialog closes; afterprint then clears the print layout
    return stats;
  }

  function refreshNotesToggle() { const on = store.get('exportNotes', true); ui.notesToggle.textContent = `주석 포함: ${on ? '켬' : '끔'}`; ui.notesToggle.setAttribute('aria-checked', String(on)); }
  refreshDrive(); refreshKindle(); refreshNotesToggle();
  return { toEpub: () => guarded(toEpub), toPdf: () => guarded(toPdf), toKindle: () => guarded(toKindle), toDrive: () => guarded(toDrive), preparePdf, donePdf, kindleSettings, driveSettings, driveUrl, direct, state: E };
})();

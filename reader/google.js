/* Google sign-in for the Export menu: upload to Drive and send mail through Gmail, straight from the page.
 *
 * Needs an OAuth client ID (Google Cloud console, type "Web application") whose authorised JavaScript
 * origins include the address this page is served from. That rules out file://, so the reader has to
 * be opened from the deployment or from `python reader/serve.py` (http://localhost:8765).
 * The client ID comes from config.local.js or the settings dialogs; it is never written in this file.
 *
 * Only two permissions are asked for, each when first needed:
 *   drive.file  - create and update files this app made (and `drive` only if a chosen folder needs it)
 *   gmail.send  - send mail; no reading */
const YeobaekGoogle = (() => {
  const reader = typeof Yeobaek !== 'undefined' && Yeobaek.reader;
  if (!reader) return null;
  const { store } = reader;

  const GIS_URL = 'https://accounts.google.com/gsi/client';
  const SCOPES = {
    driveFile: 'https://www.googleapis.com/auth/drive.file',
    driveAll: 'https://www.googleapis.com/auth/drive',
    mail: 'https://www.googleapis.com/auth/gmail.send',
  };
  const EPUB_TYPE = 'application/epub+zip';

  const settings = () => {
    const base = (window.YeobaekConfig && window.YeobaekConfig.google) || {};
    const saved = store.get('google', null) || {};
    return { clientId: String(saved.clientId ?? base.clientId ?? '').trim() };
  };
  const validClientId = (value) => /^[\w-]+\.apps\.googleusercontent\.com$/.test(value);
  const served = /^https?:$/.test(location.protocol);
  /** True when the page can talk to Google: a client ID is set and the page has a web origin. */
  const available = () => served && validClientId(settings().clientId);

  /* ---------- Sign-in ---------- */

  let gis = null;
  /** Loads Google's sign-in script. Called at start-up so a later click can open the sign-in window at once. */
  function load() {
    if (window.google && window.google.accounts && window.google.accounts.oauth2) return Promise.resolve();
    if (!gis) {
      gis = new Promise((resolve, reject) => {
        const tag = document.createElement('script');
        tag.src = GIS_URL; tag.async = true;
        tag.onload = () => resolve();
        tag.onerror = () => { gis = null; reject(new Error('Google 로그인 스크립트를 불러오지 못했습니다.')); };
        document.head.appendChild(tag);
      });
    }
    return gis;
  }
  const tokens = new Map(); // scope -> { value, expires }
  /** An access token for `scope`, asking the user to sign in or consent when there is none yet. Call it first in a click handler. */
  async function token(scope, hint) {
    const cached = tokens.get(scope);
    if (cached && cached.expires > Date.now() + 60000) return cached.value;
    await load();
    return new Promise((resolve, reject) => {
      const client = window.google.accounts.oauth2.initTokenClient({
        client_id: settings().clientId, scope, hint: hint || undefined,
        callback: (response) => {
          if (response.error || !response.access_token) { reject(new Error(response.error_description || response.error || '로그인이 취소되었습니다.')); return; }
          const granted = String(response.scope || '').split(' ');
          if (response.scope && !granted.includes(scope)) { reject(new Error('필요한 권한을 허용하지 않았습니다.')); return; }
          tokens.set(scope, { value: response.access_token, expires: Date.now() + (Number(response.expires_in) || 3600) * 1000 });
          resolve(response.access_token);
        },
        error_callback: (error) => reject(new Error(
          error && error.type === 'popup_failed_to_open' ? '로그인 창이 막혔습니다. 이 사이트의 팝업을 허용하고 다시 누르세요.'
            : error && error.type === 'popup_closed' ? '로그인 창을 닫았습니다.' : (error && error.message) || 'Google 로그인을 하지 못했습니다.')),
      });
      client.requestAccessToken({ prompt: '' });
    });
  }

  async function call(url, init, accessToken) {
    const res = await fetch(url, { ...init, headers: { ...(init && init.headers), Authorization: `Bearer ${accessToken}` } });
    let body = null;
    try { body = await res.json(); } catch { /* empty or non-JSON body */ }
    if (!res.ok) {
      const error = new Error((body && body.error && body.error.message) || `Google API ${res.status}`);
      error.status = res.status;
      throw error;
    }
    return body || {};
  }

  /* ---------- Drive ---------- */

  /**
   * Puts `blob` in Drive as `name`, inside `folderId` when given. A file of the same name that this app
   * put there before is replaced instead of duplicated. Throws with `folderDenied` when the folder cannot
   * be written with the permission in use.
   */
  async function driveUpload({ accessToken, blob, name, folderId }) {
    const fields = 'id,name,webViewLink';
    let existing = '';
    try {
      const quoted = name.replace(/[\\']/g, '\\$&');
      const query = `name = '${quoted}' and trashed = false${folderId ? ` and '${folderId}' in parents` : ''}`;
      const found = await call(`https://www.googleapis.com/drive/v3/files?q=${encodeURIComponent(query)}&fields=files(id,name)&pageSize=1&spaces=drive`, {}, accessToken);
      existing = (found.files && found.files[0] && found.files[0].id) || '';
    } catch { /* cannot look: create a new file */ }
    if (existing) {
      const file = await call(`https://www.googleapis.com/upload/drive/v3/files/${existing}?uploadType=media&fields=${fields}`, { method: 'PATCH', headers: { 'Content-Type': EPUB_TYPE }, body: blob }, accessToken);
      return { ...file, replaced: true };
    }
    const boundary = `reader${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
    const metadata = { name, mimeType: EPUB_TYPE, ...(folderId ? { parents: [folderId] } : {}) };
    const body = new Blob([
      `--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${JSON.stringify(metadata)}\r\n`,
      `--${boundary}\r\nContent-Type: ${EPUB_TYPE}\r\n\r\n`, blob, `\r\n--${boundary}--`,
    ]);
    try {
      const file = await call(`https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=${fields}`, { method: 'POST', headers: { 'Content-Type': `multipart/related; boundary=${boundary}` }, body }, accessToken);
      return { ...file, replaced: false };
    } catch (error) {
      if (folderId && (error.status === 404 || error.status === 403)) error.folderDenied = true;
      throw error;
    }
  }

  /* ---------- Gmail ---------- */

  const utf8 = (text) => unescape(encodeURIComponent(text));
  /** Header text: plain when ASCII, else UTF-8 encoded words short enough for one header line each. */
  function headerWords(text, joiner) {
    if (/^[\x20-\x7e]*$/.test(text)) return text;
    const chars = [...text]; const words = [];
    for (let i = 0; i < chars.length; i += 12) words.push(`=?UTF-8?B?${btoa(utf8(chars.slice(i, i + 12).join('')))}?=`);
    return words.join(joiner);
  }
  async function base64Lines(blob) {
    const bytes = new Uint8Array(await blob.arrayBuffer()); const parts = [];
    for (let i = 0; i < bytes.length; i += 0x6000) parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + 0x6000)));
    return btoa(parts.join('')).replace(/.{76}/g, '$&\r\n');
  }
  /** The mail as an RFC 822 message with one attachment. */
  async function mimeMessage({ from, to, subject, text, blob, name, type = EPUB_TYPE }) {
    const boundary = `reader_${Date.now().toString(36)}_${Math.random().toString(36).slice(2)}`;
    const fileName = headerWords(name, ' ');
    return new Blob([[
      ...(from ? [`From: ${from}`] : []),
      `To: ${to}`,
      `Subject: ${headerWords(subject, '\r\n ')}`,
      'MIME-Version: 1.0',
      `Content-Type: multipart/mixed; boundary="${boundary}"`,
      '',
      `--${boundary}`,
      'Content-Type: text/plain; charset="UTF-8"',
      'Content-Transfer-Encoding: base64',
      '',
      btoa(utf8(text || '')),
      `--${boundary}`,
      `Content-Type: ${type}; name="${fileName}"`,
      `Content-Disposition: attachment; filename="${fileName}"`,
      'Content-Transfer-Encoding: base64',
      '',
      await base64Lines(blob),
      `--${boundary}--`,
      '',
    ].join('\r\n')], { type: 'message/rfc822' });
  }
  /** Sends one file as an attachment from the signed-in Gmail account. */
  async function gmailSend({ accessToken, ...mail }) {
    const message = await mimeMessage(mail);
    return call('https://gmail.googleapis.com/upload/gmail/v1/users/me/messages/send?uploadType=media', { method: 'POST', headers: { 'Content-Type': 'message/rfc822' }, body: message }, accessToken);
  }

  if (available()) load().catch(() => { /* reported when a send is tried */ });

  return { SCOPES, settings, validClientId, available, served, load, token, driveUpload, gmailSend, mimeMessage };
})();

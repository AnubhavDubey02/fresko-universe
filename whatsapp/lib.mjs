// Fresko WhatsApp reader - pure rules (no WhatsApp or network code), tested in test/lib.test.mjs.

/** Only chats listed in config.allowedChats are read. Status updates and channels never are. */
export function isAllowed(jid, allowed) {
  if (!jid || typeof jid !== 'string') return false;
  if (jid === 'status@broadcast' || jid.endsWith('@newsletter') || jid.endsWith('@broadcast')) return false;
  return Array.isArray(allowed) && allowed.includes(jid);
}

/** Unwraps the containers WhatsApp puts around a message (disappearing, view once, edited, captions). */
export function unwrap(message) {
  let m = message || {};
  for (let i = 0; i < 5; i++) {
    const inner = m.ephemeralMessage?.message || m.viewOnceMessage?.message || m.viewOnceMessageV2?.message ||
      m.documentWithCaptionMessage?.message || m.editedMessage?.message;
    if (!inner) break;
    m = inner;
  }
  return m;
}

/** { text, media: { type, mime, name, size } | null } from a WhatsApp message. */
export function extract(message) {
  const m = unwrap(message);
  const text = m.conversation || m.extendedTextMessage?.text || m.imageMessage?.caption || m.documentMessage?.caption || '';
  let media = null;
  if (m.imageMessage) media = { type: 'image', mime: m.imageMessage.mimetype || 'image/jpeg', name: 'photo.jpg', size: Number(m.imageMessage.fileLength || 0) };
  else if (m.documentMessage) media = { type: 'document', mime: m.documentMessage.mimetype || 'application/octet-stream', name: m.documentMessage.fileName || 'file', size: Number(m.documentMessage.fileLength || 0) };
  return { text: String(text).slice(0, 5000), media };
}

/** Only photos and PDFs are worth sending to the books; voice notes, videos and stickers are skipped. */
export function wantedMedia(media, maxBytes) {
  if (!media) return false;
  const typeOk = media.mime.startsWith('image/') || media.mime === 'application/pdf';
  return typeOk && (!media.size || media.size <= maxBytes);
}

function toMillis(ts) {
  if (ts === null || ts === undefined) return Date.now();
  const n = typeof ts === 'object' && typeof ts.toNumber === 'function' ? ts.toNumber() : Number(ts);
  return isFinite(n) && n > 0 ? n * 1000 : Date.now();
}

/** The item sent to the Sheet. chatNames: { jid: name }. */
export function buildItem(msg, chatNames, extracted, file) {
  const jid = msg.key.remoteJid;
  return {
    messageId: 'wa-' + jid + '-' + msg.key.id,
    chat: chatNames[jid] || jid,
    sender: msg.key.fromMe ? 'me' : (msg.pushName || msg.key.participant || jid),
    text: extracted.text,
    at: new Date(toMillis(msg.messageTimestamp)).toISOString(),
    file: file || null
  };
}

/** Nothing to send: no text and no wanted file. */
export function isEmpty(extracted, hasFile) {
  return !hasFile && !extracted.text.trim();
}

/** Messages older than this (e.g. replayed after a long outage) are skipped. */
export function isRecent(msg, maxAgeHours, now = Date.now()) {
  return now - toMillis(msg.messageTimestamp) <= maxAgeHours * 3600000;
}

/** Groups queued items into POST batches under a size budget (files make items big). */
export function batches(items, maxItems = 10, maxBytes = 15 * 1024 * 1024) {
  const out = [];
  let cur = [], size = 0;
  for (const it of items) {
    const s = JSON.stringify(it).length;
    if (cur.length && (cur.length >= maxItems || size + s > maxBytes)) { out.push(cur); cur = []; size = 0; }
    cur.push(it);
    size += s;
  }
  if (cur.length) out.push(cur);
  return out;
}

/** Group list printed by "npm run link" so the owner can pick which chats to read. */
export function groupList(groups) {
  return Object.values(groups || {})
    .map((g) => ({ id: g.id, name: g.subject || '(no name)' }))
    .sort((a, b) => a.name.localeCompare(b.name))
    .map((g) => g.id + '   ' + g.name)
    .join('\n');
}

/** Checks config.json; returns a list of problems (empty = ok). */
export function checkConfig(c) {
  const p = [];
  if (!c || typeof c !== 'object') return ['config.json is missing or not valid JSON'];
  if (!/^https:\/\/script\.google\.com\/macros\/s\/[\w-]+\/exec$/.test(String(c.sheetUrl || ''))) p.push('sheetUrl must be the web app link ending in /exec');
  if (!/^[0-9a-f]{40,}$/.test(String(c.secret || ''))) p.push('secret must be the code from Fresko → Connect WhatsApp reader');
  if (!Array.isArray(c.allowedChats)) p.push('allowedChats must be a list (it can be empty while linking)');
  else c.allowedChats.forEach((j) => { if (!/@(g\.us|s\.whatsapp\.net|lid)$/.test(String(j))) p.push('allowedChats: "' + j + '" is not a chat id'); });
  return p;
}

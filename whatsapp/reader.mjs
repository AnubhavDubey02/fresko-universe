// Fresko WhatsApp reader. READ-ONLY: it never sends messages, reactions or read receipts.
//
//   npm run link   first time: pair with the phone, then print the group list
//   npm start      normal run (systemd keeps it running)
//
// Messages from chats in config.allowedChats are queued on disk (outbox/) and posted to
// the Fresko Sheet. A post that fails stays queued and is retried, so nothing is lost.

import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import makeWASocket, { DisconnectReason, downloadMediaMessage, fetchLatestBaileysVersion, useMultiFileAuthState } from 'baileys';
import P from 'pino';
import { batches, buildItem, checkConfig, extract, groupList, isAllowed, isEmpty, isRecent, wantedMedia } from './lib.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const CONFIG = path.join(here, 'config.json');
const AUTH = path.join(here, 'auth');
const OUTBOX = path.join(here, 'outbox');
const linkMode = process.argv.includes('--link');
const logger = P({ level: process.env.LOG_LEVEL || 'warn' });

const config = JSON.parse(fs.readFileSync(CONFIG, 'utf8'));
const problems = checkConfig(config);
if (problems.length && !(linkMode && problems.every((p) => p.startsWith('allowedChats')))) {
  console.error('config.json problems:\n- ' + problems.join('\n- '));
  process.exit(2);
}
const maxBytes = (config.maxFileMb || 10) * 1024 * 1024;
fs.mkdirSync(OUTBOX, { recursive: true, mode: 0o700 });
fs.mkdirSync(AUTH, { recursive: true, mode: 0o700 });

const chatNames = {};
let sock = null;

/** Every way to send is replaced, so even a coding mistake cannot send anything. */
function makeReadOnly(s) {
  const blocked = (name) => () => { throw new Error('Fresko reader is read-only: ' + name + ' is blocked'); };
  for (const name of ['sendMessage', 'relayMessage', 'sendReceipt', 'sendReceipts', 'readMessages', 'sendPresenceUpdate',
    'chatModify', 'groupCreate', 'groupLeave', 'groupParticipantsUpdate', 'updateProfileStatus', 'updateProfileName',
    'updateBlockStatus', 'sendMessageAck']) {
    if (typeof s[name] === 'function') s[name] = blocked(name);
  }
  return s;
}

function ask(question) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  return new Promise((resolve) => rl.question(question, (a) => { rl.close(); resolve(a.trim()); }));
}

function queue(item) {
  const name = Date.now() + '-' + Math.random().toString(36).slice(2, 8) + '.json';
  fs.writeFileSync(path.join(OUTBOX, name), JSON.stringify(item), { mode: 0o600 });
}

let statusNote = '';
async function post(items) {
  const res = await fetch(config.sheetUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ secret: config.secret, items, status: statusNote || undefined }),
    redirect: 'follow'
  });
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { /* not JSON */ }
  if (!json || !json.ok) throw new Error('Sheet did not accept the items: ' + (json?.error || res.status));
  statusNote = '';
  return json;
}

let lastHeartbeat = 0;
async function flush() {
  const files = fs.readdirSync(OUTBOX).filter((f) => f.endsWith('.json')).sort().slice(0, 50);
  const loaded = files.map((f) => ({ f, item: JSON.parse(fs.readFileSync(path.join(OUTBOX, f), 'utf8')) }));
  for (const group of batches(loaded.map((x) => x.item))) {
    await post(group);
    lastHeartbeat = Date.now();
    group.forEach((it) => { const x = loaded.find((l) => l.item === it); fs.unlinkSync(path.join(OUTBOX, x.f)); });
  }
  if (!loaded.length && (statusNote || Date.now() - lastHeartbeat > 3600000)) { // hourly "still running"
    await post([]);
    lastHeartbeat = Date.now();
  }
}

let backoff = 15000;
async function sender() {
  try { await flush(); backoff = 15000; } catch (err) {
    logger.warn({ err: String(err) }, 'post failed, will retry');
    backoff = Math.min(backoff * 2, 15 * 60000);
  }
  setTimeout(sender, backoff);
}

async function handle(msg) {
  const jid = msg.key?.remoteJid;
  if (!isAllowed(jid, config.allowedChats) || !msg.message || !isRecent(msg, config.maxAgeHours || 48)) return;
  const ex = extract(msg.message);
  let file = null;
  if (wantedMedia(ex.media, maxBytes)) {
    try {
      const ctx = typeof sock.updateMediaMessage === 'function' ? { logger, reuploadRequest: sock.updateMediaMessage } : undefined;
      const buf = await downloadMediaMessage(msg, 'buffer', {}, ctx);
      if (buf.length <= maxBytes) file = { name: ex.media.name, mime: ex.media.mime, base64: buf.toString('base64') };
    } catch (err) {
      logger.warn({ err: String(err) }, 'media download failed');
      ex.text = (ex.text ? ex.text + '\n' : '') + '[file could not be downloaded: ' + ex.media.name + ']';
    }
  }
  if (isEmpty(ex, !!file)) return;
  queue(buildItem(msg, chatNames, ex, file));
}

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH);
  let version;
  try { ({ version } = await fetchLatestBaileysVersion()); } catch { version = undefined; }
  sock = makeWASocket({
    version, logger, auth: state,
    markOnlineOnConnect: false,      // never shows "online"
    syncFullHistory: false,          // only new messages
    shouldSyncHistoryMessage: () => false,
    fireInitQueries: true,
    getMessage: async () => undefined
  });
  makeReadOnly(sock);

  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', async (u) => {
    if (u.qr && !sock.authState.creds.registered) {
      const phone = config.phone || await ask('Your WhatsApp number with country code, digits only (e.g. 9198xxxxxxxx): ');
      const code = await sock.requestPairingCode(phone.replace(/\D/g, ''));
      console.log('\nOn the phone: WhatsApp → Settings → Linked devices → Link a device → Link with phone number instead\nEnter this code: ' + code + '\n');
    }
    if (u.connection === 'open') {
      try {
        const groups = await sock.groupFetchAllParticipating();
        Object.values(groups).forEach((g) => { chatNames[g.id] = g.subject; });
        if (linkMode) {
          console.log('\nLinked. Your groups (copy the ids you want into allowedChats in config.json):\n\n' + groupList(groups) + '\n');
          setTimeout(() => process.exit(0), 3000);
          return;
        }
      } catch (err) { logger.warn({ err: String(err) }, 'could not read group names'); }
      statusNote = 'connected, reading ' + config.allowedChats.length + ' chat(s)';
      console.log(new Date().toISOString() + ' ' + statusNote);
    }
    if (u.connection === 'close') {
      const code = u.lastDisconnect?.error?.output?.statusCode;
      if (code === DisconnectReason.loggedOut) {
        statusNote = 'logged out of WhatsApp. Link it again (SETUP.md, "Link again").';
        console.error(statusNote);
        try { await flush(); } catch { /* the Sheet will notice the silence */ }
        process.exit(3); // systemd does not restart on 3; linking needs a person
      }
      setTimeout(start, 5000);
    }
  });
  sock.ev.on('messages.upsert', async ({ messages, type }) => {
    if (linkMode || (type !== 'notify' && type !== 'append')) return;
    for (const msg of messages) {
      try { await handle(msg); } catch (err) { logger.warn({ err: String(err) }, 'message skipped'); }
    }
  });
}

if (!linkMode) sender();
start();

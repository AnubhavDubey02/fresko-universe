// Fresko WhatsApp reader rules, made-up data only. Run: node --test whatsapp/test/lib.test.mjs
import test from 'node:test';
import assert from 'node:assert';
import { batches, buildItem, checkConfig, extract, groupList, isAllowed, isEmpty, isRecent, wantedMedia } from '../lib.mjs';

const G = '120363000000000001@g.us';

test('only listed chats are read; status and channels never', () => {
  assert.strictEqual(isAllowed(G, [G]), true);
  assert.strictEqual(isAllowed('120363000000000002@g.us', [G]), false);
  assert.strictEqual(isAllowed('status@broadcast', ['status@broadcast']), false);
  assert.strictEqual(isAllowed('123@newsletter', ['123@newsletter']), false);
  assert.strictEqual(isAllowed(undefined, [G]), false);
  assert.strictEqual(isAllowed(G, undefined), false);
});

test('text and captions are found inside wrapped messages', () => {
  assert.strictEqual(extract({ conversation: 'paid 4,50,000' }).text, 'paid 4,50,000');
  assert.strictEqual(extract({ ephemeralMessage: { message: { extendedTextMessage: { text: 'RTGS done' } } } }).text, 'RTGS done');
  const img = extract({ viewOnceMessageV2: { message: { imageMessage: { caption: 'slip', mimetype: 'image/jpeg', fileLength: 1000 } } } });
  assert.strictEqual(img.text, 'slip');
  assert.deepStrictEqual(img.media, { type: 'image', mime: 'image/jpeg', name: 'photo.jpg', size: 1000 });
  const doc = extract({ documentWithCaptionMessage: { message: { documentMessage: { caption: 'bill', mimetype: 'application/pdf', fileName: 'b.pdf' } } } });
  assert.strictEqual(doc.media.name, 'b.pdf');
  assert.strictEqual(extract({ stickerMessage: {} }).media, null);
});

test('only photos and PDFs within the size limit are kept', () => {
  assert.ok(wantedMedia({ mime: 'image/png', size: 10 }, 100));
  assert.ok(wantedMedia({ mime: 'application/pdf', size: 0 }, 100));
  assert.ok(!wantedMedia({ mime: 'image/png', size: 101 }, 100));
  assert.ok(!wantedMedia({ mime: 'audio/ogg', size: 10 }, 100));
  assert.ok(!wantedMedia(null, 100));
});

test('items carry a stable id, chat name and time; empty messages are skipped', () => {
  const msg = { key: { remoteJid: G, id: 'ABC', participant: '91000@s.whatsapp.net' }, pushName: 'Test Person', messageTimestamp: 1767225600 };
  const it = buildItem(msg, { [G]: 'Test Group' }, { text: 'hi 1' }, null);
  assert.strictEqual(it.messageId, 'wa-' + G + '-ABC');
  assert.strictEqual(it.chat, 'Test Group');
  assert.strictEqual(it.sender, 'Test Person');
  assert.strictEqual(it.at, '2026-01-01T00:00:00.000Z');
  assert.strictEqual(buildItem({ key: { remoteJid: G, id: 'X', fromMe: true } }, {}, { text: '' }, null).sender, 'me');
  assert.ok(isEmpty({ text: '  ' }, false));
  assert.ok(!isEmpty({ text: '' }, true));
});

test('old replayed messages are skipped', () => {
  const now = Date.UTC(2026, 0, 10);
  assert.ok(isRecent({ messageTimestamp: now / 1000 - 3600 }, 48, now));
  assert.ok(!isRecent({ messageTimestamp: now / 1000 - 72 * 3600 }, 48, now));
  assert.ok(isRecent({ messageTimestamp: { toNumber: () => now / 1000 } }, 48, now));
});

test('batches respect item count and size', () => {
  const small = Array.from({ length: 25 }, (_, i) => ({ i }));
  assert.deepStrictEqual(batches(small).map((b) => b.length), [10, 10, 5]);
  const big = [{ f: 'x'.repeat(600) }, { f: 'x'.repeat(600) }, { f: 'x' }];
  assert.deepStrictEqual(batches(big, 10, 1000).map((b) => b.length), [1, 2]);
  assert.deepStrictEqual(batches([]), []);
});

test('group list is sorted by name and config is checked', () => {
  assert.strictEqual(groupList({ a: { id: '2@g.us', subject: 'Zeta' }, b: { id: '1@g.us', subject: 'Alpha' } }), '1@g.us   Alpha\n2@g.us   Zeta');
  const good = { sheetUrl: 'https://script.google.com/macros/s/AKfy-ab_12/exec', secret: 'a'.repeat(64), allowedChats: [G] };
  assert.deepStrictEqual(checkConfig(good), []);
  assert.strictEqual(checkConfig({ ...good, sheetUrl: 'http://evil.example/exec' }).length, 1);
  assert.strictEqual(checkConfig({ ...good, secret: 'short' }).length, 1);
  assert.strictEqual(checkConfig({ ...good, allowedChats: ['not a chat'] }).length, 1);
  assert.ok(checkConfig(null).length);
});

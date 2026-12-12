// Fresko Books Telegram text, with made-up data only. Run: node --test sheets/test/bot.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const C = require('../Core.js');
const T = require('../BotText.js');

const A = (o) => Object.assign({ status: 'APPROVED' }, o);

test('draft messages read plainly and show what the checks will say', () => {
  const r = T.describe('Receipts', { entryNo: 7, debtor: 'D1', kind: 'BANK', date: new Date(2026, 0, 5), amount: 250000, mode: 'RTGS', reference: 'REF1' });
  assert.strictEqual(r, 'Receipt — entry 7\nD1 • Bank • 05-01-2026\n₹2,50,000\nRTGS • REF1');
  const onBehalf = T.describe('Receipts', { debtor: 'D1', kind: 'ON_BEHALF', date: 'x', amount: '3,00,000' });
  assert.match(onBehalf, /^Receipt — new entry/);
  assert.match(onBehalf, /₹3,00,000 paid to \?/);
  assert.match(onBehalf, /Check before approving: Paid to is missing/);
  assert.strictEqual(T.describe('Sales', { container: 'TEST-1', lotNo: 'L1', description: '90 Count', qty: 10, unit: 'Boxes', rate: 3100 }),
    'Sale line — TEST-1\nLot L1 • 90 Count\n10 Boxes @ ₹3,100 = ₹31,000');
  assert.match(T.describe('Sales', { container: 'TEST-1', qty: 10 }), /10 — no rate yet$/);
  assert.match(T.describe('Sales', { container: 'TEST-1', qty: 2000, amount: 262550 }), /2000 \(lump sum\) = ₹2,62,550$/);
  assert.match(T.describe('Receipts', { debtor: 'D1', kind: 'BANK', date: 'x', amount: 'abc' }), /abc \(unreadable\)/);
});

test('button data stays short and only decodes what we sent', () => {
  const data = T.encode('a', 'Receipts', 123, '0a1b2c3d');
  assert.strictEqual(data, 'a|R|123|0a1b2c3d');
  assert.ok(Buffer.byteLength(T.encode('r', 'Containers', 99999, 'ffffffff')) <= 64);
  assert.deepStrictEqual(T.decode(data), { action: 'a', tab: 'Receipts', row: 123, fp: '0a1b2c3d' });
  ['', 'a|X|1|0a1b2c3d', 'x|R|1|0a1b2c3d', 'a|R|1; drop|0a1b2c3d', 'a|R|1|ZZ', 'a|R|1|0a1b2c3d|extra'].forEach((bad) => assert.strictEqual(T.decode(bad), null, bad));
});

test('fingerprint changes when any value or the status changes', () => {
  const keys = ['amount', 'date', 'status'];
  const base = T.fingerprintSource(keys, { amount: 100, date: new Date(2026, 0, 1), status: 'DRAFT' });
  assert.notStrictEqual(base, T.fingerprintSource(keys, { amount: 101, date: new Date(2026, 0, 1), status: 'DRAFT' }));
  assert.notStrictEqual(base, T.fingerprintSource(keys, { amount: 100, date: new Date(2026, 0, 2), status: 'DRAFT' }));
  assert.notStrictEqual(base, T.fingerprintSource(keys, { amount: 100, date: new Date(2026, 0, 1), status: 'APPROVED' }));
  assert.strictEqual(base, T.fingerprintSource(keys, { amount: 100, date: new Date(2026, 0, 1), status: 'DRAFT', other: 1 }));
});

test('status lists open containers and never shows unknown as zero', () => {
  const data = {
    containers: [A({ id: 'T-1', shortName: 'One', debtor: 'D1', payOrder: 1, ratesStatus: 'FINAL' }),
      A({ id: 'T-2', shortName: 'Two', debtor: 'D1', payOrder: 2, ratesStatus: 'PENDING' })],
    sales: [A({ id: 'S1', container: 'T-1', debtor: 'D1', qty: 10, rate: 100 }), A({ id: 'S2', container: 'T-2', debtor: 'D1', qty: 5 })],
    receipts: [A({ entryNo: 1, debtor: 'D1', kind: 'BANK', amount: 400 })]
  };
  const text = T.status(C.waterfall(data, 'D1'), 'D1 TRADERS');
  assert.match(text, /^D1 TRADERS — balance pending: ₹600/);
  assert.match(text, /One \(T-1\): Balance Due ₹600/);
  assert.match(text, /Two \(T-2\): Rates Pending$/m);
  assert.ok(!/Two \(T-2\): Rates Pending ₹0/.test(text));
});

test('phone words, commands and container text are understood', () => {
  assert.deepStrictEqual(T.command('Container PDF'), { cmd: '/pdf', arg: '' });
  assert.deepStrictEqual(T.command(' status '), { cmd: '/status', arg: '' });
  assert.deepStrictEqual(T.command('/pdf@FreskoBot ARKU-1'), { cmd: '/pdf', arg: 'ARKU-1' });
  assert.deepStrictEqual(T.command('/PDF'), { cmd: '/pdf', arg: '' });
  assert.deepStrictEqual(T.command('ARKU-5034679'), { cmd: '', arg: 'ARKU-5034679' });
});

test('container buttons fit Telegram limits and decode back safely', () => {
  const list = [A({ id: 'OLD-1', shortName: 'Old', payOrder: 1 }), A({ id: 'NEW-2', shortName: 'New', payOrder: 2 }),
    { id: 'DRAFT-3', status: 'DRAFT', payOrder: 3 }, A({ id: 'bad|id', payOrder: 4 })];
  const rows = T.containerButtons(list);
  assert.deepStrictEqual(rows.map((r) => r[0].callback_data), ['d|NEW-2', 'd|OLD-1']);
  assert.strictEqual(rows[0][1].callback_data, 'x|NEW-2');
  rows.forEach((r) => r.forEach((b) => assert.ok(Buffer.byteLength(b.callback_data) <= 64)));
  assert.deepStrictEqual(T.decodePdf('x|NEW-2'), { expenses: true, id: 'NEW-2' });
  ['d|', 'q|NEW-2', 'd|a|b', 'a|R|1|0a1b2c3d'].forEach((bad) => assert.strictEqual(T.decodePdf(bad), null, bad));
  assert.strictEqual(T.decode('d|NEW-2'), null);
});

test('container lookup ignores case, spaces and dashes, and only finds approved ones', () => {
  const list = [A({ id: 'ARKU-1234567', shortName: '4th Apple' }), { id: 'SEGU-7654321', shortName: 'Red Globe', status: 'DRAFT' }];
  assert.strictEqual(T.matchContainer(list, 'arku1234567').id, 'ARKU-1234567');
  assert.strictEqual(T.matchContainer(list, '4TH APPLE').id, 'ARKU-1234567');
  assert.strictEqual(T.matchContainer(list, 'SEGU-7654321'), null);
  assert.strictEqual(T.matchContainer(list, ''), null);
});

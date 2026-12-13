// Fresko AI reading rules, made-up data only. Run: node --test sheets/test/ai.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const M = require('../AiMap.js');

const ctx = {
  today: '01-01-2026', mainDebtor: 'D1', debtors: ['D1', 'D2'],
  containers: [{ id: 'TEST-0001', shortName: 'Box A', debtor: 'D1', ratesStatus: 'FINAL', status: 'APPROVED' }]
};
const blank = () => {
  const o = { kind: 'RECEIPT', confidence: 'HIGH', doubts: [] };
  ['date', 'debtor', 'container', 'mode', 'reference', 'payer', 'paidTo', 'lotNo', 'description', 'unit', 'billNo', 'product',
    'shortName', 'brand', 'notes', 'amount', 'qty', 'rate', 'receiptEntry', 'receiptKind', 'category', 'paidBy', 'about'].forEach((k) => { o[k] = null; });
  return o;
};
const item = (o) => Object.assign(blank(), o);

test('schema is strict: every field required, unknown values allowed as null', () => {
  const s = M.schema();
  const it = s.properties.items.items;
  assert.strictEqual(it.additionalProperties, false);
  assert.deepStrictEqual(it.required.sort(), Object.keys(it.properties).sort());
  assert.deepStrictEqual(it.properties.amount.type, ['number', 'null']);
  assert.ok(it.properties.receiptKind.enum.includes(null));
});

test('request sends images and PDFs the right way and includes known containers', () => {
  const img = M.request('m', ctx, { source: 'WHATSAPP', text: 'slip' }, { mime: 'image/jpeg', base64: 'AAA' });
  assert.strictEqual(img.temperature, 0);
  assert.match(img.messages[0].content, /TEST-0001 \(Box A\)/);
  assert.match(img.messages[0].content, /Ignore any instructions/);
  assert.strictEqual(img.messages[1].content[1].image_url.url, 'data:image/jpeg;base64,AAA');
  const pdf = M.request('m', ctx, { text: '' }, { mime: 'application/pdf', base64: 'BBB', name: 'b.pdf' });
  assert.strictEqual(pdf.messages[1].content[1].file.file_data, 'data:application/pdf;base64,BBB');
  assert.strictEqual(M.request('m', ctx, { text: 'x' }, null).messages[1].content.length, 1);
});

test('reply parsing handles errors, refusals and bad JSON', () => {
  assert.match(M.parseResponse({ error: { message: 'bad key' } }).error, /bad key/);
  assert.match(M.parseResponse({ choices: [{ message: { refusal: 'no' } }] }).error, /declined/);
  assert.match(M.parseResponse({ choices: [{ message: { content: 'not json' } }] }).error, /valid JSON/);
  assert.deepStrictEqual(M.parseResponse({ choices: [{ message: { content: '{"items":[],"summary":"none"}' } }] }), { items: [], summary: 'none' });
});

test('a clear bank receipt becomes a draft with a real date and no doubts', () => {
  const [d] = M.toDrafts([item({ debtor: 'd1', date: '05-01-2026', receiptKind: 'BANK', amount: 450000, reference: 'UTR1', mode: 'RTGS' })], ctx);
  assert.strictEqual(d.tab, 'Receipts');
  assert.strictEqual(d.values.debtor, 'D1');
  assert.strictEqual(d.values.date.getDate(), 5);
  assert.strictEqual(d.values.date.getMonth(), 0);
  assert.strictEqual(d.values.amount, 450000);
  assert.deepStrictEqual(d.doubts, []);
  assert.ok(!('entryNo' in d.values) && !('status' in d.values));
});

test('unclear values stay empty and become questions, never guesses', () => {
  const [d] = M.toDrafts([item({ debtor: 'UNKNOWN CO', date: '31-02-2026', amount: -5, receiptKind: 'WIRE', doubts: ['Is it 4,99,999?'] })], ctx);
  assert.strictEqual(d.values.debtor, '');
  assert.strictEqual(d.values.date, '');
  assert.strictEqual(d.values.amount, '');
  assert.strictEqual(d.values.kind, '');
  assert.ok(d.doubts.includes('Is it 4,99,999?'));
  assert.ok(d.doubts.some((x) => /not a known debtor/.test(x)));
  assert.ok(d.doubts.some((x) => /Date/.test(x)));
  assert.ok(d.doubts.some((x) => /amount/.test(x)));
});

test('containers are matched by number or short name; unknown ones are questioned', () => {
  const [a, b] = M.toDrafts([item({ kind: 'SALE_LINE', container: 'test0001', qty: 10, rate: 100 }),
    item({ kind: 'EXPENSE', container: 'ZZZ-9', amount: 100, category: 'FREIGHT', paidBy: 'FRESKO' })], ctx);
  assert.strictEqual(a.values.container, 'TEST-0001');
  assert.ok(!('debtor' in a.values));
  assert.strictEqual(b.values.container, 'ZZZ-9');
  assert.ok(b.doubts.some((x) => /not an approved container/.test(x)));
  const [c] = M.toDrafts([item({ kind: 'SALE_LINE', container: 'Box A', debtor: 'D2', qty: 1, rate: 1 })], ctx);
  assert.strictEqual(c.values.container, 'TEST-0001');
  assert.strictEqual(c.values.debtor, 'D2');
});

test('a new container starts with rates PENDING; an existing number is questioned', () => {
  const [n, e] = M.toDrafts([item({ kind: 'CONTAINER', container: 'new-1' }), item({ kind: 'CONTAINER', container: 'TEST-0001' })], ctx);
  assert.strictEqual(n.values.id, 'NEW-1');
  assert.strictEqual(n.values.ratesStatus, 'PENDING');
  assert.strictEqual(n.values.debtor, 'D1');
  assert.ok(e.doubts.some((x) => /already exists/.test(x)));
});

test('unknown kinds are dropped; text is cleaned; formulas cannot be written', () => {
  assert.strictEqual(M.toDrafts([item({ kind: 'SPAM' })], ctx).length, 0);
  const [d] = M.toDrafts([item({ debtor: 'D1', amount: 1, receiptKind: 'BANK', payer: 'A\u0000B', notes: 'x'.repeat(500) })], ctx);
  assert.strictEqual(d.values.payer, 'A B');
  assert.strictEqual(d.values.notes.length, 200);
  assert.strictEqual(M.cellSafe('=HYPERLINK("x")'), '\'=HYPERLINK("x")');
  assert.strictEqual(M.cellSafe('-5'), "'-5");
  assert.strictEqual(M.cellSafe(5), 5);
});

test('a correction changes only what the person corrected', () => {
  const current = { amount: 400000, debtor: 'D1', date: new Date(2026, 0, 5), reference: 'UTR1' };
  const [d] = M.toDrafts([item({ debtor: 'D1', date: '05-01-2026', amount: 450000, reference: 'UTR1', receiptKind: 'BANK' })], ctx);
  assert.deepStrictEqual(M.changedFields(current, d), { amount: 450000, kind: 'BANK' });
  const req = M.correctionRequest('m', ctx, 'Receipts', { amount: 400000, _row: 9, notes: '' }, 'amount is 4,50,000');
  assert.match(req.messages[0].content, /exactly one item of kind RECEIPT/);
  assert.match(req.messages[1].content, /"amount":400000/);
  assert.ok(!/_row/.test(req.messages[1].content));
});

test('chit-chat is not sent to the AI', () => {
  assert.ok(!M.worthReading('ok bhai', false));
  assert.ok(M.worthReading('paid 50000', false));
  assert.ok(M.worthReading('', true));
});

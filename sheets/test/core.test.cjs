// Fresko Books rules, with made-up numbers only. Run: node --test sheets/test/core.test.cjs
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const C = require('../Core.js');
const H = require('../PdfHtml.js');

const A = (o) => Object.assign({ status: 'APPROVED' }, o);
const box = (id, container, qty, rate, extra) => A(Object.assign({ id, container, qty, rate, unit: 'Boxes' }, extra));

function books() {
  return {
    containers: [
      A({ id: 'TEST-0001', shortName: 'Box A', product: 'Test Apple', debtor: 'D1', payOrder: 1, ratesStatus: 'FINAL' }),
      A({ id: 'TEST-0002', shortName: 'Box B', product: 'Test Pear', debtor: 'D1', payOrder: 2, ratesStatus: 'FINAL' }),
      A({ id: 'TEST-0003', shortName: 'Box C', product: 'Test Plum', debtor: 'D1', payOrder: 3, ratesStatus: 'PROVISIONAL' }),
      A({ id: 'TEST-0004', shortName: 'Box D', product: 'Test Grape', debtor: 'D1', payOrder: 4, ratesStatus: 'PENDING' })
    ],
    sales: [
      box('S-1', 'TEST-0001', 10, 1000, { debtor: 'D1' }), box('S-2', 'TEST-0001', 5, 1200, { debtor: 'D1' }),
      box('S-3', 'TEST-0002', 20, 500, { debtor: 'D1' }),
      box('S-4', 'TEST-0003', 8, 750, { debtor: 'D1' }),
      box('S-5', 'TEST-0004', 30, '', { debtor: 'D1' }),
      Object.assign(box('S-6', 'TEST-0002', 99, 99999, { debtor: 'D1' }), { status: 'DRAFT' })
    ],
    receipts: [
      A({ entryNo: 2, debtor: 'D1', kind: 'BANK', amount: 9000, reference: 'R2' }),
      A({ entryNo: 1, debtor: 'D1', kind: 'BANK', amount: 12000, reference: 'R1' }),
      A({ entryNo: 3, debtor: 'D1', kind: 'ON_BEHALF', amount: 2000, paidTo: 'Agent' }),
      A({ entryNo: 4, debtor: 'D1', kind: 'BANK', amount: 99999, status: 'REJECTED' })
    ]
  };
}

test('Indian number format, and unknown is never zero', () => {
  assert.strictEqual(C.formatINR(1460669600), '1,46,06,696');
  assert.strictEqual(C.formatINR(304517, 2), '3,045.17');
  assert.strictEqual(C.formatINR(99900), '999');
  assert.strictEqual(C.formatINR(null), 'UNKNOWN');
  assert.strictEqual(C.toPaise('₹4,99,999.00'), 49999900);
  assert.strictEqual(C.toNumber(''), null);
  assert.ok(Number.isNaN(C.toNumber('abc')));
});

test('waterfall fills containers in pay order with receipts in entry order', () => {
  const w = C.waterfall(books(), 'D1');
  const [a, b, c, d] = w.rows;
  assert.strictEqual(a.sale.amount, 1600000);           // 10x1000 + 5x1200, draft line ignored
  assert.strictEqual(a.status, 'CLEARED');
  assert.strictEqual(b.sale.amount, 1000000);
  assert.strictEqual(b.status, 'BALANCE_DUE');
  assert.strictEqual(b.pending, 300000);
  assert.strictEqual(c.sale.amount, 600000);             // provisional rates still count
  assert.strictEqual(c.status, 'FULL_PENDING');
  assert.strictEqual(d.status, 'RATES_PENDING');
  assert.strictEqual(d.sale.amount, null);
  assert.strictEqual(d.pending, null);
  assert.strictEqual(w.totals.receipts, 2300000);        // rejected receipt not counted
  assert.strictEqual(w.totals.pricedSales, 3200000);
  assert.strictEqual(w.totals.cleared, 1600000);
  assert.strictEqual(w.totals.pending, 900000);
  assert.strictEqual(w.totals.carryForwardTo.id, 'TEST-0002');
  assert.strictEqual(w.totals.carryForward, 700000);
  assert.strictEqual(w.totals.byKind.ON_BEHALF.amount, 200000);
});

test('a receipt that crosses a container is split and the rest carries forward', () => {
  const w = C.waterfall(books(), 'D1');
  const e1 = w.receipts.find((s) => s.receipt.entryNo === 1);
  const e2 = w.receipts.find((s) => s.receipt.entryNo === 2);
  assert.strictEqual(C.allocationText(e1), 'Box A');
  assert.strictEqual(C.allocationText(e2), '₹4,000 Box A (CLEARED) / ₹5,000 Box B');
  assert.strictEqual(C.allocationSummary(w.rows[1]), 'Residual from Entry 2 (₹5,000) + Entry 3 Cash (₹2,000)');
  assert.strictEqual(C.allocationSummary(w.rows[2]), '');
});

test('money that has nowhere to go is shown as unallocated, not lost', () => {
  const data = books();
  data.receipts.push(A({ entryNo: 5, debtor: 'D1', kind: 'CASH', amount: 50000 }));
  const w = C.waterfall(data, 'D1');
  assert.strictEqual(w.totals.unallocated, 4100000);
  assert.strictEqual(w.totals.pending, 0);
  assert.match(C.allocationText(w.receipts.find((s) => s.receipt.entryNo === 5)), /₹41,000 unallocated/);
});

test('lump-sum line counts its amount; a wrong amount is flagged', () => {
  const c = A({ id: 'TEST-0009', debtor: 'D1', ratesStatus: 'FINAL' });
  const lump = C.containerSale(c, [A({ id: 'L', container: 'TEST-0009', debtor: 'D1', qty: 100, amount: 2500 })], 'D1');
  assert.strictEqual(lump.amount, 250000);
  const wrong = C.containerSale(c, [A({ id: 'W', container: 'TEST-0009', debtor: 'D1', qty: 2, rate: 100, amount: 300 })], 'D1');
  assert.strictEqual(wrong.amount, 20000);
  assert.strictEqual(wrong.issues.length, 1);
  const none = C.containerSale(c, [], 'D1');
  assert.strictEqual(none.amount, null);
  const noRate = C.containerSale(c, [A({ id: 'N', container: 'TEST-0009', debtor: 'D1', qty: 5 })], 'D1');
  assert.strictEqual(noRate.amount, null);
  assert.match(noRate.issues[0], /rate missing although rates are FINAL/);
  const pending = C.containerSale(Object.assign({}, c, { ratesStatus: 'PENDING' }), [A({ id: 'P', container: 'TEST-0009', debtor: 'D1', qty: 5 })], 'D1');
  assert.deepStrictEqual(pending.issues, []);
});

test('another debtor on the same container is kept separate', () => {
  const data = books();
  data.sales.push(box('S-9', 'TEST-0001', 4, 900, { debtor: 'D2' }));
  data.receipts.push(A({ entryNo: 1, debtor: 'D2', kind: 'BANK', amount: 1000 }));
  const d2 = C.waterfall(data, 'D2');
  assert.strictEqual(d2.totals.pricedSales, 360000);
  assert.strictEqual(d2.totals.pending, 260000);
  assert.strictEqual(C.waterfall(data, 'D1').totals.pricedSales, 3200000);
});

test('validation explains what is missing', () => {
  assert.deepStrictEqual(C.validate('Receipts', { debtor: 'D1', date: '01-01-2026', amount: 10, kind: 'BANK' }), []);
  assert.ok(C.validate('Receipts', { debtor: 'D1', date: 'x', amount: 10, kind: 'ON_BEHALF' }).some((p) => /Paid to/.test(p)));
  assert.ok(C.validate('Receipts', { debtor: 'D1', date: 'x', amount: -5, kind: 'BANK' }).some((p) => /positive/.test(p)));
  assert.ok(C.validate('Containers', { id: 'X', debtor: 'D1', ratesStatus: 'MAYBE' }).length);
  assert.ok(C.validate('Expenses', { container: 'X', category: 'FREIGHT', paidTo: 'Y', amount: 5, paidBy: 'DEBTOR' }).some((p) => /receipt entry/.test(p)));
  assert.deepStrictEqual(C.duplicateReceipts([A({ entryNo: 1, reference: 'ab1' }), A({ entryNo: 2, reference: 'AB1 ' })]).length, 1);
});

const brand = { name: 'Fresko Universal', tagline: 'BEYOND BOUNDARIES • SINCE 2012', address1: 'Line 1', address2: 'Line 2',
  debtorName: 'D1 TRADERS', logo: '', today: '01 Jan 2026' };

test('container statement has the three sections and escapes text', () => {
  const data = books();
  data.containers[0].notes = '<script>alert(1)</script>';
  const w = C.waterfall(data, 'D1');
  const html = H.containerStatement(brand, data.containers[0], w.rows[0], w);
  assert.match(html, /1\. CONTAINER &amp; STORAGE DETAILS/);
  assert.match(html, /2\. COUNT-WISE SALE SUMMARY \(15 BOXES\)/);
  assert.match(html, /3\. D1 PAYMENT ALLOCATION/);
  assert.match(html, /Avg: 1,066\.67/);
  assert.match(html, /FULLY CLEARED/);
  assert.ok(!html.includes('<script>alert'));
  assert.match(H.fileName(brand, data.containers[0], w.rows[0]), /^Fresko_Universal_-_Box_A_\(TEST-0001\)_-_CLEARED$/);
});

test('rates-pending statement says UNKNOWN, not 0', () => {
  const data = books();
  const w = C.waterfall(data, 'D1');
  const html = H.containerStatement(brand, data.containers[3], w.rows[3], w);
  assert.match(html, /RATES PENDING/);
  assert.match(html, /UNKNOWN/);
  assert.ok(!/BALANCE OUTSTANDING[^<]*<\/td><td class="r">0/.test(html));
});

test('master waterfall shows control summary, waterfall, other debtors, register', () => {
  const data = books();
  data.sales.push(box('S-9', 'TEST-0001', 4, 900, { debtor: 'D2' }));
  const w = C.waterfall(data, 'D1');
  const html = H.masterWaterfall(brand, w, [C.waterfall(data, 'D2')], [A({ id: 'Q-1', container: 'TEST-0002', description: 'Rate query' })], data.containers);
  ['1. CONTROL SUMMARY', '2. CONTAINER-WISE WATERFALL', '3. OTHER DEBTORS', '4. COMPLETE D1 TRADERS RECEIPT REGISTER', 'Open query on TEST-0002', 'rates are provisional']
    .forEach((s) => assert.ok(html.includes(s), s));
  assert.ok(html.includes('EXCL. BOX D'));
  assert.ok(html.includes('Cash from D1 → Paid to Agent'));
});

test('expense sheet links debtor-paid bills to an on-behalf receipt', () => {
  const data = books();
  const ex = [A({ id: 'E-1', container: 'TEST-0001', category: 'FREIGHT', paidTo: 'Line', amount: 1500, paidBy: 'FRESKO' }),
    A({ id: 'E-2', container: 'TEST-0001', category: 'CLEARING_AGENT', paidTo: 'CHA', amount: 2000, paidBy: 'DEBTOR', receiptEntry: 3 }),
    A({ id: 'E-3', container: 'TEST-0001', category: 'OTHER', paidTo: 'X', amount: 10, paidBy: 'DEBTOR', receiptEntry: 1 })];
  const html = H.expenseSheet(brand, data.containers[0], ex, data.receipts);
  assert.ok(html.includes('3,510'));
  assert.ok(html.includes('Receipt entry 1 is not marked as paid on our behalf'));
  const none = H.expenseSheet(brand, data.containers[1], [], data.receipts);
  assert.ok(none.includes('UNKNOWN'));
});

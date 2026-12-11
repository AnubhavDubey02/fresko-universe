/**
 * Fresko Books - HTML for the PDFs, matching the current Fresko statement layout.
 * Pure functions (no Google services) so they are tested in Node.
 * Every value is HTML-escaped; unknown amounts print as UNKNOWN, never 0.
 */
var FreskoPdfHtml = (function () {
  'use strict';
  // Resolved on first use: Apps Script does not guarantee file load order.
  var C = null;
  function core() { return C || (C = typeof FreskoCore !== 'undefined' ? FreskoCore : require('./Core.js')); }
  var GREEN = '#174a33', GOLD = '#a8832f', HIGHLIGHT = '#fdf6e3', ALERT = '#7c2d12';

  function escape(v) {
    return String(v === null || v === undefined ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function money(paise) { return paise === null || paise === undefined ? 'UNKNOWN' : C.formatINR(paise); }
  function rate(v) { var p = C.toPaise(v); return p === null || isNaN(p) ? '—' : C.formatINR(p); }
  function lineAmount(l) {
    var q = C.toNumber(l.qty), r = C.toNumber(l.rate);
    if (r !== null && !isNaN(r) && q !== null && !isNaN(q)) return C.formatINR(Math.round(q * r * 100));
    var stated = C.toPaise(l.amount);
    return stated === null || isNaN(stated) ? 'UNKNOWN' : C.formatINR(stated);
  }
  function dateText(v, b) {
    if (!v) return '';
    if (Object.prototype.toString.call(v) === '[object Date]') {
      if (typeof Utilities !== 'undefined') return Utilities.formatDate(v, b.tz, 'dd-MM-yyyy');
      return [String(v.getDate()).padStart(2, '0'), String(v.getMonth() + 1).padStart(2, '0'), v.getFullYear()].join('-');
    }
    return String(v);
  }

  var CSS = [
    '@page{size:A4;margin:14mm 12mm}',
    'body{font-family:Arial,Helvetica,sans-serif;color:#1f2937;font-size:10.5pt}',
    '.top{border-top:3px solid ' + GOLD + ';padding-top:10px;width:100%}',
    '.brand td{vertical-align:top}',
    '.name{font-family:Georgia,serif;color:' + GREEN + ';font-size:22pt;font-weight:bold;line-height:1.05}',
    '.tag{color:' + GOLD + ';font-size:8.5pt;font-weight:bold;letter-spacing:2px}',
    '.addr{text-align:right;font-size:9.5pt;color:#374151}',
    '.bar{background:' + GREEN + ';color:#fff;border-bottom:3px solid ' + GOLD + ';margin-top:12px}',
    '.bar td{padding:10px 12px;font-weight:bold}',
    '.bar .t{font-size:13pt;letter-spacing:0.5px}',
    '.bar .d{color:#f5e6b8;font-size:9.5pt;text-align:right}',
    'h2{color:' + GREEN + ';font-size:12pt;margin:18px 0 6px;padding-bottom:4px;border-bottom:2px solid ' + GOLD + '}',
    'table.g{width:100%;border-collapse:collapse}',
    'table.g th{background:' + GREEN + ';color:#fff;text-align:left;padding:7px 8px;font-size:9.5pt}',
    'table.g td{border:1px solid #d1d5db;padding:6px 8px;font-size:9.5pt}',
    '.r{text-align:right}', '.c{text-align:center}',
    'tr.total td{background:' + GREEN + ';color:#fff;font-weight:bold}',
    'tr.hl td{background:' + HIGHLIGHT + ';color:' + ALERT + ';font-weight:bold}',
    'tr.sub td{background:#eef2ef;font-weight:bold}',
    '.ok{color:' + GREEN + ';font-weight:bold}', '.due{color:' + ALERT + ';font-weight:bold}',
    '.k{font-weight:bold;background:#f3f4f6}',
    '.notes{border-left:4px solid ' + GOLD + ';background:' + HIGHLIGHT + ';padding:8px 12px;margin-top:14px;font-size:9.5pt}',
    '.foot{border-top:2px solid ' + GOLD + ';margin-top:24px;padding-top:6px;font-size:8.5pt;font-weight:bold;color:' + GREEN + '}'
  ].join('');

  function page(b, title, subtitle, body) {
    var logo = b.logo ? '<img src="' + b.logo + '" style="height:64px">' : '';
    return '<html><head><meta charset="utf-8"><style>' + CSS + '</style></head><body>' +
      '<div class="top"><table class="brand" width="100%"><tr>' +
      '<td width="72">' + logo + '</td>' +
      '<td><div class="name">' + escape(b.name.toUpperCase()).replace(' ', '<br>') + '</div><div class="tag">' + escape(b.tagline) + '</div></td>' +
      '<td class="addr">' + escape(b.address1) + '<br>' + escape(b.address2) + '</td></tr></table></div>' +
      '<table class="bar" width="100%"><tr><td class="t">' + escape(title) + '</td><td class="d">' + escape(subtitle) + '</td></tr></table>' +
      body +
      '<div class="foot">' + escape((b.name + ' — ' + b.tagline.replace(/\s*•\s*/, ' ')).toUpperCase()) + '</div>' +
      '</body></html>';
  }

  function statusClass(status) { return status === 'CLEARED' ? 'ok' : 'due'; }

  function containerStatement(b, c, row, w) {
    core();
    var sale = row.sale;
    var unit = (sale.lines[0] && sale.lines[0].unit) || 'Boxes';
    var status = C.STATUS_TEXT[row.status];
    var title = String(c.product || c.shortName || '').toUpperCase() + ' — ' + c.id;
    var body = '<h2>1. CONTAINER &amp; STORAGE DETAILS</h2>' +
      '<table class="g"><tr><td class="k">Container No.</td><td>' + escape(c.id) + (c.receiptNo ? ' (Receipt #' + escape(c.receiptNo) + ')' : '') + '</td>' +
      '<td class="k">Sale / Receipt Date</td><td>' + escape(dateText(c.saleDate, b)) + '</td></tr>' +
      '<tr><td class="k">Product / Brand</td><td>' + escape(c.product) + (c.brand ? ' / ' + escape(c.brand) : '') + '</td>' +
      '<td class="k">Stock Status</td><td>' + escape(c.stockStatus || '') + '</td></tr></table>';
    var qtyText = sale.qty === null ? 'UNKNOWN' : C.formatQty(sale.qty);
    body += '<h2>2. COUNT-WISE SALE SUMMARY (' + escape(qtyText + ' ' + unit.toUpperCase()) + ')</h2>' +
      '<table class="g"><tr><th class="c">Lot No.</th><th>Count / Description</th><th class="r">Qty (' + escape(unit) + ')</th>' +
      '<th class="r">Rate (₹/' + escape(unit.replace(/es$|s$/, '')) + ')</th><th class="r">Amount (₹)</th></tr>';
    sale.lines.forEach(function (l) {
      body += '<tr><td class="c">' + escape(l.lotNo) + '</td><td>' + escape(l.description) + '</td><td class="r">' + escape(C.formatQty(C.toNumber(l.qty))) +
        '</td><td class="r">' + escape(rate(l.rate)) + '</td><td class="r">' + escape(lineAmount(l)) + '</td></tr>';
    });
    body += '<tr class="total"><td colspan="2">TOTAL SALE VALUE (' + escape(c.id) + ')</td><td class="r">' + escape(qtyText) + '</td>' +
      '<td class="r">' + (sale.average === null ? '' : 'Avg: ' + escape(C.formatINR(sale.average, 2))) + '</td><td class="r">' + escape(money(sale.amount)) + '</td></tr></table>';
    var who = b.debtorName && c.debtor === w.debtor ? b.debtorName.split(' ')[0] : c.debtor;
    body += '<h2>3. ' + escape(String(who).toUpperCase()) + ' PAYMENT ALLOCATION &amp; BALANCE DUE</h2>' +
      '<table class="g"><tr><th>Particulars</th><th class="r">Amount (₹)</th></tr>' +
      '<tr><td>Total Sale Value (' + escape(qtyText + ' ' + unit) + ')</td><td class="r">' + escape(money(sale.amount)) + '</td></tr>';
    if (sale.amount !== null) {
      body += '<tr><td>Less: ' + escape(C.allocationSummary(row) || 'No payments allocated yet') + '</td><td class="r">' + escape(money(row.allocated)) + '</td></tr>';
      body += row.pending === 0
        ? '<tr class="total"><td>FULLY CLEARED (' + escape(c.id) + ')</td><td class="r">0</td></tr>'
        : '<tr class="hl"><td>BALANCE OUTSTANDING FROM ' + escape(String(who).toUpperCase()) + ' (' + escape(c.id) + ')</td><td class="r">' + escape(money(row.pending)) + '/-</td></tr>';
    } else {
      body += '<tr class="hl"><td>RATES PENDING: balance is UNKNOWN until rates are final</td><td class="r">UNKNOWN</td></tr>';
    }
    body += '</table>';
    var notes = [];
    if (sale.provisional) notes.push('Rates on this container are provisional.');
    if (c.notes) notes.push(String(c.notes));
    sale.issues.forEach(function (i) { notes.push('Check: ' + i); });
    if (notes.length) body += '<div class="notes"><b>Notes:</b> ' + notes.map(escape).join(' ') + '</div>';
    return page(b, title, 'Statement Date: ' + b.today + ' • ' + status, body);
  }

  function fileName(b, c, row) {
    core();
    var label = String(c.shortName || c.product || '').replace(/\s+/g, '_');
    return [b.name.replace(/\s+/g, '_'), '-', label, '_(' + c.id + ')', '-', C.STATUS_TEXT[row.status].toUpperCase().replace(/\s+/g, '_')].join('_').replace(/_+/g, '_');
  }

  function rangeText(nums) {
    nums = nums.filter(function (n) { return n !== null && !isNaN(n); }).sort(function (a, b) { return a - b; });
    if (!nums.length) return '';
    return nums.length === 1 ? 'Entry ' + nums[0] : 'Entries ' + nums[0] + '–' + nums[nums.length - 1];
  }

  function masterWaterfall(b, w, others, queries, containers) {
    core();
    var t = w.totals;
    var who = (b.debtorName || w.debtor).toUpperCase();
    var kinds = [['BANK', 'Bank receipts'], ['CASH', 'Cash receipts'], ['ON_BEHALF', 'Cash paid on our behalf (CHA / supplier)']];
    var body = '<h2>1. CONTROL SUMMARY (' + escape(who) + ' — ALL ' + w.receipts.length + ' RECEIPTS)</h2>' +
      '<table class="g"><tr><th>Particulars</th><th class="r">Amount (₹)</th></tr>';
    kinds.forEach(function (k) {
      var g = t.byKind[k[0]];
      if (g) body += '<tr><td>' + escape(k[1] + ' (' + rangeText(g.entries) + ')') + '</td><td class="r">' + escape(C.formatINR(g.amount, 2)) + '</td></tr>';
    });
    var cleared = w.rows.filter(function (r) { return r.status === 'CLEARED'; }).map(function (r) { return C.label(r.container); });
    var pendingNames = t.ratesPending.map(C.label);
    body += '<tr class="sub"><td>GRAND TOTAL RECEIPTS FROM ' + escape(who) + '</td><td class="r">' + escape(t.receipts === null ? 'UNKNOWN' : C.formatINR(t.receipts, 2)) + '</td></tr>' +
      '<tr><td>Less: Cleared Consignments (' + escape(cleared.join(', ') || 'none') + ')</td><td class="r">' + escape(C.formatINR(t.cleared, 2)) + '</td></tr>';
    if (t.carryForwardTo) body += '<tr class="hl"><td>Carry-Forward Credit Applied to ' + escape(C.label(t.carryForwardTo) + ' (' + t.carryForwardTo.id + ')') + '</td><td class="r">' + escape(t.carryForward === null ? 'UNKNOWN' : C.formatINR(t.carryForward, 2)) + '</td></tr>';
    if (t.unallocated) body += '<tr><td>Received but not yet allocated</td><td class="r">' + escape(C.formatINR(t.unallocated, 2)) + '</td></tr>';
    body += '<tr class="total"><td>TOTAL BALANCE PENDING FROM ' + escape(who) + (pendingNames.length ? ' (EXCL. ' + escape(pendingNames.join(', ').toUpperCase()) + ')' : '') + '</td><td class="r">' + escape(t.pending === null ? 'UNKNOWN' : C.formatINR(t.pending, 2)) + '</td></tr></table>';

    body += '<h2>2. CONTAINER-WISE WATERFALL ALLOCATION (' + escape(who) + ' ACCOUNT)</h2>' +
      '<table class="g"><tr><th>Container No.</th><th>Product / Quantity</th><th class="r">Sale (₹)</th><th class="r">Allocated (₹)</th><th class="r">Pending (₹)</th><th>Status</th></tr>';
    w.rows.forEach(function (r) {
      var cls = r.status === 'BALANCE_DUE' || (r.status === 'FULL_PENDING' && r.sale.amount) ? ' class="hl"' : '';
      var unit = (r.sale.lines[0] && r.sale.lines[0].unit) || '';
      var desc = (r.container.shortName || r.container.product || '') + (r.sale.qty !== null ? ' (' + C.formatQty(r.sale.qty) + (unit ? ' ' + unit : '') + ')' : '');
      body += '<tr' + cls + '><td>' + escape(r.container.id) + '</td><td>' + escape(desc) + '</td><td class="r">' + (r.sale.amount === null ? '' : escape(C.formatINR(r.sale.amount))) +
        '</td><td class="r">' + escape(C.formatINR(r.allocated)) + '</td><td class="r">' + (r.pending === null ? '' : escape(C.formatINR(r.pending))) +
        '</td><td class="' + statusClass(r.status) + '">' + escape(C.STATUS_TEXT[r.status]) + '</td></tr>';
    });
    body += '<tr class="total"><td colspan="2">TOTAL ' + escape(who) + ' ACCOUNT (PRICED CONTAINERS)</td><td class="r">' + escape(C.formatINR(t.pricedSales)) +
      '</td><td class="r">' + escape(t.receipts === null ? 'UNKNOWN' : C.formatINR(t.receipts - t.unallocated)) + '</td><td class="r">' + escape(t.pending === null ? 'UNKNOWN' : C.formatINR(t.pending)) +
      '</td><td>' + escape(pendingNames.length ? '+ ' + pendingNames.join(', ') : '') + '</td></tr></table>';

    var n = 3;
    if (others.length) {
      body += '<h2>' + (n++) + '. OTHER DEBTORS (SEPARATE FROM ' + escape(who) + ')</h2>' +
        '<table class="g"><tr><th>Debtor</th><th>Items Supplied</th><th class="r">Billed (₹)</th><th class="r">Received (₹)</th><th class="r">Balance (₹)</th></tr>';
      others.forEach(function (o) {
        var items = [];
        o.rows.forEach(function (r) {
          r.sale.lines.forEach(function (l) {
            items.push(C.formatQty(C.toNumber(l.qty)) + ' ' + (l.description || C.label(r.container)) + (l.rate ? ' @ ₹' + rate(l.rate) : '') + ' (₹' + lineAmount(l) + ')');
          });
        });
        body += '<tr><td>' + escape(o.debtor) + '</td><td>' + escape(items.join(' + ')) + '</td><td class="r">' + escape(C.formatINR(o.totals.pricedSales)) +
          '</td><td class="r">' + escape(o.totals.receipts === null ? 'UNKNOWN' : C.formatINR(o.totals.receipts)) + '</td><td class="r"><b>' + escape(o.totals.pending === null ? 'UNKNOWN' : C.formatINR(o.totals.pending)) + '</b></td></tr>';
      });
      body += '</table>';
    }

    body += '<h2>' + (n++) + '. COMPLETE ' + escape(who) + ' RECEIPT REGISTER (ALL ' + w.receipts.length + ' ENTRIES)</h2>' +
      '<table class="g"><tr><th>No.</th><th>Date</th><th>Mode / Reference / Payer</th><th class="r">Amount (₹)</th><th>Container Allocation</th></tr>';
    w.receipts.forEach(function (s) {
      var rec = s.receipt;
      var mode = rec.kind === 'ON_BEHALF'
        ? 'Cash from ' + w.debtor + ' → Paid to ' + (rec.paidTo || '')
        : [rec.mode, rec.payer, rec.reference].filter(function (x) { return x; }).join(' / ');
      var cls = s.parts.length > 1 ? ' class="hl"' : '';
      body += '<tr' + cls + '><td>' + escape(rec.entryNo) + '</td><td>' + escape(dateText(rec.date, b)) + '</td><td>' + escape(mode) + (rec.notes ? '<br><i>' + escape(rec.notes) + '</i>' : '') +
        '</td><td class="r">' + escape(s.amount === null ? 'UNKNOWN' : C.formatINR(s.amount)) + '</td><td>' + escape(C.allocationText(s)) + '</td></tr>';
    });
    body += '<tr class="total"><td colspan="3">GRAND TOTAL ' + escape(who) + ' RECEIPTS</td><td class="r">' + escape(t.receipts === null ? 'UNKNOWN' : C.formatINR(t.receipts)) + '</td><td>All slips &amp; cash counted</td></tr></table>';

    var notes = [];
    containers.forEach(function (c) {
      if (c.status !== 'APPROVED') return;
      if (c.ratesStatus === 'PROVISIONAL') notes.push(C.label(c) + ' (' + c.id + '): rates are provisional.');
      if (c.notes) notes.push(C.label(c) + ': ' + c.notes);
    });
    queries.forEach(function (q) { notes.push('Open query' + (q.container ? ' on ' + q.container : '') + ': ' + (q.description || q.about) + (q.amount ? ' (₹' + rate(q.amount) + ')' : '')); });
    w.problems.forEach(function (p) { notes.push('Check: ' + p); });
    if (notes.length) body += '<div class="notes"><b>Notes:</b> ' + notes.map(escape).join(' ') + '</div>';
    return page(b, who + ' — MASTER WATERFALL PAYMENT RECONCILIATION', 'Finalized: ' + b.today, body);
  }

  var CATEGORY = { CUSTOMS_DUTY: 'Customs duty', CLEARING_AGENT: 'Clearing agent (CHA)', FREIGHT: 'Freight / shipping line',
    COLD_STORAGE: 'Cold storage', TRANSPORT: 'Transport', LABOUR: 'Labour / handling', COMMISSION: 'Commission', OTHER: 'Other' };

  function expenseSheet(b, c, expenses, receipts) {
    core();
    var mine = expenses.filter(function (e) { return e.status === 'APPROVED' && e.container === c.id; });
    var pending = expenses.filter(function (e) { return e.status === 'DRAFT' && e.container === c.id; }).length;
    var byCat = {}, total = 0, debtorPaid = 0;
    var body = '<h2>1. BILLS</h2><table class="g"><tr><th>Category</th><th>Paid to</th><th>Bill No.</th><th>Date</th><th>Paid by</th><th class="r">Amount (₹)</th></tr>';
    var checks = [];
    mine.forEach(function (e) {
      var p = C.toPaise(e.amount);
      byCat[e.category] = (byCat[e.category] || 0) + p;
      total += p;
      if (e.paidBy === 'DEBTOR') {
        debtorPaid += p;
        var rec = receipts.filter(function (r) { return r.status === 'APPROVED' && String(r.entryNo) === String(e.receiptEntry); })[0];
        if (!rec) checks.push('Bill ' + (e.billNo || e.id) + ' says the debtor paid it, but receipt entry ' + e.receiptEntry + ' is not approved.');
        else if (rec.kind !== 'ON_BEHALF') checks.push('Receipt entry ' + e.receiptEntry + ' is not marked as paid on our behalf.');
      }
      body += '<tr><td>' + escape(CATEGORY[e.category] || e.category) + '</td><td>' + escape(e.paidTo) + '</td><td>' + escape(e.billNo) + '</td><td>' + escape(dateText(e.date, b)) +
        '</td><td>' + escape(e.paidBy === 'DEBTOR' ? c.debtor + ' (entry ' + e.receiptEntry + ')' : 'Fresko') + '</td><td class="r">' + escape(C.formatINR(p)) + '</td></tr>';
    });
    if (!mine.length) body += '<tr><td colspan="6">No approved bills yet. This is not the same as zero cost.</td></tr>';
    body += '</table><h2>2. TOTALS</h2><table class="g"><tr><th>Category</th><th class="r">Amount (₹)</th></tr>';
    Object.keys(CATEGORY).forEach(function (k) { if (byCat[k]) body += '<tr><td>' + escape(CATEGORY[k]) + '</td><td class="r">' + escape(C.formatINR(byCat[k])) + '</td></tr>'; });
    body += '<tr><td>Of which paid by ' + escape(c.debtor) + ' on our behalf</td><td class="r">' + escape(C.formatINR(debtorPaid)) + '</td></tr>';
    body += '<tr class="total"><td>TOTAL EXPENSES (' + escape(c.id) + ')' + (pending ? ' — ' + pending + ' bill(s) awaiting approval' : '') + '</td><td class="r">' +
      escape(pending || !mine.length ? 'UNKNOWN' : C.formatINR(total)) + '</td></tr></table>';
    if (checks.length) body += '<div class="notes"><b>Check:</b> ' + checks.map(escape).join(' ') + '</div>';
    return page(b, 'EXPENSE SHEET — ' + String(c.shortName || c.product || '').toUpperCase() + ' — ' + c.id, 'Statement Date: ' + b.today, body);
  }

  return { escape: escape, containerStatement: containerStatement, masterWaterfall: masterWaterfall, expenseSheet: expenseSheet, fileName: fileName };
})();

if (typeof module !== 'undefined') module.exports = FreskoPdfHtml;

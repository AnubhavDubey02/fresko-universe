/**
 * Fresko Books - pure rules. No Google services are used here, so the same code
 * runs in Apps Script and in the Node tests (sheets/test/core.test.cjs).
 *
 * Money is held as integer paise. A value that is not known stays null and is
 * never shown as zero. Only APPROVED rows are counted anywhere.
 */
var FreskoCore = (function () {
  'use strict';

  var KIND_LABEL = { BANK: 'Bank', CASH: 'Cash', ON_BEHALF: 'Paid on our behalf' };

  function isBlank(v) {
    return v === null || v === undefined || (typeof v === 'string' && v.trim() === '');
  }

  /** Number from a sheet cell or text like "₹4,99,999.00". Returns null when unknown, NaN when unreadable. */
  function toNumber(v) {
    if (isBlank(v)) return null;
    if (typeof v === 'number') return isFinite(v) ? v : NaN;
    var text = String(v).replace(/[₹,\s]/g, '').replace(/\/-$/, '');
    if (!/^-?\d+(\.\d+)?$/.test(text)) return NaN;
    return Number(text);
  }

  function toPaise(v) {
    var n = toNumber(v);
    if (n === null || isNaN(n)) return n;
    return Math.round(n * 100);
  }

  /** Indian digit grouping: 14606696 -> "1,46,06,696". paise -> rupees text; null -> "UNKNOWN". */
  function formatINR(paise, decimals) {
    if (paise === null || paise === undefined) return 'UNKNOWN';
    var places = decimals === undefined ? 0 : decimals;
    var negative = paise < 0;
    var abs = Math.abs(paise);
    var rupees = Math.floor(abs / 100);
    var fraction = abs % 100;
    if (places === 0 && fraction !== 0) places = 2;
    var digits = String(rupees);
    var last3 = digits.slice(-3);
    var rest = digits.slice(0, -3);
    var grouped = rest ? rest.replace(/\B(?=(\d{2})+(?!\d))/g, ',') + ',' + last3 : last3;
    var out = grouped + (places ? '.' + String(fraction).padStart(2, '0').slice(0, places) : '');
    return (negative ? '-' : '') + out;
  }

  function formatQty(n) {
    if (n === null || n === undefined) return 'UNKNOWN';
    return formatINR(Math.round(n * 100)).replace(/\.00$/, '');
  }

  function approved(rows) {
    return (rows || []).filter(function (r) { return r && r.status === 'APPROVED'; });
  }

  /**
   * Sale value of one container for one debtor, from approved sale lines.
   * Rates are known only when the container is not marked PENDING and every line
   * has a readable quantity and rate; otherwise the value is null (UNKNOWN).
   */
  function containerSale(container, lines, debtor) {
    var mine = approved(lines).filter(function (l) {
      return l.container === container.id && (l.debtor || container.debtor) === debtor;
    });
    var qty = 0, amount = 0, issues = [], unknown = container.ratesStatus === 'PENDING';
    mine.forEach(function (l) {
      var q = toNumber(l.qty), r = toNumber(l.rate), stated = toPaise(l.amount);
      if (q === null || isNaN(q) || q <= 0) { issues.push('Line ' + l.id + ': quantity missing or unreadable'); unknown = true; return; }
      qty += q;
      if (r === null) {
        // A lump-sum line (for example a net adjustment) carries its amount without a per-unit rate.
        if (stated === null || isNaN(stated) || stated <= 0) {
          if (container.ratesStatus !== 'PENDING') issues.push('Line ' + l.id + ': rate missing although rates are ' + container.ratesStatus);
          unknown = true;
          return;
        }
        amount += stated;
        return;
      }
      if (isNaN(r) || r <= 0) { issues.push('Line ' + l.id + ': rate unreadable'); unknown = true; return; }
      var value = Math.round(q * r * 100);
      if (stated !== null && !isNaN(stated) && stated !== value) {
        issues.push('Line ' + l.id + ': amount ' + formatINR(stated) + ' is not qty x rate ' + formatINR(value));
      }
      amount += value;
    });
    if (!mine.length) unknown = true;
    return {
      lines: mine,
      qty: mine.length ? qty : null,
      amount: unknown ? null : amount,
      average: unknown || !qty ? null : Math.round(amount / qty),
      provisional: container.ratesStatus === 'PROVISIONAL',
      issues: issues
    };
  }

  function byEntry(a, b) {
    return (toNumber(a.entryNo) || 0) - (toNumber(b.entryNo) || 0) || String(a.id).localeCompare(String(b.id));
  }

  function byPayOrder(a, b) {
    var pa = toNumber(a.payOrder), pb = toNumber(b.payOrder);
    pa = pa === null || isNaN(pa) ? Infinity : pa;
    pb = pb === null || isNaN(pb) ? Infinity : pb;
    if (pa !== pb) return pa - pb;
    var da = a.ratesFinalOn ? new Date(a.ratesFinalOn).getTime() : Infinity;
    var db = b.ratesFinalOn ? new Date(b.ratesFinalOn).getTime() : Infinity;
    if (da !== db) return da - db;
    return String(a.id).localeCompare(String(b.id));
  }

  /**
   * Waterfall for one debtor. Receipts are taken in entry-number order and fill
   * priced containers in pay order; a receipt larger than the remaining due is
   * split and the rest carries forward. Containers waiting for rates get nothing.
   */
  function waterfall(data, debtor) {
    var containers = approved(data.containers).filter(function (c) {
      return c.debtor === debtor || approved(data.sales).some(function (l) { return l.container === c.id && l.debtor === debtor; });
    }).slice().sort(byPayOrder);
    var rows = containers.map(function (c) {
      var sale = containerSale(c, data.sales, debtor);
      return { container: c, sale: sale, allocated: 0, allocations: [], status: null };
    });
    var queue = rows.filter(function (r) { return r.sale.amount !== null; });
    var receipts = approved(data.receipts).filter(function (r) { return r.debtor === debtor; }).slice().sort(byEntry);
    var problems = [];
    var receiptSplits = receipts.map(function (rec) {
      var amount = toPaise(rec.amount);
      var split = { receipt: rec, amount: amount, parts: [], unallocated: 0 };
      if (amount === null || isNaN(amount) || amount <= 0) {
        problems.push('Entry ' + rec.entryNo + ': amount missing or unreadable');
        split.amount = null;
        return split;
      }
      var left = amount;
      for (var i = 0; i < queue.length && left > 0; i++) {
        var row = queue[i];
        var due = row.sale.amount - row.allocated;
        if (due <= 0) continue;
        var take = Math.min(due, left);
        row.allocated += take;
        left -= take;
        var part = { container: row.container, amount: take, cleared: row.allocated === row.sale.amount };
        split.parts.push(part);
        row.allocations.push({ receipt: rec, amount: take, whole: take === amount });
      }
      split.unallocated = left;
      return split;
    });
    rows.forEach(function (r) {
      if (r.sale.amount === null) r.status = 'RATES_PENDING';
      else if (r.allocated === r.sale.amount) r.status = 'CLEARED';
      else if (r.allocated === 0) r.status = 'FULL_PENDING';
      else r.status = 'BALANCE_DUE';
      r.pending = r.sale.amount === null ? null : r.sale.amount - r.allocated;
      r.sale.issues.forEach(function (i) { problems.push(r.container.id + ': ' + i); });
    });
    var known = receiptSplits.every(function (s) { return s.amount !== null; });
    var totalReceipts = known ? receiptSplits.reduce(function (t, s) { return t + s.amount; }, 0) : null;
    var priced = queue.reduce(function (t, r) { return t + r.sale.amount; }, 0);
    var cleared = rows.filter(function (r) { return r.status === 'CLEARED'; });
    var clearedTotal = cleared.reduce(function (t, r) { return t + r.sale.amount; }, 0);
    var partial = rows.filter(function (r) { return r.status === 'BALANCE_DUE'; })[0] || null;
    var unallocated = receiptSplits.reduce(function (t, s) { return t + s.unallocated; }, 0);
    return {
      debtor: debtor,
      rows: rows,
      receipts: receiptSplits,
      totals: {
        receipts: totalReceipts,
        pricedSales: priced,
        cleared: clearedTotal,
        carryForward: totalReceipts === null ? null : totalReceipts - clearedTotal - unallocated,
        carryForwardTo: partial ? partial.container : null,
        unallocated: unallocated,
        pending: totalReceipts === null ? null : priced - (totalReceipts - unallocated),
        ratesPending: rows.filter(function (r) { return r.status === 'RATES_PENDING'; }).map(function (r) { return r.container; }),
        byKind: sumByKind(receiptSplits)
      },
      problems: problems
    };
  }

  function sumByKind(splits) {
    var out = {};
    splits.forEach(function (s) {
      var kind = s.receipt.kind || 'BANK';
      out[kind] = out[kind] || { amount: 0, count: 0, entries: [] };
      if (s.amount !== null) out[kind].amount += s.amount;
      out[kind].count += 1;
      out[kind].entries.push(toNumber(s.receipt.entryNo));
    });
    return out;
  }

  function label(container) {
    return container.shortName || container.id;
  }

  /** "₹66,296 2nd Apple (CLEARED) / ₹3,33,704 Crimson", or just "3rd Apple" for a whole receipt. */
  function allocationText(split) {
    if (split.amount === null) return 'UNKNOWN';
    if (!split.parts.length) return 'Not allocated yet';
    var text;
    if (split.parts.length === 1 && !split.unallocated) {
      text = label(split.parts[0].container);
    } else {
      text = split.parts.map(function (p) {
        return '₹' + formatINR(p.amount) + ' ' + label(p.container) + (p.cleared ? ' (CLEARED)' : '');
      }).join(' / ');
    }
    if (split.unallocated) text += ' / ₹' + formatINR(split.unallocated) + ' unallocated';
    return text;
  }

  function range(nums) {
    return nums.length === 1 ? 'Entry ' + nums[0] : 'Entries ' + nums[0] + '–' + nums[nums.length - 1];
  }

  /**
   * "Residual from Entry 37 (₹94,678) + Entries 38–40 (₹12,19,000) + Entries 41–43 Cash (₹8,00,000)".
   * Whole receipts in a row are grouped; on-behalf cash is its own group.
   */
  function allocationSummary(row) {
    var parts = [], group = null;
    function flush() {
      if (group) parts.push(range(group.entries) + (group.kind === 'ON_BEHALF' ? ' Cash' : '') + ' (₹' + formatINR(group.amount) + ')');
      group = null;
    }
    row.allocations.forEach(function (a, index) {
      var entry = toNumber(a.receipt.entryNo);
      var kind = a.receipt.kind === 'ON_BEHALF' ? 'ON_BEHALF' : 'DIRECT';
      if (!a.whole) {
        flush();
        parts.push((index === 0 ? 'Residual from Entry ' : 'Part of Entry ') + entry + ' (₹' + formatINR(a.amount) + ')');
        return;
      }
      var last = group && group.entries[group.entries.length - 1];
      if (group && group.kind === kind && entry === last + 1) {
        group.entries.push(entry);
        group.amount += a.amount;
      } else {
        flush();
        group = { kind: kind, entries: [entry], amount: a.amount };
      }
    });
    flush();
    return parts.join(' + ');
  }

  var STATUS_TEXT = { CLEARED: 'CLEARED', BALANCE_DUE: 'Balance Due', FULL_PENDING: 'Full Pending', RATES_PENDING: 'Rates Pending' };

  /** Checks a row before approval. Returns a list of plain-language problems (empty = ok). */
  function validate(tab, row) {
    var p = [];
    function need(field, name) { if (isBlank(row[field])) p.push(name + ' is missing'); }
    function money(field, name, required) {
      var n = toNumber(row[field]);
      if (n === null) { if (required) p.push(name + ' is missing'); }
      else if (isNaN(n) || n <= 0) p.push(name + ' must be a positive number');
    }
    if (tab === 'Containers') {
      need('id', 'Container no.'); need('debtor', 'Debtor');
      if (['FINAL', 'PROVISIONAL', 'PENDING'].indexOf(row.ratesStatus) < 0) p.push('Rates status must be FINAL, PROVISIONAL or PENDING');
    } else if (tab === 'Sales') {
      need('container', 'Container'); money('qty', 'Quantity', true); money('rate', 'Rate', false);
    } else if (tab === 'Receipts') {
      need('debtor', 'Debtor'); need('date', 'Date'); money('amount', 'Amount', true);
      if (['BANK', 'CASH', 'ON_BEHALF'].indexOf(row.kind) < 0) p.push('Kind must be BANK, CASH or ON_BEHALF');
      if (row.kind === 'ON_BEHALF' && isBlank(row.paidTo)) p.push('Paid to is missing for cash paid on our behalf');
    } else if (tab === 'Expenses') {
      need('container', 'Container'); need('category', 'Category'); need('paidTo', 'Paid to'); money('amount', 'Amount', true);
      if (['FRESKO', 'DEBTOR'].indexOf(row.paidBy) < 0) p.push('Paid by must be FRESKO or DEBTOR');
      if (row.paidBy === 'DEBTOR' && isBlank(row.receiptEntry)) p.push('Link the receipt entry for a bill the debtor paid');
    }
    return p;
  }

  /** Same receipt reference approved twice is almost always a duplicate slip. */
  function duplicateReceipts(receipts) {
    var seen = {}, dups = [];
    approved(receipts).forEach(function (r) {
      var ref = String(r.reference || '').trim().toUpperCase();
      if (!ref) return;
      if (seen[ref]) dups.push('Entries ' + seen[ref] + ' and ' + r.entryNo + ' have the same reference ' + r.reference);
      else seen[ref] = r.entryNo;
    });
    return dups;
  }

  return {
    toNumber: toNumber, toPaise: toPaise, formatINR: formatINR, formatQty: formatQty,
    containerSale: containerSale, waterfall: waterfall, allocationText: allocationText,
    allocationSummary: allocationSummary, validate: validate, duplicateReceipts: duplicateReceipts,
    label: label, STATUS_TEXT: STATUS_TEXT, KIND_LABEL: KIND_LABEL
  };
})();

if (typeof module !== 'undefined') module.exports = FreskoCore;

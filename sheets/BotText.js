/**
 * Fresko Books - Telegram message text. Pure functions (tested in Node).
 * Messages are plain text (no Markdown), so names and references need no escaping.
 */
var FreskoBotText = (function () {
  'use strict';
  var C = null;
  function core() { return C || (C = typeof FreskoCore !== 'undefined' ? FreskoCore : require('./Core.js')); }

  var TAB_CODE = { Containers: 'C', Sales: 'S', Receipts: 'R', Expenses: 'E', Queries: 'Q' };
  var CODE_TAB = { C: 'Containers', S: 'Sales', R: 'Receipts', E: 'Expenses', Q: 'Queries' };

  function money(v) {
    var p = core().toPaise(v);
    return p === null ? 'UNKNOWN' : isNaN(p) ? String(v) + ' (unreadable)' : '₹' + C.formatINR(p);
  }
  function day(v) {
    if (!v) return '';
    if (Object.prototype.toString.call(v) === '[object Date]') {
      return [String(v.getDate()).padStart(2, '0'), String(v.getMonth() + 1).padStart(2, '0'), v.getFullYear()].join('-');
    }
    return String(v);
  }
  function join(parts) { return parts.filter(function (p) { return p !== '' && p !== null && p !== undefined; }).join(' • '); }

  /** One draft row as a short message, with any problems the checks would raise. */
  function describe(tab, r) {
    core();
    var lines;
    if (tab === 'Receipts') {
      lines = ['Receipt' + (r.entryNo ? ' — entry ' + r.entryNo : ' — new entry'),
        join([r.debtor, C.KIND_LABEL[r.kind] || r.kind, day(r.date)]),
        money(r.amount) + (r.kind === 'ON_BEHALF' ? ' paid to ' + (r.paidTo || '?') : ''),
        join([r.mode, r.payer, r.reference])];
    } else if (tab === 'Sales') {
      var q = C.toNumber(r.qty), rate = C.toNumber(r.rate);
      var priced = rate !== null && !isNaN(rate) && q !== null && !isNaN(q);
      var total = priced ? '₹' + C.formatINR(Math.round(q * rate * 100)) : r.amount ? money(r.amount) : '';
      var how = rate === null ? (r.amount ? ' (lump sum)' : ' — no rate yet') : ' @ ' + money(r.rate);
      lines = ['Sale line — ' + (r.container || '?'),
        join([r.lotNo ? 'Lot ' + r.lotNo : '', r.description]),
        (q === null ? '?' : r.qty) + (r.unit ? ' ' + r.unit : '') + how + (total ? ' = ' + total : '')];
    } else if (tab === 'Containers') {
      lines = ['Container — ' + (r.id || '?'), join([r.shortName, r.product, r.brand]),
        join(['Debtor ' + (r.debtor || '?'), 'Rates ' + (r.ratesStatus || '?'), r.payOrder ? 'Pay order ' + r.payOrder : ''])];
    } else if (tab === 'Expenses') {
      lines = ['Expense — ' + (r.container || '?'), join([r.category, r.paidTo, r.billNo ? 'Bill ' + r.billNo : '', day(r.date)]),
        money(r.amount) + (r.paidBy === 'DEBTOR' ? ' paid by debtor (entry ' + (r.receiptEntry || '?') + ')' : r.paidBy ? ' paid by Fresko' : '')];
    } else {
      lines = ['Query' + (r.id ? ' ' + r.id : ''), join([r.debtor, r.container, r.about, r.amount ? money(r.amount) : '']), String(r.description || '')];
    }
    if (r.replaces) lines.push('Replaces: ' + r.replaces);
    if (r.notes) lines.push('Note: ' + r.notes);
    var problems = C.validate(tab, r);
    if (problems.length) lines.push('\nCheck before approving: ' + problems.join('; '));
    return lines.filter(function (l) { return l; }).join('\n');
  }

  /** Callback data must stay under 64 bytes: action|tab|row|fingerprint. */
  function encode(action, tab, row, fp) { return [action, TAB_CODE[tab], row, fp].join('|'); }
  function decode(data) {
    var p = String(data || '').split('|');
    if (p.length !== 4 || ['a', 'r'].indexOf(p[0]) < 0 || !CODE_TAB[p[1]] || !/^\d+$/.test(p[2]) || !/^[0-9a-f]{8}$/.test(p[3])) return null;
    return { action: p[0], tab: CODE_TAB[p[1]], row: Number(p[2]), fp: p[3] };
  }

  /** The values a fingerprint is taken over: every data column plus status, in a fixed order. */
  function fingerprintSource(columns, r) {
    return JSON.stringify(columns.map(function (k) {
      var v = r[k];
      return Object.prototype.toString.call(v) === '[object Date]' ? v.getTime() : v === undefined ? '' : v;
    }));
  }

  /** Short account summary for /status. */
  function status(w, fullName) {
    core();
    var t = w.totals;
    var out = [(fullName || w.debtor) + ' — balance pending: ' + (t.pending === null ? 'UNKNOWN' : '₹' + C.formatINR(t.pending)),
      'Received: ' + (t.receipts === null ? 'UNKNOWN' : '₹' + C.formatINR(t.receipts)) + ' • Priced sales: ₹' + C.formatINR(t.pricedSales)];
    if (t.unallocated) out.push('Received but not allocated: ₹' + C.formatINR(t.unallocated));
    var open = w.rows.filter(function (r) { return r.status !== 'CLEARED'; });
    if (open.length) {
      out.push('');
      open.forEach(function (r) {
        out.push(C.label(r.container) + ' (' + r.container.id + '): ' + C.STATUS_TEXT[r.status] + (r.pending ? ' ₹' + C.formatINR(r.pending) : ''));
      });
    }
    var cleared = w.rows.length - open.length;
    if (cleared) out.push('', cleared + ' container(s) cleared.');
    if (w.problems.length) out.push('', 'Needs attention: ' + w.problems.join('; '));
    return out.join('\n');
  }

  var HELP = [
    'Fresko Books bot. Use the buttons below, or:',
    '• send a container number or short name (e.g. ARKU-5034679 or 4th apple) for its PDFs',
    '• /pending — drafts waiting for approval',
    '• /status — balance pending and open containers',
    '• /master — master waterfall PDF',
    '• /stop — pause the bot (/resume to start again)',
    'New drafts arrive here with Approve / Reject buttons.'
  ].join('\n');

  /** Buttons that stay under the message box. Their text is read back by command(). */
  var KEYBOARD = { keyboard: [[{ text: 'Pending' }, { text: 'Status' }], [{ text: 'Container PDF' }, { text: 'Master PDF' }]],
    resize_keyboard: true, is_persistent: true };

  /** What a message asks for: { cmd, arg }. Keyboard words and "/pdf@BotName x" both work. */
  function command(text) {
    var t = String(text || '').trim();
    var words = { 'pending': '/pending', 'status': '/status', 'container pdf': '/pdf', 'master pdf': '/master', 'help': '/help' };
    if (words[t.toLowerCase()]) return { cmd: words[t.toLowerCase()], arg: '' };
    if (t.charAt(0) !== '/') return { cmd: '', arg: t };
    var first = t.split(/\s+/)[0];
    return { cmd: first.toLowerCase().replace(/@.*/, ''), arg: t.slice(first.length).trim() };
  }

  /** PDF buttons: one row per container, newest pay order first. Callback "d|ID" (statement) or "x|ID" (expenses). */
  function containerButtons(containers, limit) {
    var list = containers.filter(function (c) { return c.status === 'APPROVED' && /^[A-Za-z0-9 ._-]{1,40}$/.test(String(c.id)); });
    list.sort(function (a, b) { return (core().toNumber(b.payOrder) || 0) - (C.toNumber(a.payOrder) || 0); });
    return list.slice(0, limit || 20).map(function (c) {
      return [{ text: (c.shortName ? c.shortName + ' — ' : '') + c.id, callback_data: 'd|' + c.id },
        { text: 'Expenses', callback_data: 'x|' + c.id }];
    });
  }

  function decodePdf(data) {
    var m = /^([dx])\|([A-Za-z0-9 ._-]{1,40})$/.exec(String(data || ''));
    return m ? { expenses: m[1] === 'x', id: m[2] } : null;
  }

  /** "/pdf arku5034679" or "/pdf 4th apple" -> the approved container, ignoring case, spaces and dashes. */
  function matchContainer(containers, text) {
    var want = String(text || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    if (!want) return null;
    var approved = containers.filter(function (c) { return c.status === 'APPROVED'; });
    function norm(v) { return String(v || '').toUpperCase().replace(/[^A-Z0-9]/g, ''); }
    return approved.filter(function (c) { return norm(c.id) === want; })[0] ||
      approved.filter(function (c) { return norm(c.shortName) === want; })[0] || null;
  }

  return { describe: describe, encode: encode, decode: decode, fingerprintSource: fingerprintSource, status: status,
    matchContainer: matchContainer, command: command, containerButtons: containerButtons, decodePdf: decodePdf,
    HELP: HELP, KEYBOARD: KEYBOARD, CODE_TAB: CODE_TAB };
})();

if (typeof module !== 'undefined') module.exports = FreskoBotText;

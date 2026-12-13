/**
 * Fresko Books - Google Sheet side: tabs, tick-to-approve, locking, corrections,
 * change log and recalculation. All money rules live in Core.js.
 *
 * Workflow on every data tab:
 *   new row = DRAFT -> tick "Approve" -> checked by Core.validate -> APPROVED (counted)
 *   tick "Reject" + Reason -> REJECTED (kept, never counted)
 *   to correct an APPROVED row, add a new row with "Replaces" = the old row's key;
 *   approving it marks the old row REPLACED. Rows are never deleted or overwritten.
 */

var WORKFLOW = [
  ['status', 'Status'], ['approve', 'Approve'], ['reject', 'Reject'], ['reason', 'Reason'],
  ['replaces', 'Replaces'], ['approvedBy', 'Approved by'], ['approvedAt', 'Approved at']
];

var TABS = {
  Containers: { key: 'id', prefix: null, columns: [
    ['id', 'Container No.'], ['shortName', 'Short name'], ['product', 'Product'], ['brand', 'Brand / Pack'],
    ['debtor', 'Debtor'], ['receiptNo', 'Receipt No.'], ['saleDate', 'Sale / Receipt date'],
    ['ratesStatus', 'Rates status'], ['ratesFinalOn', 'Rates final on'], ['payOrder', 'Pay order'],
    ['stockStatus', 'Stock status'], ['notes', 'Notes'], ['makePdf', 'Make PDF'], ['pdf', 'PDF']
  ] },
  Sales: { key: 'id', prefix: 'S-', columns: [
    ['id', 'Line ID'], ['container', 'Container No.'], ['debtor', 'Debtor (if not container debtor)'], ['lotNo', 'Lot No.'],
    ['description', 'Count / Description'], ['qty', 'Qty'], ['unit', 'Unit'], ['rate', 'Rate (₹/unit)'],
    ['amount', 'Amount (₹)'], ['notes', 'Notes']
  ] },
  Receipts: { key: 'entryNo', prefix: null, columns: [
    ['entryNo', 'Entry No.'], ['date', 'Date'], ['debtor', 'Debtor'], ['kind', 'Kind'], ['mode', 'Mode / Bank'],
    ['reference', 'Reference / UTR'], ['payer', 'Payer'], ['paidTo', 'Paid to (on our behalf)'], ['amount', 'Amount (₹)'],
    ['notes', 'Notes'], ['allocation', 'Allocation (auto)']
  ] },
  Expenses: { key: 'id', prefix: 'E-', columns: [
    ['id', 'Expense ID'], ['container', 'Container No.'], ['category', 'Category'], ['paidTo', 'Paid to'],
    ['billNo', 'Bill No.'], ['date', 'Bill date'], ['amount', 'Amount (₹)'], ['paidBy', 'Paid by'],
    ['receiptEntry', 'Receipt entry (if debtor paid)'], ['notes', 'Notes']
  ] },
  Queries: { key: 'id', prefix: 'Q-', columns: [
    ['id', 'Query ID'], ['date', 'Date'], ['debtor', 'Debtor'], ['container', 'Container No.'], ['about', 'About'],
    ['amount', 'Amount in question (₹)'], ['description', 'What they said'], ['resolution', 'How it was fixed']
  ] }
};

var CHOICES = {
  ratesStatus: ['FINAL', 'PROVISIONAL', 'PENDING'],
  kind: ['BANK', 'CASH', 'ON_BEHALF'],
  category: ['CUSTOMS_DUTY', 'CLEARING_AGENT', 'FREIGHT', 'COLD_STORAGE', 'TRANSPORT', 'LABOUR', 'COMMISSION', 'OTHER'],
  paidBy: ['FRESKO', 'DEBTOR'],
  about: ['QUANTITY', 'RATE', 'PAYMENT', 'EXPENSE', 'OTHER']
};

var SETTINGS = [
  ['Company name', 'Fresko Universal'],
  ['Tagline', 'BEYOND BOUNDARIES • SINCE 2012'],
  ['Address line 1', 'A-06 to A-10, Cabin No.-22, Ground Floor, Iris Tech Park'],
  ['Address line 2', 'Sector-48, Sohna Road, Gurugram, Haryana - 122018'],
  ['Main debtor', 'SNS'],
  ['Main debtor full name', 'SNS ENTERPRISES'],
  ['Logo Drive file ID (optional)', ''],
  ['PDF folder name', 'Fresko PDFs'],
  ['AI model', 'gpt-4.1-mini'],
  ['AI daily limit', 100],
  ['Make master PDF', false]
];

// ---------- Menu and setup ----------

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Fresko')
    .addItem('Recalculate', 'recalculate')
    .addSeparator()
    .addItem('PDF: container statement (selected row)', 'menuContainerPdf')
    .addItem('PDF: master waterfall', 'menuMasterPdf')
    .addItem('PDF: expense sheet (selected container)', 'menuExpensePdf')
    .addSeparator()
    .addItem('Connect Telegram', 'connectTelegram')
    .addItem('Link a Telegram phone', 'linkTelegramPhone')
    .addItem('Pause Telegram bot', 'menuPauseBot')
    .addItem('Resume Telegram bot', 'menuResumeBot')
    .addItem('Disconnect Telegram', 'disconnectTelegram')
    .addSeparator()
    .addItem('Connect AI', 'connectAi')
    .addItem('Test AI', 'testAi')
    .addItem('Read Inbox now', 'menuProcessInbox')
    .addItem('Disconnect AI', 'disconnectAi')
    .addSeparator()
    .addItem('Connect WhatsApp reader', 'connectWhatsAppReader')
    .addSeparator()
    .addItem('First-time setup', 'setup')
    .addToUi();
}

/** Creates the tabs, tick boxes, dropdowns and the edit trigger. Safe to run again. */
function setup() {
  var ss = SpreadsheetApp.getActive();
  Object.keys(TABS).forEach(function (name) {
    var sheet = ss.getSheetByName(name) || ss.insertSheet(name);
    var headers = columnsOf(name).map(function (c) { return c[1]; });
    var current = sheet.getLastColumn() ? sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0] : [];
    headers.forEach(function (h) {
      if (current.indexOf(h) < 0) { current.push(h); sheet.getRange(1, current.length).setValue(h); }
    });
    sheet.setFrozenRows(1);
    sheet.getRange(1, 1, 1, current.length).setFontWeight('bold').setBackground('#14532d').setFontColor('#ffffff').setWrap(true);
    applyRules(sheet, name);
  });
  var settings = ss.getSheetByName('Settings') || ss.insertSheet('Settings');
  if (settings.getLastRow() === 0) {
    settings.getRange(1, 1, 1, 2).setValues([['Setting', 'Value']]).setFontWeight('bold');
    settings.getRange(2, 1, SETTINGS.length, 2).setValues(SETTINGS);
    settings.getRange(1 + SETTINGS.length, 2).insertCheckboxes();
  } else {
    // Settings added in later versions are appended; existing values are never changed.
    var have = settings.getRange(1, 1, settings.getLastRow(), 1).getValues().map(function (r) { return String(r[0]); });
    SETTINGS.forEach(function (s) { if (have.indexOf(s[0]) < 0) settings.appendRow(s); });
  }
  inboxSheet();
  var log = ss.getSheetByName('Log') || ss.insertSheet('Log');
  if (log.getLastRow() === 0) {
    log.appendRow(['When', 'Who', 'Tab', 'Key', 'Action', 'Detail']);
    log.getRange(1, 1, 1, 6).setFontWeight('bold');
  }
  log.protect().setDescription('Change log: written by the Fresko script only').setWarningOnly(true);
  ensureStatementTab();
  var exists = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'onFreskoEdit'; });
  if (!exists) ScriptApp.newTrigger('onFreskoEdit').forSpreadsheet(ss).onEdit().create();
  SpreadsheetApp.getActive().toast('Fresko Books is ready.', 'Fresko', 5);
}

function columnsOf(name) {
  return TABS[name].columns.concat(WORKFLOW);
}

function applyRules(sheet, name) {
  var map = headerMap(sheet);
  var rows = Math.max(sheet.getMaxRows() - 1, 1);
  ['approve', 'reject', 'makePdf'].forEach(function (k) {
    if (map[k]) sheet.getRange(2, map[k], rows, 1).insertCheckboxes();
  });
  Object.keys(CHOICES).forEach(function (k) {
    if (!map[k]) return;
    var rule = SpreadsheetApp.newDataValidation().requireValueInList(CHOICES[k], true).setAllowInvalid(false).build();
    sheet.getRange(2, map[k], rows, 1).setDataValidation(rule);
  });
}

// ---------- Reading rows ----------

function headerMap(sheet) {
  var labels = sheet.getRange(1, 1, 1, Math.max(sheet.getLastColumn(), 1)).getValues()[0];
  var byLabel = {};
  labels.forEach(function (l, i) { byLabel[String(l).trim()] = i + 1; });
  var map = {};
  Object.keys(TABS).forEach(function (n) {
    if (n !== sheet.getName()) return;
    columnsOf(n).forEach(function (c) { if (byLabel[c[1]]) map[c[0]] = byLabel[c[1]]; });
  });
  return map;
}

function readTab(name) {
  var sheet = SpreadsheetApp.getActive().getSheetByName(name);
  if (!sheet || sheet.getLastRow() < 2) return [];
  var map = headerMap(sheet);
  var values = sheet.getRange(2, 1, sheet.getLastRow() - 1, sheet.getLastColumn()).getValues();
  return values.map(function (v, i) {
    var row = { _row: i + 2 };
    Object.keys(map).forEach(function (k) { row[k] = v[map[k] - 1]; });
    if (row.status === '' || row.status === null) row.status = 'DRAFT';
    return row;
  }).filter(function (r) {
    return TABS[name].columns.some(function (c) { return c[0] !== 'allocation' && c[0] !== 'pdf' && c[0] !== 'makePdf' && r[c[0]] !== '' && r[c[0]] !== null; });
  });
}

function readBooks() {
  var containers = readTab('Containers');
  var debtorOf = {};
  containers.forEach(function (c) { debtorOf[c.id] = c.debtor; });
  var sales = readTab('Sales').map(function (s) { s.debtor = s.debtor || debtorOf[s.container]; return s; });
  return { containers: containers, sales: sales, receipts: readTab('Receipts'), expenses: readTab('Expenses'), queries: readTab('Queries') };
}

function settings() {
  var sheet = SpreadsheetApp.getActive().getSheetByName('Settings');
  var out = {};
  if (!sheet || sheet.getLastRow() < 2) return out;
  sheet.getRange(2, 1, sheet.getLastRow() - 1, 2).getValues().forEach(function (r) { out[r[0]] = r[1]; });
  return out;
}

// ---------- Edits: approve, reject, lock, PDF ticks ----------

/** Installable edit trigger (runs as the sheet owner, so it can write locked rows). */
function onFreskoEdit(e) {
  if (!e || !e.range) return;
  var sheet = e.range.getSheet();
  var name = sheet.getName();
  var row = e.range.getRow();
  if (row < 2 || e.range.getNumRows() !== 1 || e.range.getNumColumns() !== 1) {
    if (TABS[name] && row >= 2) warnBulkEdit(sheet, e.range);
    return;
  }
  if (name === 'Settings') { if (String(e.value) === 'TRUE' && sheet.getRange(row, 1).getValue() === 'Make master PDF') tickedMasterPdf(sheet, row); return; }
  if (!TABS[name]) return;
  var map = headerMap(sheet);
  var col = e.range.getColumn();
  var key = Object.keys(map).filter(function (k) { return map[k] === col; })[0];
  var ticked = String(e.value).toUpperCase() === 'TRUE';
  if (key === 'approve' && ticked) return approveRow(sheet, name, row, map);
  if (key === 'reject' && ticked) return rejectRow(sheet, name, row, map);
  if (key === 'makePdf' && ticked && name === 'Containers') return tickedContainerPdf(sheet, row, map);
  if (key === 'status' || key === 'approvedBy' || key === 'approvedAt') {
    // Only the Approve / Reject ticks may set these; typing "APPROVED" would skip the checks.
    e.range.setValue(e.oldValue === undefined ? '' : e.oldValue);
    logChange(name, rowKey(sheet, name, row, map), 'BLOCKED_EDIT', 'Tried to type into ' + key + '; restored');
    return toast('Use the Approve or Reject tick instead of typing here.');
  }
  var status = sheet.getRange(row, map.status).getValue();
  var dataColumn = TABS[name].columns.some(function (c) { return c[0] === key && c[0] !== 'allocation' && c[0] !== 'pdf' && c[0] !== 'makePdf'; });
  if ((status === 'APPROVED' || status === 'REPLACED' || status === 'REJECTED') && (dataColumn || key === 'status' || key === 'replaces')) {
    e.range.setValue(e.oldValue === undefined ? '' : e.oldValue);
    logChange(name, rowKey(sheet, name, row, map), 'BLOCKED_EDIT', 'Tried to change ' + key + ' on a ' + status + ' row; restored');
    toast('Approved rows can\'t be changed. Add a new row with "Replaces" = ' + rowKey(sheet, name, row, map) + '.');
  }
}

function warnBulkEdit(sheet, range) {
  logChange(sheet.getName(), 'rows ' + range.getRow() + '-' + range.getLastRow(), 'BULK_EDIT', 'Multi-cell edit; approved rows must be corrected with a replacing row');
}

/** The row exactly as typed (blank status reads as DRAFT). */
function rawRow(sheet, row, map) {
  var values = sheet.getRange(row, 1, 1, sheet.getLastColumn()).getValues()[0];
  var out = { _row: row };
  Object.keys(map).forEach(function (k) { out[k] = values[map[k] - 1]; });
  if (out.status === '' || out.status === null || out.status === undefined) out.status = 'DRAFT';
  return out;
}

/** The row as the checks see it: a sale line without its own debtor belongs to the container's debtor. */
function rowValues(sheet, name, row, map) {
  var out = rawRow(sheet, row, map);
  if (name === 'Sales' && !out.debtor) {
    var c = readTab('Containers').filter(function (x) { return x.id === out.container; })[0];
    out.debtor = c ? c.debtor : '';
  }
  return out;
}

function rowKey(sheet, name, row, map) {
  return String(sheet.getRange(row, map[TABS[name].key]).getValue() || ('row ' + row));
}

/**
 * Approves one DRAFT row after the checks. Used by the Approve tick and by the
 * Telegram bot. Returns a plain-language result; also shown as a toast.
 */
function approveRow(sheet, name, row, map) {
  var lock = LockService.getDocumentLock();
  lock.waitLock(20000);
  try {
    var r = rowValues(sheet, name, row, map);
    sheet.getRange(row, map.approve).setValue(false);
    if (r.status === 'APPROVED') return toast('Already approved.');
    if (r.status === 'REJECTED' || r.status === 'REPLACED') return toast('This row is ' + r.status + '. Add a new row instead.');
    var problems = FreskoCore.validate(name, r);
    if (name === 'Sales' || name === 'Expenses') {
      var container = readTab('Containers').filter(function (c) { return c.id === r.container && c.status === 'APPROVED'; })[0];
      if (!container) problems.push('Container ' + r.container + ' is not an approved container yet');
      else if (name === 'Sales' && container.ratesStatus !== 'PENDING' && FreskoCore.toNumber(r.rate) === null && FreskoCore.toNumber(r.amount) === null) {
        problems.push('Rate (or a lump-sum Amount) is missing, and container ' + r.container + ' rates are ' + container.ratesStatus);
      }
    }
    var all = readTab(name);
    if (r.replaces) {
      // A key can appear on several rows (older REPLACED ones); the one being replaced is the APPROVED one.
      var old = all.filter(function (x) { return String(x[TABS[name].key]) === String(r.replaces) && x.status === 'APPROVED'; })[0];
      if (!old) problems.push('"Replaces" must name an APPROVED row (' + r.replaces + ' is not)');
    }
    if (!r[TABS[name].key] && TABS[name].prefix) {
      r[TABS[name].key] = nextId(all, TABS[name].key, TABS[name].prefix);
      sheet.getRange(row, map[TABS[name].key]).setValue(r[TABS[name].key]);
    } else if (!r.entryNo && name === 'Receipts') {
      // Entry order decides the waterfall, so a missing entry no. becomes the next number, never 0.
      r.entryNo = all.reduce(function (m, x) { var n = FreskoCore.toNumber(x.entryNo); return n > m ? n : m; }, 0) + 1;
      sheet.getRange(row, map.entryNo).setValue(r.entryNo);
    }
    var duplicate = all.some(function (x) {
      return x._row !== row && String(x[TABS[name].key]) === String(r[TABS[name].key]) && x.status === 'APPROVED' && String(r.replaces) !== String(x[TABS[name].key]);
    });
    if (duplicate) problems.push(TABS[name].key + ' ' + r[TABS[name].key] + ' is already used by an approved row');
    if (name === 'Receipts' && r.reference) {
      var ref = String(r.reference).trim().toUpperCase();
      all.forEach(function (x) {
        if (x._row !== row && x.status === 'APPROVED' && String(x.reference).trim().toUpperCase() === ref && String(r.replaces) !== String(x.entryNo)) {
          problems.push('Reference ' + r.reference + ' is already approved as entry ' + x.entryNo);
        }
      });
    }
    if (problems.length) {
      setReason(sheet, row, map, 'Not approved: ' + problems.join('; '));
      return toast('Not approved: ' + problems.join('; '));
    }
    var who = actor();
    sheet.getRange(row, map.status).setValue('APPROVED');
    sheet.getRange(row, map.approvedBy).setValue(who);
    sheet.getRange(row, map.approvedAt).setValue(new Date());
    if (map.reason) sheet.getRange(row, map.reason).setValue('');
    if (r.replaces) {
      var target = all.filter(function (x) { return String(x[TABS[name].key]) === String(r.replaces) && x.status === 'APPROVED'; })[0];
      sheet.getRange(target._row, map.status).setValue('REPLACED');
      logChange(name, String(r.replaces), 'REPLACED', 'Replaced by row ' + row);
    }
    lockRow(sheet, row);
    logChange(name, String(r[TABS[name].key]), 'APPROVED', JSON.stringify(r));
    recalculate();
    return toast('Approved: ' + name + ' ' + r[TABS[name].key] + '.');
  } finally {
    lock.releaseLock();
  }
}

/** Rejects one DRAFT row. A reason is required (typed in the Reason column, or passed by the bot). */
function rejectRow(sheet, name, row, map, reason) {
  var r = rowValues(sheet, name, row, map);
  sheet.getRange(row, map.reject).setValue(false);
  if (r.status !== 'DRAFT') return toast('Only a DRAFT row can be rejected. Correct an approved row with a replacing row.');
  if (reason) { r.reason = reason; setReason(sheet, row, map, reason); }
  if (!String(r.reason || '').trim()) return toast('Type a reason in the "Reason" column first, then tick Reject.');
  sheet.getRange(row, map.status).setValue('REJECTED');
  lockRow(sheet, row);
  logChange(name, rowKey(sheet, name, row, map), 'REJECTED', String(r.reason));
  return toast('Rejected and kept for the record.');
}

function setReason(sheet, row, map, text) {
  if (map.reason) sheet.getRange(row, map.reason).setValue(text.slice(0, 500));
}

function nextId(rows, key, prefix) {
  var max = 0;
  rows.forEach(function (r) {
    var m = String(r[key] || '').match(/(\d+)$/);
    if (m) max = Math.max(max, Number(m[1]));
  });
  return prefix + String(max + 1).padStart(4, '0');
}

/** Warning-only protection: anyone editing an approved row is warned, and the edit trigger restores it. */
function lockRow(sheet, row) {
  sheet.getRange(row, 1, 1, sheet.getLastColumn()).protect()
    .setDescription('Fresko: approved row ' + row + ' - correct it with a replacing row').setWarningOnly(true);
}

function logChange(tab, key, action, detail) {
  var log = SpreadsheetApp.getActive().getSheetByName('Log');
  if (!log) return;
  log.appendRow([new Date(), actor(), tab, key, action, String(detail).slice(0, 2000)]);
}

/** Set by the Telegram bot for the current run, so "Approved by" names the real person. */
var FRESKO_ACTOR = null;

function actor() {
  return FRESKO_ACTOR || Session.getActiveUser().getEmail() || Session.getEffectiveUser().getEmail();
}

/** Shows a toast when someone has the Sheet open (nothing to show in a timed run) and returns the text. */
function toast(text) {
  try { SpreadsheetApp.getActive().toast(text, 'Fresko', 8); } catch (err) { /* no open Sheet */ }
  return text;
}

// ---------- Recalculation ----------

function ensureStatementTab() {
  var ss = SpreadsheetApp.getActive();
  var sheet = ss.getSheetByName('Statement') || ss.insertSheet('Statement');
  sheet.protect().setDescription('Statement: written by the Fresko script only').setWarningOnly(true);
  return sheet;
}

/** Rebuilds the Statement tab and the receipts' "Allocation (auto)" column from approved rows. */
function recalculate() {
  var books = readBooks();
  var debtors = {};
  books.containers.forEach(function (c) { if (c.status === 'APPROVED' && c.debtor) debtors[c.debtor] = true; });
  books.receipts.forEach(function (r) { if (r.status === 'APPROVED' && r.debtor) debtors[r.debtor] = true; });
  var out = [['Debtor', 'Pay order', 'Container No.', 'Short name', 'Qty', 'Sale (₹)', 'Allocated (₹)', 'Pending (₹)', 'Status']];
  var allocation = {};
  var problems = FreskoCore.duplicateReceipts(books.receipts).concat(unloggedApprovals(books));
  Object.keys(debtors).sort().forEach(function (d) {
    var w = FreskoCore.waterfall(books, d);
    w.rows.forEach(function (r) {
      out.push([d, r.container.payOrder, r.container.id, r.container.shortName || '', r.sale.qty === null ? 'UNKNOWN' : r.sale.qty,
        rupees(r.sale.amount), rupees(r.allocated), rupees(r.pending), FreskoCore.STATUS_TEXT[r.status]]);
    });
    out.push([d, '', 'TOTAL (priced)', '', '', rupees(w.totals.pricedSales), rupees(w.totals.receipts), rupees(w.totals.pending), '']);
    out.push(['', '', '', '', '', '', '', '', '']);
    w.receipts.forEach(function (s) { allocation[String(s.receipt.entryNo)] = FreskoCore.allocationText(s); });
    problems = problems.concat(w.problems);
  });
  var sheet = ensureStatementTab();
  sheet.clearContents();
  sheet.getRange(1, 1, out.length, out[0].length).setValues(out);
  sheet.getRange(1, 1, 1, out[0].length).setFontWeight('bold');
  if (problems.length) {
    sheet.getRange(out.length + 2, 1).setValue('Needs attention');
    sheet.getRange(out.length + 3, 1, problems.length, 1).setValues(problems.map(function (p) { return [p]; }));
  }
  var rsheet = SpreadsheetApp.getActive().getSheetByName('Receipts');
  var map = headerMap(rsheet);
  if (map.allocation && rsheet.getLastRow() > 1) {
    var entries = rsheet.getRange(2, map.entryNo, rsheet.getLastRow() - 1, 1).getValues();
    var statuses = rsheet.getRange(2, map.status, rsheet.getLastRow() - 1, 1).getValues();
    rsheet.getRange(2, map.allocation, entries.length, 1).setValues(entries.map(function (e, i) {
      return [statuses[i][0] === 'APPROVED' ? (allocation[String(e[0])] || '') : ''];
    }));
  }
  return problems;
}

/**
 * A pasted "APPROVED" skips the checks. Every real approval is written to the Log,
 * so an APPROVED row without one (or two APPROVED rows with one key) is flagged.
 */
function unloggedApprovals(books) {
  var log = SpreadsheetApp.getActive().getSheetByName('Log');
  var logged = {};
  if (log && log.getLastRow() > 1) {
    log.getRange(2, 3, log.getLastRow() - 1, 3).getValues().forEach(function (r) {
      if (r[2] === 'APPROVED') logged[r[0] + '|' + r[1]] = true;
    });
  }
  var out = [];
  [['Containers', books.containers], ['Sales', books.sales], ['Receipts', books.receipts], ['Expenses', books.expenses], ['Queries', books.queries]].forEach(function (t) {
    var seen = {};
    t[1].forEach(function (r) {
      if (r.status !== 'APPROVED') return;
      var key = String(r[TABS[t[0]].key]);
      if (!logged[t[0] + '|' + key]) out.push(t[0] + ' row ' + r._row + ' (' + key + ') says APPROVED but was not approved with the tick');
      if (seen[key]) out.push(t[0] + ': ' + key + ' is APPROVED on two rows (' + seen[key] + ' and ' + r._row + ')');
      seen[key] = r._row;
    });
  });
  return out;
}

/** Sheet cells show rupees; unknown stays the word UNKNOWN, never 0. */
function rupees(paise) {
  return paise === null || paise === undefined ? 'UNKNOWN' : paise / 100;
}

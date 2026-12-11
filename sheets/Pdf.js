/**
 * Fresko Books - PDFs in the same layout as the current Fresko statements:
 * container statement, master waterfall reconciliation, and container expense sheet.
 * HTML is built by the pure functions in PdfHtml.js; this file only talks to Google.
 */

function menuContainerPdf() {
  var sheet = SpreadsheetApp.getActiveSheet();
  if (sheet.getName() !== 'Containers' || sheet.getActiveRange().getRow() < 2) return toast('Select a container row on the Containers tab first.');
  var id = sheet.getRange(sheet.getActiveRange().getRow(), headerMap(sheet).id).getValue();
  showLink(makeContainerPdf(String(id)));
}

function menuExpensePdf() {
  var sheet = SpreadsheetApp.getActiveSheet();
  if (sheet.getName() !== 'Containers' || sheet.getActiveRange().getRow() < 2) return toast('Select a container row on the Containers tab first.');
  var id = sheet.getRange(sheet.getActiveRange().getRow(), headerMap(sheet).id).getValue();
  showLink(makeExpensePdf(String(id)));
}

function menuMasterPdf() {
  showLink(makeMasterPdf(String(settings()['Main debtor'] || '')));
}

function showLink(file) {
  if (!file) return;
  var html = HtmlService.createHtmlOutput('<p style="font-family:sans-serif">PDF ready: <a target="_blank" href="' +
    file.getUrl() + '">' + FreskoPdfHtml.escape(file.getName()) + '</a></p>').setWidth(420).setHeight(90);
  SpreadsheetApp.getUi().showModalDialog(html, 'Fresko');
}

/** Phone: tick "Make PDF" on a container row; the link appears in the "PDF" column. */
function tickedContainerPdf(sheet, row, map) {
  sheet.getRange(row, map.makePdf).setValue(false);
  var file = makeContainerPdf(String(sheet.getRange(row, map.id).getValue()));
  if (file && map.pdf) sheet.getRange(row, map.pdf).setValue(file.getUrl());
}

/** Phone: tick "Make master PDF" on the Settings tab; the link appears next to it. */
function tickedMasterPdf(sheet, row) {
  sheet.getRange(row, 2).setValue(false);
  var file = makeMasterPdf(String(settings()['Main debtor'] || ''));
  if (file) sheet.getRange(row, 3).setValue(file.getUrl());
}

function brand() {
  var s = settings();
  return {
    name: s['Company name'] || 'Fresko Universal',
    tagline: s['Tagline'] || '',
    address1: s['Address line 1'] || '',
    address2: s['Address line 2'] || '',
    debtorName: s['Main debtor full name'] || s['Main debtor'] || '',
    logo: logoDataUri(),
    today: Utilities.formatDate(new Date(), SpreadsheetApp.getActive().getSpreadsheetTimeZone(), 'dd MMM yyyy'),
    tz: SpreadsheetApp.getActive().getSpreadsheetTimeZone()
  };
}

var LOGO_URL = 'https://raw.githubusercontent.com/AnubhavDubey02/fresko-universe/main/fresko_universe/fresko_universe/public/images/fresko-universal-logo.png';

/** The logo is copied once into the PDF folder; its Drive ID is remembered in Settings. */
function logoDataUri() {
  var sheet = SpreadsheetApp.getActive().getSheetByName('Settings');
  var rows = sheet.getRange(2, 1, sheet.getLastRow() - 1, 2).getValues();
  var index = -1;
  rows.forEach(function (r, i) { if (String(r[0]).indexOf('Logo Drive file ID') === 0) index = i; });
  var id = index >= 0 ? String(rows[index][1] || '').trim() : '';
  var blob = null;
  if (id) {
    try { blob = DriveApp.getFileById(id).getBlob(); } catch (err) { blob = null; }
  }
  if (!blob) {
    try {
      blob = UrlFetchApp.fetch(LOGO_URL).getBlob().setName('fresko-universal-logo.png');
      var file = pdfFolder().createFile(blob);
      if (index >= 0) sheet.getRange(index + 2, 2).setValue(file.getId());
    } catch (err) {
      return '';
    }
  }
  return 'data:' + blob.getContentType() + ';base64,' + Utilities.base64Encode(blob.getBytes());
}

function pdfFolder() {
  var name = settings()['PDF folder name'] || 'Fresko PDFs';
  var found = DriveApp.getFoldersByName(name);
  return found.hasNext() ? found.next() : DriveApp.createFolder(name);
}

function savePdf(html, fileName) {
  var blob = Utilities.newBlob(html, 'text/html', fileName + '.html').getAs('application/pdf').setName(fileName + '.pdf');
  var file = pdfFolder().createFile(blob);
  logChange('PDF', fileName, 'PDF_CREATED', file.getUrl());
  return file;
}

function makeContainerPdf(containerId) {
  var books = readBooks();
  var c = books.containers.filter(function (x) { return String(x.id) === containerId && x.status === 'APPROVED'; })[0];
  if (!c) { toast('Container ' + containerId + ' is not approved yet.'); return null; }
  var w = FreskoCore.waterfall(books, c.debtor);
  var row = w.rows.filter(function (r) { return r.container.id === c.id; })[0];
  var b = brand();
  var html = FreskoPdfHtml.containerStatement(b, c, row, w);
  return savePdf(html, FreskoPdfHtml.fileName(b, c, row));
}

function makeMasterPdf(debtor) {
  if (!debtor) { toast('Set "Main debtor" on the Settings tab first.'); return null; }
  var books = readBooks();
  var w = FreskoCore.waterfall(books, debtor);
  var others = {};
  books.containers.concat(books.receipts).forEach(function (r) { if (r.status === 'APPROVED' && r.debtor && r.debtor !== debtor) others[r.debtor] = true; });
  books.sales.forEach(function (s) { if (s.status === 'APPROVED' && s.debtor && s.debtor !== debtor) others[s.debtor] = true; });
  var otherViews = Object.keys(others).sort().map(function (d) { return FreskoCore.waterfall(books, d); });
  var openQueries = books.queries.filter(function (q) { return q.status === 'APPROVED' && !String(q.resolution || '').trim(); });
  var b = brand();
  var html = FreskoPdfHtml.masterWaterfall(b, w, otherViews, openQueries, books.containers);
  return savePdf(html, b.name.replace(/\s+/g, '_') + '_-_Master_Waterfall_' + debtor + '_' + b.today.replace(/\s+/g, '_'));
}

function makeExpensePdf(containerId) {
  var books = readBooks();
  var c = books.containers.filter(function (x) { return String(x.id) === containerId && x.status === 'APPROVED'; })[0];
  if (!c) { toast('Container ' + containerId + ' is not approved yet.'); return null; }
  var b = brand();
  var html = FreskoPdfHtml.expenseSheet(b, c, books.expenses, books.receipts);
  return savePdf(html, b.name.replace(/\s+/g, '_') + '_-_Expenses_' + String(c.id).replace(/[^\w-]/g, '_'));
}

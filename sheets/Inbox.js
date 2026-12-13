/**
 * Fresko Books - Inbox. Every WhatsApp or Telegram item lands here first.
 * The AI turns NEW items into DRAFT rows; nothing is counted until approved.
 */

var INBOX_HEADERS = ['Received at', 'Source', 'Chat', 'Sender', 'Text', 'File', 'Message ID', 'State', 'Drafts', 'Note'];
var INBOX_MAX_FILE_BYTES = 10 * 1024 * 1024;

function inboxSheet() {
  var ss = SpreadsheetApp.getActive();
  var sheet = ss.getSheetByName('Inbox');
  if (!sheet) {
    sheet = ss.insertSheet('Inbox');
    sheet.getRange(1, 1, 1, INBOX_HEADERS.length).setValues([INBOX_HEADERS]).setFontWeight('bold').setBackground('#14532d').setFontColor('#ffffff');
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function inboxFolder() {
  var found = DriveApp.getFoldersByName('Fresko Inbox');
  return found.hasNext() ? found.next() : DriveApp.createFolder('Fresko Inbox');
}

/**
 * Adds one item unless its message ID is already there.
 * item: { source, chat, sender, text, messageId, at, file: { name, mime, base64 } }
 */
function addInboxItem(item) {
  var sheet = inboxSheet();
  var id = String(item.messageId || '');
  if (id && sheet.getLastRow() > 1) {
    var found = sheet.getRange(2, 7, sheet.getLastRow() - 1, 1).createTextFinder(id).matchEntireCell(true).findNext();
    if (found) return { duplicate: true, row: found.getRow() };
  }
  var fileUrl = '', fileId = '';
  if (item.file && item.file.base64) {
    var bytes = Utilities.base64Decode(item.file.base64);
    if (bytes.length <= INBOX_MAX_FILE_BYTES) {
      var blob = Utilities.newBlob(bytes, item.file.mime || 'application/octet-stream', String(item.file.name || 'file').slice(0, 80));
      var f = inboxFolder().createFile(blob);
      fileUrl = f.getUrl();
      fileId = f.getId();
    }
  }
  var at = item.at ? new Date(item.at) : new Date();
  var row = [at, String(item.source || ''), String(item.chat || ''), String(item.sender || ''), String(item.text || '').slice(0, 5000),
    fileUrl, id, 'NEW', '', fileId ? 'file:' + fileId : ''].map(FreskoAiMap.cellSafe);
  sheet.appendRow(row);
  return { row: sheet.getLastRow() };
}

/** Reads NEW Inbox rows. */
function newInboxItems(limit) {
  var sheet = inboxSheet();
  if (sheet.getLastRow() < 2) return [];
  var values = sheet.getRange(2, 1, sheet.getLastRow() - 1, INBOX_HEADERS.length).getValues();
  var out = [];
  for (var i = 0; i < values.length && out.length < (limit || 10); i++) {
    var v = values[i];
    if (v[7] !== 'NEW') continue;
    var m = /file:([\w-]+)/.exec(String(v[9] || ''));
    out.push({ row: i + 2, at: v[0], source: v[1], chat: v[2], sender: v[3], text: v[4], fileId: m ? m[1] : '' });
  }
  return out;
}

function setInboxState(row, state, drafts, note) {
  var sheet = inboxSheet();
  sheet.getRange(row, 8).setValue(state);
  if (drafts !== undefined) sheet.getRange(row, 9).setValue(drafts);
  if (note) {
    var keep = String(sheet.getRange(row, 10).getValue() || '');
    sheet.getRange(row, 10).setValue(FreskoAiMap.cellSafe((keep ? keep + ' | ' : '') + String(note).slice(0, 300)));
  }
}

// ---------- AI reading: Inbox -> DRAFT rows -> Telegram ----------

/** Writes one draft row on its tab (as DRAFT, with tick boxes) and returns its row number. */
function writeDraftRow(tab, values, note) {
  var sheet = SpreadsheetApp.getActive().getSheetByName(tab);
  var map = headerMap(sheet);
  var row = new Array(sheet.getLastColumn()).fill('');
  Object.keys(values).forEach(function (k) {
    if (map[k] && values[k] !== '' && values[k] !== null && values[k] !== undefined) row[map[k] - 1] = FreskoAiMap.cellSafe(values[k]);
  });
  if (note && map.notes) row[map.notes - 1] = FreskoAiMap.cellSafe(String(row[map.notes - 1] || '') + (row[map.notes - 1] ? ' | ' : '') + note);
  ['approve', 'reject', 'makePdf'].forEach(function (k) { if (map[k]) row[map[k] - 1] = false; });
  sheet.appendRow(row);
  var r = sheet.getLastRow();
  ['approve', 'reject', 'makePdf'].forEach(function (k) { if (map[k]) sheet.getRange(r, map[k]).insertCheckboxes(); });
  logChange(tab, 'row ' + r, 'AI_DRAFT', JSON.stringify(values).slice(0, 1500));
  return r;
}

function inboxFile(fileId) {
  if (!fileId) return null;
  try {
    var blob = DriveApp.getFileById(fileId).getBlob();
    var mime = blob.getContentType();
    if (!/^image\//.test(mime) && mime !== 'application/pdf') return null;
    return { mime: mime, base64: Utilities.base64Encode(blob.getBytes()), name: blob.getName() };
  } catch (e) {
    return null;
  }
}

/** Timed (every 5 minutes) and also called right after a Telegram photo/file arrives. */
function processInbox(limit) {
  if (!aiKey()) return 0;
  var lock = LockService.getDocumentLock();
  if (!lock.tryLock(5000)) return 0;
  var made = 0;
  try {
    var ctx = aiContext();
    newInboxItems(typeof limit === 'number' ? limit : 5).forEach(function (item) {
      var file = inboxFile(item.fileId);
      if (!FreskoAiMap.worthReading(item.text, !!file)) return setInboxState(item.row, 'SKIPPED', '', 'No numbers and no file');
      var reply = FreskoAiMap.parseResponse(aiCall(FreskoAiMap.request(aiModel(), ctx, item, file)));
      if (reply.error) {
        if (/Daily AI limit/.test(reply.error)) return; // stays NEW for tomorrow
        return setInboxState(item.row, 'ERROR', '', reply.error);
      }
      var drafts = FreskoAiMap.toDrafts(reply.items, ctx);
      if (!drafts.length) return setInboxState(item.row, 'NO_ENTRY', '', reply.summary || 'Nothing to record');
      var refs = drafts.map(function (d) {
        var note = 'AI from Inbox row ' + item.row + ' (' + d.confidence + ')';
        var r = writeDraftRow(d.tab, d.values, d.tab === 'Queries' ? '' : note);
        sendAiDraft(d.tab, r, d.doubts);
        made++;
        return d.tab + ' ' + r;
      });
      setInboxState(item.row, 'DRAFTED', refs.join(', '), reply.summary);
    });
  } finally {
    lock.releaseLock();
  }
  return made;
}

// ---------- WhatsApp reader: web app endpoint ----------

/**
 * The reader POSTs JSON { secret, items: [...], status } here. Only Inbox rows are added;
 * a leaked secret can add Inbox items but can never approve or change the books.
 */
function doPost(e) {
  var out = { ok: false };
  try {
    var body = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    var secret = PropertiesService.getScriptProperties().getProperty('WA_SECRET');
    if (!secret || body.secret !== secret) {
      out.error = 'not allowed';
    } else {
      var lock = LockService.getDocumentLock();
      lock.waitLock(20000);
      try {
        PropertiesService.getScriptProperties().setProperty('WA_SEEN', String(Date.now()));
        if (body.status) waStatus(String(body.status).slice(0, 300));
        var added = 0, dup = 0;
        (body.items || []).slice(0, 20).forEach(function (it) {
          var r = addInboxItem({ source: 'WHATSAPP', chat: it.chat, sender: it.sender, text: it.text, messageId: it.messageId, at: it.at, file: it.file });
          if (r.duplicate) dup++; else added++;
        });
        out = { ok: true, added: added, duplicate: dup };
      } finally {
        lock.releaseLock();
      }
    }
  } catch (err) {
    out = { ok: false, error: 'bad request' };
  }
  return ContentService.createTextOutput(JSON.stringify(out)).setMimeType(ContentService.MimeType.JSON);
}

/** Status lines from the reader (connected, logged out) go to the Log and to Telegram. */
function waStatus(text) {
  logChange('WhatsApp', '', 'STATUS', text);
  PropertiesService.getScriptProperties().deleteProperty('WA_STALE_SENT');
  if (/logged out|error/i.test(text) && typeof tgToken === 'function' && tgToken()) {
    Object.keys(tgChats()).forEach(function (c) { tgSend(c, 'WhatsApp reader: ' + text); });
  }
}

/** Telegram alert once if the reader has gone quiet for 3 hours (called from the Telegram poll). */
function checkWhatsAppQuiet() {
  var p = PropertiesService.getScriptProperties();
  var seen = Number(p.getProperty('WA_SEEN') || 0);
  if (!seen || p.getProperty('WA_STALE_SENT') || Date.now() - seen < 3 * 3600000) return;
  p.setProperty('WA_STALE_SENT', '1');
  Object.keys(tgChats()).forEach(function (c) { tgSend(c, 'WhatsApp reader has been quiet for 3 hours. It may be stopped or logged out.'); });
}

/** Menu: makes the secret the reader needs, and shows it with the web app link. */
function connectWhatsAppReader() {
  var ui = SpreadsheetApp.getUi();
  var p = PropertiesService.getScriptProperties();
  var secret = p.getProperty('WA_SECRET');
  if (!secret || ui.alert('WhatsApp reader', 'A reader code already exists. Make a new one? (The old one stops working.)', ui.ButtonSet.YES_NO) === ui.Button.YES) {
    secret = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '');
    p.setProperty('WA_SECRET', secret);
    logChange('WhatsApp', '', 'SECRET_CREATED', 'New reader code made');
  }
  var url = ScriptApp.getService().getUrl() || '(not deployed yet: see SETUP.md section 7)';
  var html = HtmlService.createHtmlOutput('<div style="font-family:sans-serif;font-size:13px">' +
    '<p>Put these two values in the reader\'s <b>config.json</b> on the server:</p>' +
    '<p><b>sheetUrl</b><br><textarea rows="3" style="width:100%">' + FreskoPdfHtml.escape(url) + '</textarea></p>' +
    '<p><b>secret</b><br><textarea rows="2" style="width:100%">' + FreskoPdfHtml.escape(secret) + '</textarea></p>' +
    '<p>The code only lets the reader add Inbox items. It cannot approve anything.</p></div>').setWidth(480).setHeight(330);
  ui.showModalDialog(html, 'Connect WhatsApp reader');
}

/**
 * Fresko Books - Telegram bot. Approve / reject drafts, ask for status, get PDFs.
 *
 * How it works: a timed trigger checks Telegram once a minute (getUpdates), so
 * nothing has to be published to the internet. Only chats linked with a one-time
 * code from the Sheet menu are answered; everyone else is ignored and logged.
 * The bot token lives in Script Properties, never in the Sheet or the repo.
 */

var TG_API = 'https://api.telegram.org/bot';
var TG_LINK_MINUTES = 15;
var TG_MAX_LIST = 10;
var TG_SETTLE_MS = 3 * 60 * 1000; // a draft must be unchanged this long before it is sent (no half-typed rows)
var TG_MAX_PER_RUN = 20;          // safety: more sends than this in one run pauses the bot
var TG_MAX_PER_HOUR = 60;
var TG_SENT_THIS_RUN = 0;

function tgProps() { return PropertiesService.getScriptProperties(); }
function tgToken() { return tgProps().getProperty('TG_TOKEN'); }
function tgChats() { return JSON.parse(tgProps().getProperty('TG_CHATS') || '{}'); }
function tgPaused() { return tgProps().getProperty('TG_PAUSED') || ''; }

/**
 * Calls the Telegram API. Plain calls go as JSON so numbers (offset, chat id) arrive
 * exactly; a file upload goes as a form with every other value as text.
 * The token is removed from any error text before it is logged.
 */
function tgCall(method, payload, token) {
  token = token || tgToken();
  payload = payload || {};
  var hasFile = Object.keys(payload).some(function (k) { return payload[k] && payload[k].getBytes; });
  var options = { method: 'post', muteHttpExceptions: true };
  if (hasFile) {
    var form = {};
    Object.keys(payload).forEach(function (k) {
      var v = payload[k];
      form[k] = v && v.getBytes ? v : typeof v === 'object' ? JSON.stringify(v) : String(v);
    });
    options.payload = form;
  } else {
    options.contentType = 'application/json';
    options.payload = JSON.stringify(payload);
  }
  try {
    var res = UrlFetchApp.fetch(TG_API + token + '/' + method, options);
    return JSON.parse(res.getContentText());
  } catch (err) {
    return { ok: false, description: String(err).split(token).join('<token>') };
  }
}

/** Every outgoing message passes here, so the bot can never flood a phone. */
function tgSendGuard() {
  if (tgPaused()) return false;
  TG_SENT_THIS_RUN++;
  var hour = String(Math.floor(Date.now() / 3600000));
  var count = JSON.parse(tgProps().getProperty('TG_HOUR') || '{}');
  count = count.h === hour ? count : { h: hour, n: 0 };
  count.n++;
  tgProps().setProperty('TG_HOUR', JSON.stringify(count));
  if (TG_SENT_THIS_RUN > TG_MAX_PER_RUN || count.n > TG_MAX_PER_HOUR) {
    pauseBot('Safety stop: too many messages (' + count.n + ' this hour). Send /resume or use Fresko → Resume Telegram bot.');
    return false;
  }
  return true;
}

function pauseBot(reason) {
  if (tgPaused()) return;
  tgProps().setProperty('TG_PAUSED', reason);
  logChange('Telegram', '', 'PAUSED', reason);
  Object.keys(tgChats()).forEach(function (c) {
    tgCall('sendMessage', { chat_id: c, text: 'Fresko bot paused. ' + reason });
  });
}

function resumeBot() {
  tgProps().deleteProperty('TG_PAUSED');
  tgProps().deleteProperty('TG_HOUR');
  logChange('Telegram', '', 'RESUMED', 'Bot resumed');
}

/** Menu items. */
function menuPauseBot() { pauseBot('Paused from the Sheet menu. Use Fresko → Resume Telegram bot.'); toast('Telegram bot paused.'); }
function menuResumeBot() { resumeBot(); toast('Telegram bot resumed.'); }

function tgSend(chatId, text, buttons) {
  if (!tgSendGuard()) return { ok: false, description: 'paused' };
  var payload = { chat_id: String(chatId), text: String(text).slice(0, 4000) };
  if (buttons) payload.reply_markup = { inline_keyboard: buttons };
  return tgCall('sendMessage', payload);
}

// ---------- Menu: connect, add a phone, disconnect ----------

function connectTelegram() {
  var ui = SpreadsheetApp.getUi();
  var res = ui.prompt('Connect Telegram',
    'Paste the bot token from @BotFather.\nIt is stored inside this script only (not in the Sheet).', ui.ButtonSet.OK_CANCEL);
  if (res.getSelectedButton() !== ui.Button.OK) return;
  var token = res.getResponseText().trim();
  if (!/^\d+:[\w-]{30,}$/.test(token)) return ui.alert('That does not look like a bot token. Copy it again from @BotFather.');
  var me = tgCall('getMe', {}, token);
  if (!me.ok) return ui.alert('Telegram did not accept that token: ' + (me.description || 'unknown error'));
  tgCall('deleteWebhook', {}, token); // getUpdates only works without a webhook
  // Start after the newest message already waiting, so old messages are never answered again.
  var last = tgCall('getUpdates', { offset: -1, limit: 1, timeout: 0 }, token);
  if (last.ok && last.result.length) tgProps().setProperty('TG_OFFSET', String(last.result[0].update_id + 1));
  tgProps().deleteProperty('TG_PAUSED');
  tgProps().setProperty('TG_TOKEN', token);
  tgProps().setProperty('TG_BOT', me.result.username);
  var exists = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'telegramPoll'; });
  if (!exists) ScriptApp.newTrigger('telegramPoll').timeBased().everyMinutes(1).create();
  logChange('Telegram', '@' + me.result.username, 'CONNECTED', 'Bot connected');
  linkTelegramPhone();
}

/** Shows a one-time code; the phone that sends "/link CODE" to the bot becomes an approver. */
function linkTelegramPhone() {
  var ui = SpreadsheetApp.getUi();
  if (!tgToken()) return ui.alert('Connect Telegram first (Fresko → Connect Telegram).');
  var code = Utilities.getUuid().replace(/[^0-9]/g, '').slice(0, 6);
  while (code.length < 6) code += Utilities.getUuid().replace(/[^0-9]/g, '').slice(0, 6 - code.length);
  tgProps().setProperties({ TG_LINK_CODE: code, TG_LINK_UNTIL: String(Date.now() + TG_LINK_MINUTES * 60000), TG_LINK_TRIES: '0' });
  ui.alert('Link a phone',
    'On the phone, open Telegram, search for @' + tgProps().getProperty('TG_BOT') + ', press Start, then send:\n\n/link ' + code +
    '\n\nThe code works once, for ' + TG_LINK_MINUTES + ' minutes. Answers can take up to a minute.', ui.ButtonSet.OK);
}

function disconnectTelegram() {
  ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'telegramPoll') ScriptApp.deleteTrigger(t); });
  ['TG_TOKEN', 'TG_BOT', 'TG_CHATS', 'TG_OFFSET', 'TG_LINK_CODE', 'TG_LINK_UNTIL', 'TG_LINK_TRIES', 'TG_SEEN', 'TG_WAIT', 'TG_PAUSED', 'TG_HOUR'].forEach(function (k) { tgProps().deleteProperty(k); });
  logChange('Telegram', '', 'DISCONNECTED', 'Bot token and linked phones removed');
  SpreadsheetApp.getUi().alert('Telegram disconnected. Linked phones were removed.');
}

// ---------- The once-a-minute check ----------

function telegramPoll() {
  if (!tgToken()) return;
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(2000)) return; // the previous run is still busy
  TG_SENT_THIS_RUN = 0;
  try {
    var offset = Number(tgProps().getProperty('TG_OFFSET') || 0);
    var res = tgCall('getUpdates', { offset: offset, timeout: 0, limit: 20, allowed_updates: ['message', 'callback_query'] });
    if (!res.ok && res.error_code === 409) {
      logChange('Telegram', '', 'CONFLICT', 'Another copy of this bot is also reading messages (for example a TEST copy). Disconnect Telegram there.');
    }
    if (res.ok) {
      res.result.forEach(function (u) {
        // Skip anything already handled, even if Telegram sends it again.
        if (u.update_id < offset) return;
        offset = u.update_id + 1;
        tgProps().setProperty('TG_OFFSET', String(offset));
        try { handleUpdate(u); } catch (err) { logChange('Telegram', 'update ' + u.update_id, 'ERROR', String(err)); }
      });
    }
    if (!tgPaused() && Object.keys(tgChats()).length && new Date().getMinutes() % 2 === 0) {
      try { sendNewDrafts(); } catch (err) { logChange('Telegram', '', 'ERROR', 'Sending drafts: ' + String(err)); }
      try { checkWhatsAppQuiet(); } catch (err) { /* reader not set up */ }
    }
  } finally {
    FRESKO_ACTOR = null;
    lock.releaseLock();
  }
}

function handleUpdate(u) {
  if (u.callback_query) return handleButton(u.callback_query);
  var m = u.message;
  if (!m || !m.chat) return;
  var hasFile = !!(m.photo || m.document);
  if (typeof m.text !== 'string' && !hasFile) return;
  var chatId = String(m.chat.id), text = String(m.text || m.caption || '').trim(), chats = tgChats();
  if (!chats[chatId]) {
    // Strangers are ignored silently; only link attempts are logged (see linkChat).
    if (/^\/link\s+\d{6}$/.test(text) && m.chat.type === 'private') return linkChat(m, text.split(/\s+/)[1]);
    return;
  }
  FRESKO_ACTOR = 'Telegram: ' + chats[chatId] + ' (' + chatId + ')';
  var c = FreskoBotText.command(text);
  // /stop and /resume work even while paused; everything else stays quiet until resumed.
  if (c.cmd === '/stop') { pauseBot('Paused with /stop by ' + chats[chatId] + '. Send /resume to start again.'); return; }
  if (c.cmd === '/resume') { resumeBot(); return tgSendKeyboard(chatId, 'Bot resumed.'); }
  if (tgPaused()) return;
  if (hasFile) return receiveFile(chatId, chats[chatId], m, text);
  var wait = JSON.parse(tgProps().getProperty('TG_WAIT') || '{}');
  if (wait[chatId] && text.charAt(0) !== '/') {
    var w = wait[chatId];
    delete wait[chatId];
    tgProps().setProperty('TG_WAIT', JSON.stringify(wait));
    return tgSend(chatId, rowAction('r', w.tab, w.row, w.fp, text));
  }
  if (m.reply_to_message && text.charAt(0) !== '/') {
    var target = JSON.parse(tgProps().getProperty('TG_MSGROW') || '{}')[String(m.reply_to_message.message_id)];
    if (target) return correctDraft(chatId, target.tab, target.row, text);
  }
  if (c.cmd === '/pending') return sendPending(chatId);
  if (c.cmd === '/status') return tgSend(chatId, statusText());
  if (c.cmd === '/master') return sendFile(chatId, makeMasterPdf(String(settings()['Main debtor'] || '')), 'Master waterfall');
  if (c.cmd === '/pdf' || c.cmd === '/expenses') {
    if (c.arg) return sendContainerPdf(chatId, c.arg, c.cmd === '/expenses');
    return sendContainerList(chatId, 'Which container?');
  }
  if (c.cmd === '/start' || c.cmd === '/help') return tgSendKeyboard(chatId, FreskoBotText.HELP);
  if (!c.cmd) {
    var found = FreskoBotText.matchContainer(readTab('Containers'), c.arg);
    if (found) return tgSend(chatId, (found.shortName ? found.shortName + ' — ' : '') + found.id + ': which PDF?', FreskoBotText.containerButtons([found]));
    // Text with numbers (e.g. a forwarded payment message) is read by the AI when it is connected.
    if (aiKey() && FreskoAiMap.worthReading(c.arg, false)) {
      addInboxItem({ source: 'TELEGRAM', chat: 'Telegram', sender: chats[chatId], text: c.arg, messageId: 'tg-' + chatId + '-' + m.message_id });
      tgSend(chatId, 'Reading it…');
      if (!processInbox(3)) tgSend(chatId, 'No entry found in that. Send a photo of the slip, or add it in the Sheet.');
      return;
    }
  }
  return tgSendKeyboard(chatId, 'Not sure what you mean. Use the buttons below, or send a container number.');
}

/** Sends a message and (re)shows the buttons under the message box. */
function tgSendKeyboard(chatId, text) {
  if (!tgSendGuard()) return { ok: false, description: 'paused' };
  return tgCall('sendMessage', { chat_id: String(chatId), text: String(text).slice(0, 4000), reply_markup: FreskoBotText.KEYBOARD });
}

function sendContainerList(chatId, intro) {
  var buttons = FreskoBotText.containerButtons(readTab('Containers'));
  if (!buttons.length) return tgSend(chatId, 'No approved containers yet.');
  tgSend(chatId, intro + ' Tap one (newest first):', buttons);
}

function linkChat(m, code) {
  var p = tgProps();
  var chatId = String(m.chat.id);
  var tries = Number(p.getProperty('TG_LINK_TRIES') || 0) + 1;
  p.setProperty('TG_LINK_TRIES', String(tries));
  var valid = p.getProperty('TG_LINK_CODE') && Date.now() < Number(p.getProperty('TG_LINK_UNTIL') || 0) && tries <= 5;
  if (!valid || code !== p.getProperty('TG_LINK_CODE')) {
    if (tries >= 5) p.deleteProperty('TG_LINK_CODE'); // too many wrong codes: make a new one from the Sheet
    logChange('Telegram', chatId, 'LINK_FAILED', 'Wrong or expired code');
    return tgSend(chatId, 'That code is wrong or expired. Make a new one in the Sheet: Fresko → Link a Telegram phone.');
  }
  var chats = tgChats();
  var name = [m.from && m.from.first_name, m.from && m.from.last_name].filter(function (x) { return x; }).join(' ') || 'Telegram user';
  chats[chatId] = name;
  p.setProperty('TG_CHATS', JSON.stringify(chats));
  p.deleteProperty('TG_LINK_CODE');
  logChange('Telegram', chatId, 'LINKED', name);
  tgSendKeyboard(chatId, 'Linked, ' + name + '. You can now approve Fresko drafts here.\n\n' + FreskoBotText.HELP);
}

// ---------- Drafts and buttons ----------

function rowFingerprint(name, r) {
  var keys = TABS[name].columns.map(function (c) { return c[0]; }).concat(['status', 'replaces', 'reason']);
  var digest = Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, FreskoBotText.fingerprintSource(keys, r), Utilities.Charset.UTF_8);
  return digest.slice(0, 4).map(function (b) { return ('0' + (b & 0xff).toString(16)).slice(-2); }).join('');
}

function draftsByTab() {
  var out = [];
  Object.keys(TABS).forEach(function (name) {
    readTab(name).forEach(function (r) { if (r.status === 'DRAFT') out.push({ tab: name, row: r }); });
  });
  return out;
}

function draftMessage(d) {
  var fp = rowFingerprint(d.tab, d.row);
  return {
    text: FreskoBotText.describe(d.tab, d.row) + '\n(' + d.tab + ' row ' + d.row._row + ')',
    buttons: [[{ text: 'Approve', callback_data: FreskoBotText.encode('a', d.tab, d.row._row, fp) },
      { text: 'Reject', callback_data: FreskoBotText.encode('r', d.tab, d.row._row, fp) }]]
  };
}

function sendPending(chatId) {
  var drafts = draftsByTab();
  if (!drafts.length) return tgSend(chatId, 'Nothing waiting for approval.');
  drafts.slice(0, TG_MAX_LIST).forEach(function (d) { var m = draftMessage(d); var res = tgSend(chatId, m.text, m.buttons); if (res && res.ok) rememberMessage(res.result.message_id, d.tab, d.row._row); });
  if (drafts.length > TG_MAX_LIST) tgSend(chatId, (drafts.length - TG_MAX_LIST) + ' more waiting. Approve these, then send /pending again.');
}

/** Sends drafts that have stayed unchanged for a few minutes and were not sent before. */
function sendNewDrafts() {
  var seen = JSON.parse(tgProps().getProperty('TG_SEEN') || '{}');
  var next = {}, now = Date.now(), chats = Object.keys(tgChats()), sent = 0;
  draftsByTab().forEach(function (d) {
    var id = d.tab + '|' + d.row._row, fp = rowFingerprint(d.tab, d.row);
    var s = seen[id] && seen[id].fp === fp ? seen[id] : { fp: fp, since: now, sent: false };
    next[id] = s;
    if (!s.sent && now - s.since >= TG_SETTLE_MS && sent < TG_MAX_LIST) {
      // Mark as sent and save before sending, so a failure later can never cause a resend loop.
      s.sent = true;
      sent++;
      tgProps().setProperty('TG_SEEN', JSON.stringify(Object.assign({}, seen, next)));
      var m = draftMessage(d);
      chats.forEach(function (c) { var res = tgSend(c, 'New draft:\n' + m.text, m.buttons); if (res && res.ok) rememberMessage(res.result.message_id, d.tab, d.row._row); });
    }
  });
  tgProps().setProperty('TG_SEEN', JSON.stringify(next));
}

function handleButton(q) {
  var chatId = String(q.message && q.message.chat && q.message.chat.id), chats = tgChats();
  if (!chats[chatId]) { tgCall('answerCallbackQuery', { callback_query_id: q.id }); return; }
  FRESKO_ACTOR = 'Telegram: ' + chats[chatId] + ' (' + chatId + ')';
  var pdf = FreskoBotText.decodePdf(q.data);
  if (pdf) {
    tgCall('answerCallbackQuery', { callback_query_id: q.id, text: 'Making the PDF…' });
    return sendContainerPdf(chatId, pdf.id, pdf.expenses);
  }
  var d = FreskoBotText.decode(q.data);
  if (!d) { tgCall('answerCallbackQuery', { callback_query_id: q.id, text: 'Old button. Send /pending.' }); return; }
  tgCall('answerCallbackQuery', { callback_query_id: q.id });
  if (d.action === 'r') {
    var check = findDraft(d);
    if (typeof check === 'string') return tgSend(chatId, check);
    var wait = JSON.parse(tgProps().getProperty('TG_WAIT') || '{}');
    wait[chatId] = d;
    tgProps().setProperty('TG_WAIT', JSON.stringify(wait));
    return tgSend(chatId, 'Why reject it? Type the reason (it is kept with the row).');
  }
  var result = rowAction('a', d.tab, d.row, d.fp);
  tgCall('editMessageReplyMarkup', { chat_id: chatId, message_id: q.message.message_id, reply_markup: { inline_keyboard: [] } });
  tgSend(chatId, result);
}

/** The row must still be the same DRAFT the button was made for; rows can move or change in the Sheet. */
function findDraft(d) {
  var sheet = SpreadsheetApp.getActive().getSheetByName(d.tab);
  var map = headerMap(sheet);
  if (d.row < 2 || d.row > sheet.getLastRow()) return 'That row no longer exists. Send /pending for the current list.';
  var r = rawRow(sheet, d.row, map);
  if (rowFingerprint(d.tab, r) !== d.fp) return 'That row was changed after this message. Send /pending for the current version.';
  if (r.status !== 'DRAFT') return 'That row is already ' + r.status + '.';
  return { sheet: sheet, map: map };
}

function rowAction(action, tab, row, fp, reason) {
  var found = findDraft({ tab: tab, row: row, fp: fp });
  if (typeof found === 'string') return found;
  return action === 'a' ? approveRow(found.sheet, tab, row, found.map) : rejectRow(found.sheet, tab, row, found.map, reason);
}

// ---------- Status and PDFs ----------

function statusText() {
  var s = settings();
  var debtor = String(s['Main debtor'] || '');
  if (!debtor) return 'Set "Main debtor" on the Settings tab first.';
  return FreskoBotText.status(FreskoCore.waterfall(readBooks(), debtor), s['Main debtor full name']);
}

function sendContainerPdf(chatId, text, expenses) {
  var c = FreskoBotText.matchContainer(readTab('Containers'), text);
  if (!c) return sendContainerList(chatId, 'Could not find "' + String(text).slice(0, 40) + '".');
  sendFile(chatId, expenses ? makeExpensePdf(String(c.id)) : makeContainerPdf(String(c.id)), (c.shortName || c.id));
}

function sendFile(chatId, file, caption) {
  if (!file) return tgSend(chatId, 'Could not make that PDF. Check the Sheet for the reason.');
  if (!tgSendGuard()) return;
  var res = tgCall('sendDocument', { chat_id: String(chatId), document: file.getBlob(), caption: caption });
  if (!res.ok) tgSend(chatId, 'PDF saved in Drive but sending failed: ' + file.getUrl());
}

// ---------- AI drafts on Telegram ----------

/** A photo or file sent to the bot: saved to the Inbox and read by the AI straight away. */
function receiveFile(chatId, name, m, caption) {
  if (!aiKey()) return tgSend(chatId, 'AI is not connected yet, so I cannot read files. Use Fresko → Connect AI in the Sheet.');
  var f = m.photo ? m.photo[m.photo.length - 1] : m.document; // the largest photo size
  var mime = m.photo ? 'image/jpeg' : String(m.document.mime_type || '');
  if (!/^image\//.test(mime) && mime !== 'application/pdf') return tgSend(chatId, 'Please send a photo or a PDF.');
  if (f.file_size && f.file_size > INBOX_MAX_FILE_BYTES) return tgSend(chatId, 'That file is over 10 MB. Send a smaller photo.');
  var info = tgCall('getFile', { file_id: f.file_id });
  if (!info.ok) return tgSend(chatId, 'Could not download that file from Telegram. Try again.');
  var blob;
  try {
    var res = UrlFetchApp.fetch('https://api.telegram.org/file/bot' + tgToken() + '/' + info.result.file_path, { muteHttpExceptions: true });
    if (res.getResponseCode() !== 200) return tgSend(chatId, 'Could not download that file from Telegram. Try again.');
    blob = res.getBlob();
  } catch (err) {
    return tgSend(chatId, 'Could not download that file from Telegram. Try again.'); // the error text contains the token: not logged
  }
  addInboxItem({ source: 'TELEGRAM', chat: 'Telegram', sender: name, text: caption, messageId: 'tg-' + chatId + '-' + m.message_id,
    file: { name: (m.document && m.document.file_name) || 'photo.jpg', mime: mime, base64: Utilities.base64Encode(blob.getBytes()) } });
  tgSend(chatId, 'Got it. Reading…');
  if (!processInbox(3)) tgSend(chatId, 'I could not find an entry in that. Check the Inbox tab, or add it in the Sheet.');
}

/** Sends an AI draft at once (with its questions) and remembers which row the message is about. */
function sendAiDraft(tab, row, doubts) {
  var chats = Object.keys(tgChats());
  if (!tgToken() || !chats.length) return;
  var sheet = SpreadsheetApp.getActive().getSheetByName(tab);
  var r = rawRow(sheet, row, headerMap(sheet));
  var m = draftMessage({ tab: tab, row: r });
  var text = 'AI draft:\n' + m.text + (doubts && doubts.length ? '\n\nQuestions: ' + doubts.join(' / ') + '\nReply to this message with the answer.' : '');
  var seen = JSON.parse(tgProps().getProperty('TG_SEEN') || '{}');
  seen[tab + '|' + row] = { fp: rowFingerprint(tab, r), since: Date.now(), sent: true }; // so the timed sender does not repeat it
  tgProps().setProperty('TG_SEEN', JSON.stringify(seen));
  chats.forEach(function (c) {
    var res = tgSend(c, text, m.buttons);
    if (res && res.ok) rememberMessage(res.result.message_id, tab, row);
  });
}

function rememberMessage(messageId, tab, row) {
  var map = JSON.parse(tgProps().getProperty('TG_MSGROW') || '{}');
  map[String(messageId)] = { tab: tab, row: row };
  var keys = Object.keys(map);
  if (keys.length > 200) keys.slice(0, keys.length - 200).forEach(function (k) { delete map[k]; });
  tgProps().setProperty('TG_MSGROW', JSON.stringify(map));
}

/** A reply to a draft message: the AI applies the correction to that DRAFT row only. */
function correctDraft(chatId, tab, row, text) {
  var sheet = SpreadsheetApp.getActive().getSheetByName(tab);
  var map = headerMap(sheet);
  if (row > sheet.getLastRow()) return tgSend(chatId, 'That row no longer exists.');
  var current = rawRow(sheet, row, map);
  if (current.status !== 'DRAFT') return tgSend(chatId, 'That row is already ' + current.status + '. Correct it in the Sheet with a replacing row.');
  if (!aiKey()) return tgSend(chatId, 'AI is not connected, so please correct the row in the Sheet.');
  var ctx = aiContext();
  var reply = FreskoAiMap.parseResponse(aiCall(FreskoAiMap.correctionRequest(aiModel(), ctx, tab, current, text)));
  if (reply.error) return tgSend(chatId, 'Could not apply that: ' + reply.error);
  var draft = FreskoAiMap.toDrafts(reply.items, ctx).filter(function (d) { return d.tab === tab; })[0];
  if (!draft) return tgSend(chatId, 'I did not understand the correction. Please fix it in the Sheet.');
  var changes = FreskoAiMap.changedFields(current, draft);
  var keys = Object.keys(changes).filter(function (k) { return map[k]; });
  if (!keys.length) return tgSend(chatId, 'Nothing changed. ' + (draft.doubts.length ? 'Still unclear: ' + draft.doubts.join(' / ') : ''));
  keys.forEach(function (k) { sheet.getRange(row, map[k]).setValue(FreskoAiMap.cellSafe(changes[k])); });
  logChange(tab, 'row ' + row, 'AI_CORRECTION', text.slice(0, 300) + ' -> ' + JSON.stringify(changes).slice(0, 1000));
  sendAiDraft(tab, row, draft.doubts);
}

/**
 * Fresko Books - AI connection (OpenAI). Reads Inbox items into DRAFT rows.
 * The key lives in Script Properties only. A daily cap stops runaway spend.
 */

var AI_URL = 'https://api.openai.com/v1/chat/completions';
var AI_DEFAULT_MODEL = 'gpt-4.1-mini';
var AI_DEFAULT_DAILY_LIMIT = 100;

function aiKey() { return PropertiesService.getScriptProperties().getProperty('AI_KEY'); }

function aiModel() { return String(settings()['AI model'] || AI_DEFAULT_MODEL).trim(); }

/** Counts calls per day; returns false (and does not call) once the daily limit is reached. */
function aiBudgetOk() {
  var p = PropertiesService.getScriptProperties();
  var today = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd');
  var used = JSON.parse(p.getProperty('AI_USED') || '{}');
  if (used.d !== today) used = { d: today, n: 0 };
  var limit = Number(settings()['AI daily limit'] || AI_DEFAULT_DAILY_LIMIT);
  if (used.n >= limit) return false;
  used.n++;
  p.setProperty('AI_USED', JSON.stringify(used));
  return true;
}

/** One call to the AI. Returns the parsed JSON reply, or { error }. The key never appears in errors. */
function aiCall(body) {
  var key = aiKey();
  if (!key) return { error: { message: 'AI is not connected (Fresko → Connect AI)' } };
  if (!aiBudgetOk()) return { error: { message: 'Daily AI limit reached (Settings: AI daily limit). Try again tomorrow.' } };
  try {
    var res = UrlFetchApp.fetch(AI_URL, {
      method: 'post', contentType: 'application/json', muteHttpExceptions: true,
      headers: { Authorization: 'Bearer ' + key }, payload: JSON.stringify(body)
    });
    return JSON.parse(res.getContentText());
  } catch (err) {
    return { error: { message: String(err).split(key).join('<key>') } };
  }
}

function connectAi() {
  var ui = SpreadsheetApp.getUi();
  var res = ui.prompt('Connect AI', 'Paste your OpenAI API key (starts with sk-).\nIt is stored inside this script only (not in the Sheet).', ui.ButtonSet.OK_CANCEL);
  if (res.getSelectedButton() !== ui.Button.OK) return;
  var key = res.getResponseText().trim();
  if (!/^sk-[\w-]{20,}$/.test(key)) return ui.alert('That does not look like an OpenAI key.');
  PropertiesService.getScriptProperties().setProperty('AI_KEY', key);
  var exists = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'processInbox'; });
  if (!exists) ScriptApp.newTrigger('processInbox').timeBased().everyMinutes(5).create();
  logChange('AI', aiModel(), 'CONNECTED', 'AI key saved');
  testAi();
}

/** Sends one tiny request to check the key and the model name. */
function testAi() {
  var json = aiCall({ model: aiModel(), messages: [{ role: 'user', content: 'Reply with the word OK.' }], max_tokens: 5 });
  var ok = json && json.choices && json.choices.length;
  var text = ok ? 'AI works (model ' + aiModel() + ').' : 'AI test failed: ' + ((json.error && json.error.message) || 'unknown error') +
    '\nIf the model name is wrong, change "AI model" on the Settings tab.';
  try { SpreadsheetApp.getUi().alert(text); } catch (e) { /* no open Sheet */ }
  return text;
}

function disconnectAi() {
  PropertiesService.getScriptProperties().deleteProperty('AI_KEY');
  ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'processInbox') ScriptApp.deleteTrigger(t); });
  logChange('AI', '', 'DISCONNECTED', 'AI key removed');
  SpreadsheetApp.getUi().alert('AI disconnected.');
}

/** What the AI is told about the books: approved containers and known debtors. */
function aiContext() {
  var s = settings();
  var containers = readTab('Containers').filter(function (c) { return c.status === 'APPROVED'; });
  containers.sort(function (a, b) { return (FreskoCore.toNumber(b.payOrder) || 0) - (FreskoCore.toNumber(a.payOrder) || 0); });
  var debtors = {};
  if (s['Main debtor']) debtors[s['Main debtor']] = true;
  containers.forEach(function (c) { if (c.debtor) debtors[c.debtor] = true; });
  readTab('Receipts').forEach(function (r) { if (r.status === 'APPROVED' && r.debtor) debtors[r.debtor] = true; });
  return {
    today: Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'dd-MM-yyyy'),
    mainDebtor: String(s['Main debtor'] || ''),
    debtors: Object.keys(debtors),
    containers: containers
  };
}

function menuProcessInbox() {
  if (!aiKey()) return SpreadsheetApp.getUi().alert('Connect AI first (Fresko → Connect AI).');
  var n = processInbox(10);
  toast(n ? n + ' draft(s) made from the Inbox.' : 'No new drafts. See the Inbox tab "State" and "Note" columns.');
}

#!/usr/bin/env node
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../fresko_universe/fresko_universe/fresko_core/page/fresko_money/fresko_money.js'), 'utf8');
const dialogs = [];
const frappe = {
  pages: { 'fresko-money': {} },
  user_roles: ['Fresko Accounts'],
  session: { user: 'accounts@example.test' },
  ui: { Dialog: function(options) { this.options = options; this.show = () => {}; this.hide = () => {}; dialogs.push(this); } },
  defaults: { get_user_default: () => 'Fresko Test Co' },
  datetime: { now_datetime: () => '2026-10-03 10:00:00' }
};
const context = vm.createContext({ frappe, crypto: { randomUUID: () => 'stable-event-id' }, console, __: (value) => value });
vm.runInContext(source, context, { filename: 'fresko_money.js' });
const ui = vm.runInContext('fresko_money', context);

assert.equal(ui.workflow_kind('collection'), 'collection');
assert.equal(ui.workflow_kind('allocation'), 'payment_allocation');
assert.equal(ui.workflow_kind('adjustment'), 'adjustment');
assert.equal(ui.workflow_kind('application'), 'adjustment_application');
assert.deepEqual(JSON.parse(JSON.stringify(ui.workflow_arg('collection', 'COLL-1', 7))), { collection_name: 'COLL-1', expected_version: 7 });
assert.deepEqual(JSON.parse(JSON.stringify(ui.workflow_arg('allocation', 'PAL-1', 3))), { allocation_name: 'PAL-1', expected_version: 3 });
assert.deepEqual(JSON.parse(JSON.stringify(ui.workflow_arg('adjustment', 'ADJ-1', 4))), { adjustment_name: 'ADJ-1', expected_version: 4 });
assert.deepEqual(JSON.parse(JSON.stringify(ui.workflow_arg('application', 'ADJA-1', 5))), { application_name: 'ADJA-1', expected_version: 5 });

function jqueryButton() {
  return { on(_event, handler) { this.handler = handler; return this; }, text(value) { this.label = value; return this; } };
}
context.$ = jqueryButton;
const actions = [];
ui.has_role = (role) => role === 'Fresko Accounts';
ui.call_api = (method, args) => actions.push({ method, args });
ui.refresh_all = () => {};
ui.render_workflow_buttons({ append: (button) => actions.push(button) }, 'collection', {
  name: 'COLL-1', status: 'DRAFT', prepared_by: frappe.session.user, version: 7
});
const submitButton = actions.find((button) => button.label === 'Submit');
assert.ok(submitButton, 'draft maker sees a submit action');
submitButton.handler();
assert.deepEqual(JSON.parse(JSON.stringify(actions.at(-1))), {
  method: 'fresko_universe.money.submit_collection',
  args: { collection_name: 'COLL-1', expected_version: 7 }
});

frappe.user_roles = ['Fresko Accounts', 'External Supplier Viewer'];
assert.equal(ui.is_supplier(), true, 'supplier substring blocks mixed internal roles');
let deniedText = '';
context.$ = () => ({ html: (value) => { deniedText = value; } });
ui.init({ main: {} });
assert.match(deniedText, /Access denied/);

frappe.user_roles = ['Fresko Accounts'];
ui.get_company = () => 'Fresko Test Co';
ui.call_api = (method, args, callback) => actions.push({ method, args, callback });
ui.refresh_all = () => {};
ui.show_capture_collection_dialog();
const capture = dialogs.at(-1);
const fields = Object.fromEntries(capture.options.fields.map((field) => [field.fieldname, field]));
assert.equal(fields.source_evidence.fieldtype, 'Link');
assert.equal(fields.source_evidence.options, 'Fresko Evidence');
assert.notEqual(fields.source_evidence.reqd, 1, 'cash declaration may omit a supporting slip');
assert.equal(fields.bank_account.options, 'Bank Account');
assert.equal(fields.customer.options, 'Customer');
assert.ok(fields.source_classification.options.includes('CASH_DECLARATION'));
assert.ok(fields.source_classification.options.includes('BANK_RECEIPT'));
assert.ok(fields.source_classification.options.includes('BANK_CREDIT_CONFIRMATION'));
assert.ok(fields.source_classification.options.includes('RTGS_NEFT'));

const cashValues = { direction: 'INFLOW', amount_state: 'KNOWN', amount: '12.00', payment_channel: 'CASH', source_classification: 'CASH_DECLARATION' };
capture.options.primary_action(cashValues);
capture.options.primary_action({ ...cashValues });
const cashCalls = actions.slice(-2);
assert.ok(cashCalls.every((call) => call.method === 'fresko_universe.money.create_collection'));
assert.ok(cashCalls.every((call) => call.args.source_event_id === 'stable-event-id'), 'retry reuses the dialog event id');
assert.ok(cashCalls.every((call) => call.args.company === 'Fresko Test Co'));
assert.ok(cashCalls.every((call) => !call.args.source_evidence), 'cash capture does not require bank evidence');

const bankValues = { direction: 'INFLOW', amount_state: 'KNOWN', amount: '12.00', payment_channel: 'BANK', bank_state: 'BANK_CLEARED', source_classification: 'RTGS_NEFT', source_evidence: 'EVIDENCE-1' };
capture.options.primary_action(bankValues);
const bankCall = actions.at(-1);
assert.equal(bankCall.args.source_classification, 'RTGS_NEFT');
assert.equal(bankCall.args.source_evidence, 'EVIDENCE-1');

assert.equal(ui.workflow_kind('expense'), 'expense');
assert.deepEqual(JSON.parse(JSON.stringify(ui.workflow_arg('expense', 'EXP-1', 2))), { expense_name: 'EXP-1', expected_version: 2 });
ui.get_container = () => 'CONT-1';
ui.show_propose_expense_dialog();
const expense = dialogs.at(-1);
const expenseFields = Object.fromEntries(expense.options.fields.map((field) => [field.fieldname, field]));
assert.equal(expenseFields.evidence.reqd, 1, 'an expense needs its bill');
assert.equal(expenseFields.container.default, 'CONT-1');
expense.options.primary_action({ container: 'CONT-1', expense_category: 'CUSTOMS_DUTY', payee: 'CHA', amount: '100.00', paid_by: 'FRESKO', paid_by_customer: 'SNS', setoff_adjustment: 'ADJ-1', evidence: 'EV-1' });
const expenseCall = actions.at(-1);
assert.equal(expenseCall.method, 'fresko_universe.money.propose_expense');
assert.equal(expenseCall.args.company, 'Fresko Test Co');
assert.equal(expenseCall.args.source_event_id, 'stable-event-id');
assert.equal('setoff_adjustment' in expenseCall.args, false, 'a Fresko-paid expense never sends a set-off');
assert.equal('paid_by_customer' in expenseCall.args, false);

// Payment queue preview: shows the rates-final order; "Move up" resends the shown order as priority.
function queueElement() {
  return { kids: [], label: '', empty() { this.kids = []; return this; }, append(child) { this.kids.push(child); return this; },
    text(value) { this.label = value; return this; }, on(_event, handler) { this.handler = handler; return this; } };
}
context.$ = () => queueElement();
const queueBox = queueElement();
const planCalls = [];
const splitDialog = { fields_dict: { queue: { wrapper: queueBox } }, get_value: () => 'COLL-9' };
context.$ = (value) => value === queueBox ? queueBox : queueElement();
ui.call_api = (method, args, callback) => planCalls.push({ method, args, callback });
const splitState = { priority: null, plan: {
  currency: 'INR', available_amount: '1000.00', proposed_amount: '1000.00', unallocated_remainder: '0.00',
  queue: [{ position: 1, container: 'C-A', container_no: 'AAAA1', moved_up: false }, { position: 2, container: 'C-B', container_no: 'BBBB2', moved_up: false }],
  allocations: [{ container: 'C-A', amount: '600.10' }, { container: 'C-B', amount: '0.20' }, { container: 'C-B', amount: '399.70' }],
  awaiting_rates: [{ container: 'C-P', container_no: 'PLUM1' }] } };
ui.render_payment_queue(splitDialog, splitState);
const queueRows = queueBox.kids.slice(1).map((row) => row.label);
assert.deepEqual(queueRows, ['#1 AAAA1 - INR 600.10', '#2 BBBB2 - INR 399.90', 'PLUM1 - waiting for final rates; gets nothing yet']);
const moveUp = queueBox.kids[2].kids.find((child) => child.label === 'Move up');
assert.ok(moveUp && !queueBox.kids[1].kids.length, 'only lower rows can move up');
moveUp.handler();
assert.equal(planCalls.at(-1).method, 'fresko_universe.money.plan_oldest_first_allocation');
assert.deepEqual(JSON.parse(planCalls.at(-1).args.priority), ['C-B', 'C-A']);
assert.deepEqual(splitState.priority, ['C-B', 'C-A']);
context.$ = jqueryButton;
console.log('test_money_ui.cjs passed');

// A delayed response must not replace the result of a newer filter selection.
const pending = [], notices = [], rendered = [];
const raceFrappe = { ...frappe, call: (request) => pending.push(request), msgprint: (message) => notices.push(message) };
const raceContext = vm.createContext({ frappe: raceFrappe, console, __: (value) => value });
vm.runInContext(source, raceContext);
const raceUI = vm.runInContext('fresko_money', raceContext);
let selectedContainer = 'A';
raceUI.get_company = () => 'Fresko Test Co';
raceUI.get_container = () => selectedContainer;
raceUI.get_cutoff = () => '2026-10-03 10:00:00';
raceUI.call_api('fresko_universe.money.get_container_receivable', { container: 'A' }, (result) => rendered.push(result.container));
selectedContainer = 'B';
raceUI.call_api('fresko_universe.money.get_container_receivable', { container: 'B' }, (result) => rendered.push(result.container));
assert.equal(pending.length, 2, 'a slow read must not prevent the newly selected read');
pending[1].callback({ message: { container: 'B' } });
pending[0].callback({ message: { container: 'A' } });
assert.deepEqual(rendered, ['B'], 'the obsolete response cannot overwrite current data');
assert.equal(pending[0].freeze, false, 'reads must permit filter changes');
assert.equal(notices.length, 0);
raceUI.call_api('fresko_universe.money.submit_collection', {}, () => {});
raceUI.call_api('fresko_universe.money.submit_collection', {}, () => {});
assert.equal(pending.length, 3, 'duplicate writes stay serialized');
assert.equal(pending[2].freeze, true);
assert.equal(notices.length, 1);
pending[2].callback({ message: {} });
assert.equal(raceUI.in_flight, false);
console.log('Money delayed-read and duplicate-write checks passed');

// FR-QA-016: exercise the receiving page, not only sessionStorage transport.
async function testExactMoneyTargets() {
  const nodes = new Map(), storage = new Map(), requests = [], warnings = [], writes = [];
  let focused = null, activeCompany = 'Company A';
  class Element {
    constructor() { this.attrs = {}; this.children = []; this[0] = { focus: () => { focused = this; }, scrollIntoView() {} }; }
    find(selector) { if (!nodes.has(selector)) nodes.set(selector, new Element()); return nodes.get(selector); }
    remove() { this.children = []; nodes.delete('#fm-target-record'); return this; }
    attr(key, value) { this.attrs[key] = value; return this; }
    append(value) { this.children.push(value); return this; }
    prepend(value) { this.children.unshift(value); nodes.set('#fm-target-record', value); return this; }
    text(value) { this.label = value; return this; }
    on(event, handler) { this.handler = handler; return this; }
    trigger(event) { this.triggered = event; return this; }
  }
  const root = new Element();
  const targetFrappe = {
    ...frappe, user_roles: ['Fresko Accounts', 'Fresko Approver'],
    call: (request) => { requests.push(request); return targetFrappe.response(request); },
    get_route: () => ['fresko-money'], msgprint: (message) => warnings.push(message)
  };
  const targetContext = vm.createContext({
    frappe: targetFrappe, __: (value) => value, console,
    $: (value) => value === root ? root : new Element(),
    sessionStorage: { getItem: (key) => storage.get(key) || null, setItem: (key, value) => storage.set(key, value), removeItem: (key) => storage.delete(key) }
  });
  vm.runInContext(source, targetContext);
  const targetUI = vm.runInContext('fresko_money', targetContext);
  targetUI.page = { main: root };
  targetUI.get_company = () => activeCompany;
  targetUI.get_container = () => null;
  targetUI.get_cutoff = () => null;
  targetUI.company_field = { set_value: (value) => { activeCompany = value; } };
  targetUI.call_api = (method, args) => writes.push({ method, args });
  function prepare(doctype, name, action, status, allowed = true) {
    storage.set('fresko_money_target', JSON.stringify({ doctype, document_name: name, action }));
    targetFrappe.response = () => Promise.resolve({ message: {
      doctype, action, allowed, blocked_reason: allowed ? null : 'Action changed',
      record: { name, company: 'Company B', status, version: 9, prepared_by: 'maker', verified_by: 'verifier' }
    } });
  }
  prepare('Fresko Collection', 'COLLECTION-OUTSIDE-FIRST-25', 'verify_collection', 'REVIEW_PENDING');
  await targetUI.consume_action_target();
  let panel = nodes.get('#fm-target-record');
  assert.equal(panel.attrs['data-document-name'], 'COLLECTION-OUTSIDE-FIRST-25');
  assert.equal(panel.attrs['data-doctype'], 'Fresko Collection');
  assert.equal(activeCompany, 'Company B', 'company follows authorized server record');
  assert.equal(focused, panel, 'exact record panel receives focus');
  assert.equal(storage.has('fresko_money_target'), false, 'handled target consumed');
  const verify = panel.children.at(-1).children.find((element) => element.label === 'Verify');
  assert.ok(verify, 'fresh authorized record renders the intended action');
  assert.equal(writes.length, 0, 'navigation never executes a mutation');
  verify.handler();
  assert.deepEqual(JSON.parse(JSON.stringify(writes[0])), {
    method: 'fresko_universe.money.verify_collection', args: { collection_name: 'COLLECTION-OUTSIDE-FIRST-25', expected_version: 9 }
  });

  prepare('Fresko Payment Allocation', 'PAL-EXACT', 'approve_payment_allocation', 'VERIFIED');
  targetFrappe.pages['fresko-money'].on_page_show();
  await new Promise((resolve) => setImmediate(resolve));
  panel = nodes.get('#fm-target-record');
  assert.equal(panel.attrs['data-doctype'], 'Fresko Payment Allocation', 'cached Page handles a new typed target');
  assert.equal(panel.attrs['data-document-name'], 'PAL-EXACT');

  prepare('Fresko Collection', 'MOVED-STATE', 'verify_collection', 'APPROVED', false);
  await targetUI.consume_action_target();
  assert.equal(nodes.get('#fm-target-record').children.at(-1).children.length, 1);
  assert.equal(nodes.get('#fm-target-record').children.at(-1).children[0].label, 'Action changed');

  prepare('Fresko Collection', 'HIDDEN-COLL', 'verify_collection', 'REVIEW_PENDING');
  targetFrappe.response = () => Promise.reject(new Error('Permission denied'));
  await targetUI.consume_action_target();
  assert.equal(nodes.has('#fm-target-record'), false, 'denied record never gets a detail panel');
  assert.ok(warnings.at(-1).includes('unavailable'));
  assert.ok(!warnings.at(-1).includes('HIDDEN-COLL'), 'failure message does not echo untrusted identifier');

  const requestsBeforeInvalid = requests.length;
  storage.set('fresko_money_target', JSON.stringify({ doctype: 'User', document_name: 'Administrator', action: 'verify_collection' }));
  await targetUI.consume_action_target();
  assert.equal(requests.length, requestsBeforeInvalid, 'invalid target never issues an arbitrary document request');

  prepare('Fresko Collection', 'SUPPLIER-TARGET', 'verify_collection', 'REVIEW_PENDING');
  targetFrappe.user_roles = ['Fresko Accounts', 'Fresko Supplier Viewer'];
  await targetUI.consume_action_target();
  assert.equal(requests.length, requestsBeforeInvalid, 'Supplier-first denial applies before target fetch');
  targetFrappe.user_roles = ['Fresko Accounts'];

  prepare('Fresko Collection', 'OLD-CONTEXT', 'verify_collection', 'REVIEW_PENDING');
  let release;
  const oldResponse = targetFrappe.response;
  targetFrappe.response = () => new Promise((resolve) => { release = resolve; });
  const obsolete = targetUI.consume_action_target();
  activeCompany = 'New Manual Context';
  release(await oldResponse());
  await obsolete;
  assert.equal(nodes.has('#fm-target-record'), false, 'stale target cannot overwrite newer Company selection');
  assert.equal(activeCompany, 'New Manual Context');

  prepare('Fresko Collection', 'SUPERSEDED-TARGET', 'verify_collection', 'REVIEW_PENDING');
  const firstResponse = targetFrappe.response;
  targetFrappe.response = () => new Promise((resolve) => { release = resolve; });
  const firstRequest = targetUI.consume_action_target();
  prepare('Fresko Payment Allocation', 'LATEST-TARGET', 'approve_payment_allocation', 'VERIFIED');
  targetFrappe.user_roles = ['Fresko Approver'];
  release(await firstResponse());
  await firstRequest;
  assert.equal(nodes.get('#fm-target-record').attrs['data-document-name'], 'LATEST-TARGET', 'newer handoff survives an older response and is selected');
  console.log('Money exact-target receiver checks passed (selection, cached Page, current token, changed state, denial, typed input, Supplier, stale context)');
}
testExactMoneyTargets().catch((error) => { console.error(error); process.exitCode = 1; });

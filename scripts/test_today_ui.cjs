/**
 * Offline checks for the Fresko Today page's pure logic (Node VM, no browser).
 * Browser rendering on real phones remains a staging check.
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const src = fs.readFileSync(path.resolve(__dirname, '../fresko_universe/fresko_universe/fresko_core/page/fresko_today/fresko_today.js'), 'utf8');
const sandbox = {frappe: {pages: {'fresko-today': {}}}, console};
vm.createContext(sandbox);
vm.runInContext(src + '\nthis.fresko_today = fresko_today;', sandbox);
const t = sandbox.fresko_today;

// One-tap actions carry the exact version the user saw and the right document key.
const item = {document_name: 'SALE-1', version: 7};
assert.deepStrictEqual(JSON.parse(JSON.stringify(t.one_tap_request({action: 'approve_sale', allowed: true}, item))),
    {method: 'fresko_universe.commercial.approve_sale', args: {expected_version: 7, sale_name: 'SALE-1'}, verb: 'Approve'});
assert.strictEqual(t.one_tap_request({action: 'verify_payment_allocation', allowed: true}, {document_name: 'PAL-1', version: 2}).args.allocation_name, 'PAL-1');
assert.strictEqual(t.one_tap_request({action: 'approve_alias', allowed: true}, {document_name: 'MAP-1', version: 1}).method, 'fresko_universe.commercial.approve_alias_mapping');
// Not allowed, unknown action, or no version: no one-tap button.
assert.strictEqual(t.one_tap_request({action: 'approve_sale', allowed: false}, item), null);
assert.strictEqual(t.one_tap_request({action: 'propose_rate', allowed: true}, item), null);
assert.strictEqual(t.one_tap_request({action: 'approve_sale', allowed: true}, {document_name: 'SALE-1', version: null}), null);

// Cards: actionable first, blocked reasons kept, server order otherwise preserved.
const cards = t.todo_cards({sections: [
    {title: 'Bank-Pending Receipts', items: [{human_title: 'Info', actions: []}]},
    {title: 'Commercial Approvals', items: [{human_title: 'Approve me', document_name: 'S2', version: 3,
        actions: [{action: 'approve_sale', label: 'Approve Sale', allowed: true}]}]},
    {title: 'Commercial Verifications', items: [{human_title: 'Blocked', document_name: 'S3', version: 1,
        actions: [{action: 'verify_sale', allowed: false, blocked_reason: 'You prepared this sale'}]}]},
]});
assert.deepStrictEqual(JSON.parse(JSON.stringify(cards.map(c => c.title))), ['Approve me', 'Info', 'Blocked']);
assert.strictEqual(cards[0].actions[0].request.verb, 'Approve');
assert.strictEqual(cards[2].actions[0].blocked_reason, 'You prepared this sale');
assert.strictEqual(t.todo_cards(null).length, 0);

// Amounts: exact Indian grouping from text, UNKNOWN never becomes zero.
assert.strictEqual(t.amount('18000.00', 'INR'), '\u20B9 18,000.00');
assert.strictEqual(t.amount('1234567.50', 'INR'), '\u20B9 12,34,567.50');
assert.strictEqual(t.amount('999', 'INR'), '\u20B9 999');
assert.strictEqual(t.amount('-2500.00', 'INR'), '-\u20B9 2,500.00');
assert.strictEqual(t.amount('0.10', 'USD'), 'USD 0.10');
assert.strictEqual(t.amount(null, 'INR'), 'UNKNOWN');
assert.strictEqual(t.amount('', 'INR'), 'UNKNOWN');
assert.strictEqual(t.amount('12345678901234567890.01', 'INR'), '\u20B9 1,23,45,67,89,01,23,45,67,890.01');

// Plain-language states and colour tones.
assert.strictEqual(t.state_label('CLEARED'), 'Cleared on slip - bank pending');
assert.strictEqual(t.state_label('SETTLED'), 'Settled - bank cleared');
assert.strictEqual(t.state_label('RATES_PENDING'), 'Rates pending');
assert.strictEqual(t.state_label('SOMETHING_NEW'), 'SOMETHING_NEW');
assert.strictEqual(t.state_tone('FULL_PENDING'), 'bad');
assert.strictEqual(t.state_tone(undefined), 'muted');

// Statement view splits containers and totals; NO_SALES is empty.
const view = t.statement_view({rows: [{row_type: 'CONTAINER', container: 'C1'}, {row_type: 'DEBTOR_GRAND_TOTAL', currency: 'INR'}], warnings: ['w']});
assert.strictEqual(view.containers.length, 1);
assert.strictEqual(view.totals.length, 1);
assert.strictEqual(view.empty, false);
assert.strictEqual(t.statement_view({rows: [{row_type: 'NO_SALES'}]}).empty, true);

// No raw HTML insertion anywhere in the page source (all text uses textContent).
assert.ok(!/innerHTML/.test(src), 'Today page must not use innerHTML');

// Debtor cycle line: steps done with their dates, open queries counted; nothing recorded is "not started".
assert.strictEqual(t.cycle_line(undefined), 'Cycle: not started');
assert.strictEqual(t.cycle_line({last: {}, open_queries: []}), 'Cycle: not started');
assert.strictEqual(t.cycle_line({last: {RATES_ASKED: '2026-09-21 09:00:00', SALE_SHEET_SHARED: '2026-09-23 18:00:00'},
    open_queries: [{query: 'Q1'}]}), 'Cycle: Rates asked 2026-09-21 \u00B7 Sale sheet shared 2026-09-23 \u00B7 1 open query');
// A query sends its kind and amount; a resolution names the query and the fix; nothing else leaks across steps.
const raised = t.cycle_request({step: 'QUERY_RAISED', query_kind: 'QUANTITY', query_amount: '1400.00', description: '1 box extra',
    resolves: 'X', resolution_reference: 'Y'}, 'C1', 'SNS', 'ev-1');
assert.deepStrictEqual(JSON.parse(JSON.stringify(raised)), {container: 'C1', customer: 'SNS', step: 'QUERY_RAISED', source_event_id: 'ev-1',
    description: '1 box extra', query_kind: 'QUANTITY', query_amount: '1400.00'});
const resolved = t.cycle_request({step: 'QUERY_RESOLVED', resolves: 'Q1', resolution_reference: 'SALE-9', query_kind: 'RATE'}, 'C1', 'SNS', 'ev-2');
assert.strictEqual(resolved.resolves, 'Q1');
assert.strictEqual('query_kind' in resolved, false);
assert.strictEqual('resolves' in t.cycle_request({step: 'PAYMENT_ASKED', resolves: 'Q1'}, 'C1', 'SNS', 'ev-3'), false);

console.log('PASS: Fresko Today page logic (one-tap versions, ordering, amounts, states, no innerHTML)');

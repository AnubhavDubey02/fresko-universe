# Money reconciliation runtime

## Scope and operating boundary

The money ledger is an internal, evidence-backed operational record for
Collections, Payment Allocations, Receivable Adjustments, and Adjustment
Applications. Its calculations use decimal text and preserve unknown values;
it does not execute or post bank payments, create ERPNext accounting/GL
entries, decide statutory or CA treatment, ingest provider feeds, or publish
supplier statements. The shadow workflow does not replace the operational
source of truth. Supplier portal work remains out of scope.

Only Fresko Accounts and Fresko Approver can read the internal money ledger.
Supplier roles are denied even when combined with an internal role. Accounts
prepares and verifies; the preparer cannot verify their own record. Fresko
Approver approves, rejects, and reverses, and must differ from both preparer
and verifier. A salesperson alone cannot access the pooled money records.
Desk permissions are backed by server-side permission hooks and service guards.
Direct document writes, deletes, and renames are rejected; approved operations
run through controlled methods with versioned audit history.

## Runtime API

The whitelisted read methods in `fresko_universe.money` are:

- `get_collection_position(name, as_of=None)`
- `get_sale_receivable(sale, as_of=None)`
- `get_container_receivable(container, as_of=None)`
- `get_customer_receivable(customer, company, as_of=None)`
- `get_unallocated_collections(company, as_of=None)`
- `get_bank_pending_collections(company, as_of=None)`
- `get_open_money_exceptions(company)`

These return deterministic projections at the requested site-local cutoff.
Amounts are decimal strings, grouped by currency; incomplete pricing and
unknown amounts remain explicitly unknown. Projections are views of captured
and approved records, not evidence that a receipt is independently cleared or
that a customer settlement is final. One `as_of` cutoff is used for effective
and recorded time; projections identify captured-subset coverage and must not
be presented as a complete historical balance.
`get_open_money_exceptions` is a current-state list of open money exceptions;
exception status history is not projected as of a past cutoff.

The whitelisted write workflow in `fresko_universe.money` is:

1. Accounts calls `create_collection`, then `submit_collection`.
2. A different Accounts user calls `verify_collection`.
3. A different Fresko Approver calls `approve_collection` or `reject_collection`.
4. Accounts may propose allocations or receivable adjustments/applications;
   Accounts verifies them and a distinct Approver approves or rejects them.
5. An Approver may reverse an approved record with a reason and supporting
   Evidence. Corrections create superseding records and preserve prior source
   values and decisions.

Mutations use `expected_version` where the method accepts it. Reusing an
idempotency key with the same canonical source payload returns the prior
record; reusing it with different content is rejected. Collection transaction
identity and allocation/application capacity are checked under database locks.
Allocations cannot exceed a cleared eligible receipt, a sale's approved gross
commercial value, or an adjustment's remaining capacity. Future-effective
receipts are not available for allocation before their effective time.
Container parking consumes receipt capacity without reducing any sale or
customer receivable; there is no implicit FIFO or proportional split. An
approved non-cash receivable adjustment requires a classified adjustment, an
explicit debt-discharge agreement reference, and supporting Evidence. Applying
it creates no cash and does not imply bank clearance.

## Receipt and source evidence policy

Keep source statements, interpretations, operational receipt classification,
bank clearance, and allocation separate. Bind a source record to its supporting
Fresko Evidence. The service stores an evidence snapshot, including available
file identity and byte hash, with the source record and each decision that cites
Evidence. A shared URL is resolved to the unique File attached to that Evidence's
`file` field, then a unique parent attachment or lone legacy URL record. Multiple
candidates at the same specificity are rejected. Referenced money evidence files cannot be modified or deleted through
the application. A snapshot establishes what the application observed; it does
not independently establish completeness or bank truth.

The recorded owner decisions constrain treatment of the referenced cases:

- INR 101 is a labour payment/outflow, not a customer receipt. Exclude it from
  customer collections, allocations, receivables, and cleared-customer-cash
  totals. Expense account, payee, tax, and bank treatment remain evidence and
  Accounts/CA decisions.
- The owner-stated INR 350,000 receipt remains
  `PENDING_EVIDENCE_BINDING` until exact bank Evidence is attached. Operational
  `received`, bank `Cleared`, and customer/container allocation are distinct
  states. Do not backdate the later receipt assertion into the earlier pending
  view.
- The possible 92-at-INR-700 handwritten-photo context remains pending until
  the exact photo is linked and the rate approved. INR 64,400 arithmetic does
  not prove a sale or payment.

Bank receipt / RTGS evidence can support a `RECEIVED` operational
classification, but `BANK_CLEARED` remains a separate approved state requiring
bank account, reference, amount, and bound source Evidence. A pending bank
receipt may be captured and an allocation proposed for review, but it cannot be
approved or consume funds until eligible. A cash declaration can be received
and approved for allocation without a bank deposit; a slip is optional
supporting Evidence. A later bank deposit for cash is movement evidence, not a
second receipt or a conversion of the original channel. Unknown amounts or
directions, outflows, and internal transfers never become customer receipts.

Collection correction uses `supersede_collection` with a new source event,
reason, source Evidence, and explicit changed values. The accepted record stays
active until the successor is approved; then compensation/reversal and
transaction-identity transfer are atomic. A pending or contradictory source
proposal cannot silently rewrite accepted receipt truth. Payment allocation
reversal releases allocation capacity; it is not a refund or outgoing ERP
posting.

These cases are policy boundaries, not seeded ledger facts. Do not put original
bank references, customer-identifying data, source messages, workbook rows, or
source photos in Git. Keep any authorized raw source in its controlled Evidence
store; repository examples and migration sentinels must be synthetic and
non-resolving. Preserve raw source values in immutable payloads; normalized
keys are for matching and idempotency, not replacements for source identity.

## Migration proof boundary

The registered proof `money_reconciliation_ledger` is defined in
`scripts/prove_money_upgrade.py`. Its exact merged-commercial baseline is
`b140b800b021c4317931e37a723a140740b2fc4c`. The baseline proof reuses existing
synthetic Phase 1 fixtures without adding rows to the legacy Deal or Container
fixtures. The current-main seed uses synthetic source/history sentinels and
captures selected commercial and physical source columns before migration.
The first and second migrate stages require zero new rows in all four money
DocTypes and preserve the captured legacy values. These sentinels test schema
preservation only; they are not financial acceptance, receipt evidence, or
operating records. The proof's existence and offline validation do not establish
a successful pinned Bench upgrade; that requires the migration harness to run
against the declared exact baseline and candidate.

## Authority

Business classifications and supplier boundary follow
`docs/CANONICAL_BUSINESS_DECISIONS_2026-10-02.md` and `docs/DECISIONS.md`.
This runtime guide describes the implemented internal slice and does not
authorize live ingestion, bank integration, payment execution, accounting
posting, or supplier publication.

## 2026-12-08 provisional slip allocation (owner decision)

This supersedes only the "final allocation requires bank clearance" eligibility rule.
See `docs/DECISIONS.md` 2026-12-08.

- `_collection_eligible` accepts a BANK receipt whose `bank_state` is `BANK_CLEARED` or
  `AUTHORIZATION_INPROCESS`. Both still need `receipt_state=RECEIVED`, a bank account,
  a bank reference and bound source evidence. `NONE`, `PENDING` and `UNKNOWN` remain
  ineligible, and they still fail with `BANK_PENDING_INELIGIBLE`.
- A slip allocation is provisional. The collection still reports `is_bank_pending`,
  never `is_bank_cleared`, and its `BANK_PENDING` Exception stays Open until the bank
  clears it. The container close gate therefore keeps treating it as unsettled.
- The receivables report labels sale lines funded by a slip
  `SLIP_ALLOCATED_BANK_PENDING` and shows their applied and outstanding amounts.
  `COMPANY_BANK_PENDING_UNATTRIBUTED` rows show only the unallocated remainder; a
  fully allocated slip is not listed again. An unknown amount stays unknown.
- A failed slip must reverse its provisional allocation through the existing
  reviewed `reverse_payment_allocation` path. Nothing is cleared, settled or reversed
  automatically.
## Debtor container statement (`debtor_statement` report)

A read-only report on `reporting_engine.execute_report`, also exported as CSV. It
reproduces the owner's per-container SNS statement from canonical Money reads only:
`get_container_receivable` and `get_collection_position`. It does no independent
arithmetic beyond summing those projections per debtor and currency.

- `SALE` rows show `debtor`, gross, rate-pending lines, `slip_allocated_amount`
  (AUTHORIZATION_INPROCESS, bank pending), `bank_settled_amount`,
  `cash_received_amount`, non-cash adjustments, outstanding and `statement_state`.
- `DEBTOR_TOTAL` rows sum the Sales of one debtor in the container. For SNS
  selling-agent Sales the debtor is SNS.
- `statement_state` values:
  - `RATES_PENDING`: amounts are UNKNOWN, never zero.
  - `FULL_PENDING`: nothing applied yet.
  - `BALANCE_DUE`: partly paid.
  - `CLEARED`: fully covered with at least one bank-pending slip.
  - `SETTLED`: fully bank-cleared or cash-declared.
  - Fail-closed states: `DEBTOR_UNKNOWN`, `SALE_NOT_APPROVED` and
    `REVIEW_LEDGER_INCONSISTENT`. The last covers an unclassified receipt, a
    non-InProcess pending receipt, or an allocation sum that disagrees with the
    canonical applied amount; its outstanding is UNKNOWN.
- Container-unapplied receipts are listed separately and reduce no debtor balance.
- Receipts are attributed only through approved allocations. No amount or date
  matching is inferred.
## Payment queue allocation proposal (owner decisions 2026-12-08, updated 2026-12-10)

- `plan_oldest_first_allocation(collection, priority=None)` is read-only and open to
  Accounts or Approver. `propose_oldest_first_allocation(collection, evidence,
  source_event_id, priority=None)` is for an Accounts maker. The names are kept for
  compatibility; the order is the payment queue below.
- The Collection must be APPROVED, eligible (bank-cleared, a complete InProcess slip
  or a cash declaration) and attributed by review to a debtor (`customer`).
  Otherwise the call fails with `BANK_PENDING_INELIGIBLE` or `DEBTOR_UNATTRIBUTED`.
- The available amount is the receipt amount minus approved and still-open
  allocations of that receipt.
- A Container joins the queue when its rates are final: every open Sale to this
  debtor (not rejected, superseded or cancelled) is APPROVED with a known
  receivable. The queue is ordered by the time the Container's last Sale was
  approved (`rates_final_at`), then arrival date, then Container name. This matches
  how SNS pays: a container priced earlier is paid earlier, even if it arrived later.
- Containers still waiting for rates are listed in `awaiting_rates` with
  `RATES_NOT_FINAL` and receive nothing. They never block containers behind them.
- `priority` is an optional list of Container names, or the same list as JSON text.
  These Containers move to the front in that order, and the rest keep queue order.
  Only queued Containers can be moved (`PRIORITY_NOT_IN_QUEUE`), and duplicates are
  refused. The result reports `order_basis` (`RATES_FINAL` or
  `MANUAL_PRIORITY_THEN_RATES_FINAL`) and the numbered `queue` with `moved_up` flags.
- Within a Container, Sales are paid in sale-time order. Each Sale takes up to its
  outstanding less open allocations. The surplus carries forward, and any remainder
  stays unallocated.
- The proposal creates DRAFT Payment Allocations submitted for review. A different
  verifier and approver must still approve each one, and the collection and sale
  caps apply at approval.
- Redelivery under the same `source_event_id` replays the existing allocations.
- The Money page's "Split Receipt" button previews the queue. A row's "Move up"
  re-plans with the shown order as `priority`, and "Send split for checking" creates
  the allocations. MCP `preview_payment_split` / `draft_payment_split` accept
  `priority`.

## Debtor master statement (`execute_debtor_master`, `export_debtor_master_csv`)

This is a read-only statement for one debtor, for example SNS, across every
Container the user may read. It is the cross-container version of
`debtor_statement`.

- There is one `CONTAINER` row per Container, oldest `arrival_date` first, with
  undated Containers last. Each row is exactly that Container's canonical
  `DEBTOR_TOTAL`.
- `DEBTOR_GRAND_TOTAL` per currency only sums those rows. Any unknown Container
  amount makes the matching grand-total amount UNKNOWN, never zero. The state uses
  the same vocabulary: `RATES_PENDING`, `FULL_PENDING`, `BALANCE_DUE`, `CLEARED`
  (covered on slips), `SETTLED`.
- The same principal, unique-Company and Container permission checks apply.
  Unreadable Containers are omitted, never estimated. At most 300 Containers per
  Company are read; beyond that the request fails closed.
- The CSV export is recomputed server-side with the same formula-injection guard.
## Sale sheet (`sale_sheet` report, owner workflow 2026-12-09)

This is the per-container sheet Fresko shares with a debtor, for example SNS, to
agree rates and quantities before asking for payment. It reads only
`commercial.get_container_reconciliation`, the same source as the `sales` report.

- `SALE_LINE` rows show the debtor, sales channel, end buyer, lot, count/size,
  quantity, rate, amount and state. Lines are grouped by debtor, so an SNS agent
  share and a direct bill (for example to another buyer) stay separate.
- A line counts only when its Sale is APPROVED and the rate is FINAL. Otherwise its
  state is one of:
  - `RATES_PENDING` or `NOT_APPROVED`;
  - `REVIEW_AMOUNT_MISMATCH`: the amount does not equal quantity × rate to the
    paisa;
  - `DEBTOR_UNKNOWN`.

  Any such line makes its `DEBTOR_SUBTOTAL` and `CONTAINER_TOTAL` amounts UNKNOWN,
  never zero. Quantities still add up when they are known.
- Superseded, rejected and cancelled Sales are left out. A discrepancy the debtor
  flags is fixed by a superseding Sale correction, and the sheet is then reissued.
- Subtotal rows show the average rate (amount ÷ quantity) only when both are known
  in a single unit.
- The PDF shows a shorter column set (`pdf_columns`) with no internal record
  identifiers. The screen and CSV keep the full columns and source references.
## Payment sheet (`execute_payment_sheet`, owner workflow 2026-12-09)

This is the numbered receipt register for one debtor, the app version of the SNS
master waterfall. It is read-only and uses the same principal and unique-Company
checks as the other reports.

- `RECEIPT` rows come from INFLOW Collections attributed to the debtor. They are
  numbered by `effective_at`, then name, and show:
  - mode (channel / rail), reference, payer and amount;
  - bank state: `BANK_CLEARED`, `SLIP_BANK_PENDING`, `CASH_DECLARED` or
    `NOT_YET_ELIGIBLE`;
  - `allocated_to`: the approved Payment Allocations at the cutoff as
    `container number: amount`, plus any unallocated remainder.
- A receipt awaiting approval is listed as `AWAITING_APPROVAL` and is not counted in
  any total. Superseded or reversed receipts, and receipts dated after the cutoff,
  are left out.
- `SETOFF` rows are the debtor's approved Receivable Adjustments, for example
  `CUSTOMER_PAID_EXPENSE_SETOFF` when the debtor paid a clearing agent in cash on
  Fresko's behalf, with applied and unapplied amounts.
- `RECEIPTS_TOTAL`, `SETOFFS_TOTAL` and `PAYMENTS_GRAND_TOTAL` give the control
  summary. A receipt with an unknown amount makes the totals UNKNOWN, never zero.
- A split to a Container the user may not read is shown as `NOT_VISIBLE`, never
  named. CSV and PDF exports are recomputed server-side. The Today page's statement
  tab has a "Download payment sheet PDF" button, and MCP has a read-only
  `payment_sheet` tool.
## Container expenses and the Expense sheet (owner workflow 2026-12-10)

`Fresko Container Expense` records one bill against one Container. It follows the
Money ledger rules: service-only writes, an immutable source payload, append-only
decision history, maker → verifier → approver by three different people, and no
delete or rename. Corrections are made by a superseding expense or a reversal.

- Fields: category (`CUSTOMS_DUTY`, `CLEARING_AGENT`, `FREIGHT`, `COLD_STORAGE`,
  `TRANSPORT`, `LABOUR`, `COMMISSION`, `OTHER`), paid to, amount, bill date,
  bill number, notes, and the bill as required Evidence of the same Container.
- `paid_by` is `FRESKO` or `DEBTOR_ON_BEHALF`. A debtor-paid expense, for example
  SNS paying the CHA in cash, must name the paying Customer and its
  `CUSTOMER_PAID_EXPENSE_SETOFF` Receivable Adjustment (same Company, Customer and
  currency). It can be approved only while that set-off is APPROVED, and all
  approved expenses on one set-off cannot exceed its amount
  (`SETOFF_CAP_EXCEEDED`). The set-off reduces what the debtor owes, and the
  expense records what it paid for.
- `money.get_container_expenses(container, as_of)` returns each expense as
  recorded at the cutoff.
- The `expense_sheet` container report lists `EXPENSE_LINE` rows by category,
  then `CATEGORY_TOTAL`, `PAID_BY_TOTAL` and `EXPENSES_TOTAL`. Only APPROVED
  expenses count. A pending one is listed as `AWAITING_APPROVAL` and makes its
  totals UNKNOWN, never zero. A debtor-paid bill whose set-off is no longer
  approved is flagged `SETOFF_NOT_ACTIVE`. A container with no expenses shows
  `NO_EXPENSES_RECORDED` with no amount, because no record is not zero cost.
- The Money page has an "Add Expense" button and a Container Expenses list with the
  usual Submit / Verify / Approve / Reject / Reverse actions. The Reports page,
  CSV, PDF and the MCP `container_report` tool include the Expense sheet.
## Debtor cycle (`fresko_universe.cycle`, owner workflow 2026-12-10)

The owner's monthly cycle with a debtor such as SNS has these steps: ask for
rates, share the sale sheet, ask for payment, and handle any query the debtor
raises (for example "1 box payment extra" or "short"). Each step is logged as a
`Fresko Debtor Cycle Event` for one Container and debtor.

- Steps: `RATES_ASKED`, `SALE_SHEET_SHARED`, `PAYMENT_ASKED`, `QUERY_RAISED` and
  `QUERY_RESOLVED`. Events are append-only and service-only: no edit, delete or
  rename. A redelivered `source_event_id` replays; a different payload under the
  same id is `IDEMPOTENCY_PAYLOAD_CONFLICT`.
- A query needs what it is about (`QUANTITY`, `RATE`, `PAYMENT`, `EXPENSE`,
  `OTHER`) and a description, with an optional amount. A resolution names the
  query and how it was fixed. Each query resolves only once (`resolved_query_key`).
- The log changes no balance. The fix itself is made in the ledger, for example a
  superseding Sale, a set-off or a reallocation. The resolution records which one.
- `get_container_cycle(container)` and `get_debtor_cycle(customer)` are read-only.
  They return each debtor's last date per step, a `stage`, and the open and
  resolved queries. Containers the user may not read are left out.
- On the Today page's statement, each container card shows the cycle line (for
  example "Rates asked 2026-09-21 · Sale sheet shared 2026-09-23 · 1 open query")
  and an "Update cycle" button. MCP has a read-only `debtor_cycle` tool.
- Access: Accounts and Approver only. Salespeople and supplier roles are denied.
## Branded PDF exports (`report_pdf`)

- `report_pdf.export_report_pdf(report, container, as_of)` and
  `report_pdf.export_debtor_master_pdf(debtor, as_of)` re-run the authorized report
  server-side and render it with Frappe's PDF engine: A4 landscape, page numbers.
- Every PDF carries the Fresko Universal logo in the header and as a faint
  watermark. The logo is read from
  `fresko_universe/public/images/fresko-universal-logo.png`; until that owner-supplied
  file exists, the original `fresko-logo.svg` mark is used.
- Report text is HTML-escaped, UNKNOWN is printed as UNKNOWN, and total rows are
  highlighted. The Reports page has a "Download PDF" button next to "Download CSV".

## Today page (`/app/fresko-today`, phone-first)

This is the daily screen for every Fresko operator role. After sign-in, operators
land on it (`default_route`); their previous primary page is kept as `desk_route`.
It is also the first tab of the mobile bottom bar.

- **To do**: the existing role-aware `get_operator_action_feed`, as large cards.
  Items you can act on come first; blocked items show the server's reason. Simple
  checker steps (verify or approve a Sale, receipt, payment allocation or buyer
  mapping) are one tap after a confirmation. The tap sends the version the user saw,
  so stale or out-of-role actions are refused by the server. Every other action
  opens the full workspace.
- **SNS statement** (Accounts and Approvers): pick who owes us. The page shows the
  cross-container total, one card per Container (oldest first) with a plain-language
  colour-coded state and figures, and a **Download PDF** button for the branded PDF.
  UNKNOWN is never shown as zero.
- **Reports**: links to the container reports, the full workspace and the money desk.
- No new server logic or permissions: it reads only existing whitelisted endpoints.
  All text is set with `textContent`; the page contains no `innerHTML`.
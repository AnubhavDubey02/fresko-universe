"""Fresko authenticated, read-only, company-scoped operational reports.

Physical: posted Outward and reversal source rows from canonical physical_snapshot.
Commercial/Money: canonical read projections only. No financial re-estimation.
All reads fail closed and never post, approve, change or persist business data.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from io import StringIO

import frappe

REPORTS = frozenset({'container_stock', 'sales', 'receivables', 'debtor_statement', 'sale_sheet'})
READ_ROLES = frozenset({'Fresko Accounts', 'Fresko Approver', 'System Manager'})
MAX_ROWS = 1200
MAX_EXPORT_BYTES = 500_000
COLUMNS = {
    'container_stock': (
        'row_type', 'company', 'container', 'container_no', 'lot', 'uom',
        'opening_qty', 'operating_inward_qty', 'posted_outward_qty', 'remaining_qty',
        'state', 'source_references', 'as_of',
    ),
    'sales': (
        'row_type', 'company', 'container', 'sale', 'line_key', 'customer',
        'status', 'lot', 'uom', 'approved_qty', 'allocated_qty',
        'final_amount', 'currency', 'state', 'source_references', 'as_of',
    ),
    'receivables': (
        'row_type', 'company', 'container', 'sale', 'customer', 'currency',
        'gross_amount', 'applied_collections', 'noncash_adjustments',
        'outstanding_amount', 'receipt_amount', 'bank_state', 'state', 'source_references', 'as_of',
    ),
    'debtor_statement': (
        'row_type', 'company', 'container', 'debtor', 'sale', 'currency',
        'gross_amount', 'rates_pending_lines', 'slip_allocated_amount', 'bank_settled_amount',
        'cash_received_amount', 'noncash_adjustments', 'outstanding_amount',
        'statement_state', 'source_references', 'as_of',
    ),
    'sale_sheet': (
        'row_type', 'company', 'container', 'debtor', 'sales_channel', 'end_buyer', 'sale', 'line_key',
        'lot', 'count_size', 'uom', 'qty', 'rate', 'amount', 'currency', 'state', 'source_references', 'as_of',
    ),
}
# The shareable Sale Sheet PDF leaves out internal identifiers.
PDF_COLUMNS = {
    'sale_sheet': ('row_type', 'debtor', 'end_buyer', 'lot', 'count_size', 'qty', 'uom', 'rate', 'amount', 'state'),
}


def _deny():
    # Same text for missing and foreign targets; no record metadata leakage.
    frappe.throw('Report access unavailable', frappe.PermissionError)


def _bad():
    frappe.throw('Invalid report request', frappe.ValidationError)


def _principal():
    """Fresh session, role and *unique* company permission (same tenant policy as Group1B).

    Company or roles are NEVER taken from caller arguments or document text.
    """
    user = getattr(getattr(frappe, 'session', None), 'user', None)
    if not isinstance(user, str) or not user or user == 'Guest':
        _deny()
    enabled = frappe.db.sql('SELECT enabled FROM `tabUser` WHERE name=%s', (user,))
    if not enabled or not enabled[0][0]:
        _deny()
    roles = {r[0] for r in frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parent=%s AND parenttype='User'", (user,))}
    if any('supplier' in r.casefold() for r in roles) or not roles.intersection(READ_ROLES):
        _deny()
    grants = frappe.db.sql(
        "SELECT for_value, applicable_for FROM `tabUser Permission` "
        "WHERE user=%s AND allow='Company'", (user,), as_dict=True)
    values = {g.for_value for g in grants}
    if len(values) != 1 or any(g.applicable_for for g in grants):
        _deny()
    company = next(iter(values))
    if not company or not frappe.has_permission('Company', doc=company, ptype='read', user=user):
        _deny()
    return user, company


def _container(name, user, company):
    if type(name) is not str or not name.strip() or len(name) > 140:
        _bad()
    try:
        doc = frappe.get_doc('Fresko Container', name)
    except frappe.DoesNotExistError:
        frappe.clear_last_message()
        _deny()
    if doc.company != company or not frappe.has_permission('Fresko Container', doc=doc, ptype='read', user=user):
        _deny()
    return doc


def _cutoff(value):
    if value is None:
        return None
    if type(value) is not str or not value.strip():
        _bad()
    s = value.strip()
    try:
        if len(s) == 10:
            date = datetime.strptime(s, '%Y-%m-%d')
            return datetime.combine(date.date(), time(23, 59, 59))
        for form in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S'):
            try:
                return datetime.strptime(s, form)
            except ValueError:
                pass
    except ValueError:
        pass
    _bad()


def _number(value, field='quantity'):
    if value is None or isinstance(value, bool):
        raise ValueError(f'{field} missing')
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f'{field} is invalid') from None
    if not value.is_finite():
        raise ValueError(f'{field} is invalid')
    return value


def _display(value):
    return format(value, 'f') if isinstance(value, Decimal) else value


def _row(**kw):
    return {k: _display(v) for k, v in kw.items()}


def _stock(doc, company, cutoff):
    from fresko_universe.fresko_core.physical import physical_snapshot
    from fresko_universe.fresko_core.services.quantity_assertion_service import quantity_reconciliation_projection
    # Canonical operating-inward assertion must agree with lot metadata.
    quantity = quantity_reconciliation_projection(doc.name)
    snapshot = physical_snapshot(doc.name)  # Existing canonical posted-physical reader.
    movements = snapshot['movements']
    lines = snapshot['line_provenance']
    if len(movements) + len(lines) > MAX_ROWS:
        _bad()  # Never silently truncate a financial/stock report.
    references = {}
    unknown = False
    for m in movements:
        if m.movement_type not in ('OUTWARD', 'REVERSAL'):
            unknown = True
        if cutoff is not None:
            if not m.posted_at or not m.movement_at:
                unknown = True
                continue
            try:
                if datetime.fromisoformat(str(m.posted_at)) > cutoff or datetime.fromisoformat(str(m.movement_at)) > cutoff:
                    continue
            except ValueError:
                unknown = True
                continue
        references[m.name] = m
    valid_names = {m.name for m in movements}
    seen = {name: 0 for name in references}
    if len(valid_names) != len(movements):
        unknown = True
    lot_rows = {}
    for lot in doc.lots:
        if not lot.lot_no or lot.lot_no in lot_rows or str(lot.uom) != str(doc.uom):
            unknown = True
            continue
        lot_rows[lot.lot_no] = {'inward': lot.inward_qty, 'net': Decimal(0), 'refs': []}
    unmapped = {'inward': None, 'net': Decimal(0), 'refs': []}
    for line in lines:
        if line.outward not in valid_names:
            unknown = True
            continue
        m = references.get(line.outward)
        if m is None:
            continue
        seen[line.outward] += 1
        try:
            q = _number(line.qty)
        except ValueError:
            unknown = True
            continue
        if q < 0 or line.uom != doc.uom:
            unknown = True
            continue
        dest = lot_rows.get(line.lot_no) if line.lot_no else unmapped
        if dest is None:
            unknown = True
            continue
        dest['net'] += (-q if m.movement_type == 'REVERSAL' else q)
        if m.source_evidence:
            dest['refs'].append(str(m.source_evidence))
        dest['refs'].append(str(m.name))
    if any(count == 0 for count in seen.values()):
        unknown = True
    current = cutoff is None
    try:
        if quantity.get('operating_quantity') is None or quantity.get('uom') != doc.uom:
            operating = None
            unknown = True
        else:
            operating = _number(quantity['operating_quantity'])
        all_lots = sum((_number(r['inward']) for r in lot_rows.values()), Decimal(0))
        if operating is None or operating < 0 or all_lots != operating:
            unknown = True
    except ValueError:
        unknown = True
        operating = None
    total_out = sum((r['net'] for r in lot_rows.values()), Decimal(0)) + unmapped['net']
    if total_out < 0 or (operating is not None and total_out > operating):
        unknown = True
    as_of = cutoff.isoformat(sep=' ') if cutoff else 'LIVE'
    rows = []
    for lot, info in sorted(lot_rows.items()):
        inward = _number(info['inward']) if current and not unknown else None
        remaining = inward - info['net'] if inward is not None else None
        rows.append(_row(row_type='LOT', company=company, container=doc.name, container_no=doc.container_no,
                         lot=lot, uom=doc.uom, opening_qty=None, operating_inward_qty=inward,
                         posted_outward_qty=info['net'] if not unknown else None, remaining_qty=remaining,
                         state=('PROVISIONAL_LEGACY' if quantity.get('operating_basis') == 'LEGACY_UNVERIFIED' else 'KNOWN') if remaining is not None and remaining >= 0 else 'UNKNOWN',
                         source_references='; '.join(sorted(set(info['refs']))), as_of=as_of))
    if unmapped['net'] or unmapped['refs']:
        rows.append(_row(row_type='UNMAPPED_OUTWARD',company=company, container=doc.name,
                         container_no=doc.container_no, lot=None, uom=doc.uom, opening_qty=None,
                         operating_inward_qty=None, posted_outward_qty=unmapped['net'] if not unknown else None,
                         remaining_qty=None, state='UNMAPPED', source_references='; '.join(sorted(set(unmapped['refs']))),as_of=as_of))
    total_in = operating if current and not unknown else None
    total_remaining = total_in - total_out if total_in is not None else None
    qty_reference = quantity.get('operating_assertion')
    rows.append(_row(row_type='TOTAL', company=company, container=doc.name,container_no=doc.container_no,
                     lot=None,uom=doc.uom,opening_qty=None,operating_inward_qty=total_in,
                     posted_outward_qty=total_out if not unknown else None,remaining_qty=total_remaining,
                     state=('PROVISIONAL_LEGACY' if quantity.get('operating_basis') == 'LEGACY_UNVERIFIED' else 'KNOWN') if total_remaining is not None else 'UNKNOWN',
                     source_references=qty_reference,as_of=as_of))
    warnings = ['Opening inventory UNKNOWN: no independently proven opening ledger snapshot.']
    if quantity.get('operating_basis') == 'LEGACY_UNVERIFIED':
        warnings.append('Operating inward uses LEGACY_UNVERIFIED Container compatibility fallback, not a separately verified source assertion.')
    if quantity.get('reconciliation_status') == 'OPEN_VARIANCE':
        warnings.append('Declared shipping versus operating inward has an OPEN_VARIANCE; values are not interchangeable.')
    if quantity.get('reconciliation_status') == 'UNRESOLVED':
        warnings.append('Quantity assertion reconciliation UNRESOLVED; operating inward and remaining are UNKNOWN.')
    if not current:
        warnings.append('Historical inward/remaining UNKNOWN: mutable Container inward is not an as-of assertion.')
    if unknown:
        warnings.append('Integrity issue in inward/lot/movement records: affected totals UNKNOWN.')
    if unmapped['net']:
        warnings.append('Unmapped physical Outward exists: lot assignment requires review.')
    return rows, warnings


def _sales(doc, company, cutoff):
    from fresko_universe import commercial
    # Canonical sale lines carry the linked child identity, not a lot_no field.
    # Resolve it only within the container already authorized for this request.
    lot_names = {row.name: row.lot_no for row in doc.lots if getattr(row, 'name', None)}
    view = commercial.get_container_reconciliation(doc.name, cutoff.isoformat(sep=' ') if cutoff else None)
    if view.get('view_scope') != 'INTERNAL' or view.get('container') != doc.name:
        _deny()
    as_of = view['as_of']
    rows, warnings = [], []
    for sale in view['sales']:
        if sale.get('company') != company or sale.get('container') != doc.name:
            _deny()
        status = sale.get('status')
        for line in sale.get('lines') or []:
            qty = None
            if status == 'APPROVED' and line.get('qty_state') == 'KNOWN':
                qty = _display(_number(line['qty']))
            rate_final = status == 'APPROVED' and line.get('price_state') == 'FINAL' and bool(sale.get('currency'))
            amount = _display(_number(line['amount'], 'sale amount')) if rate_final and line.get('amount') is not None else None
            rows.append(_row(row_type='SALE_LINE', company=company, container=doc.name, sale=sale['name'],
                             line_key=line.get('line_key'), customer=sale.get('customer'), status=status,
                             lot=lot_names.get(line.get('container_lot')) if line.get('lot_state') == 'KNOWN' else None,
                             uom=line.get('uom'),approved_qty=qty,
                             allocated_qty=_display(_number(line['allocated_qty'])) if qty is not None and line.get('allocated_qty') is not None else None,
                             final_amount=amount,currency=sale.get('currency'),
                             state='FINAL' if amount is not None and qty is not None and sale.get('customer') else 'PENDING / UNKNOWN',
                             source_references=sale.get('source_evidence'),as_of=as_of))
    if len(rows) > MAX_ROWS:
        _bad()
    if view.get('unknown_quantity_count') or view.get('unresolved_buyer_count') or view.get('pending_sale_count'):
        warnings.append('Some sales, quantities, rates or buyer mappings remain PENDING/UNKNOWN.')
    warnings.append('Only APPROVED sale lines with FINAL rates count as final commercial values; physical Outward is separate.')
    return rows, warnings


_SHEET_CLOSED = {'SUPERSEDED', 'REJECTED', 'CANCELLED'}


def _sale_sheet(doc, company, cutoff):
    """Container sale sheet to share with a debtor (for example SNS): lot/count, qty, rate, amount.

    Lines are grouped by debtor so an agent share and direct bills stay separate.
    A line counts only when its Sale is APPROVED with a FINAL rate; anything else
    makes the debtor subtotal UNKNOWN, never zero. Amounts are not re-priced.
    """
    from fresko_universe import commercial
    lots = {row.name: row for row in doc.lots if getattr(row, 'name', None)}
    view = commercial.get_container_reconciliation(doc.name, cutoff.isoformat(sep=' ') if cutoff else None)
    if view.get('view_scope') != 'INTERNAL' or view.get('container') != doc.name:
        _deny()
    as_of = view['as_of']
    groups, warnings = {}, []
    for sale in view['sales']:
        if sale.get('company') != company or sale.get('container') != doc.name:
            _deny()
        status = sale.get('status')
        if status in _SHEET_CLOSED:
            continue
        debtor, currency = sale.get('customer') or 'UNKNOWN', sale.get('currency')
        group = groups.setdefault((debtor, currency), {'lines': [], 'unknown': False, 'qty': {}, 'amount': Decimal('0'),
                                                       'states': set(), 'sales': set()})
        group['sales'].add(str(sale['name']))
        for line in sale.get('lines') or []:
            lot = lots.get(line.get('container_lot')) if line.get('lot_state') == 'KNOWN' else None
            qty = rate = amount = None
            state = 'FINAL'
            try:
                if line.get('qty_state') == 'KNOWN' and line.get('qty') is not None:
                    qty = _number(line['qty'])
                if status != 'APPROVED':
                    state = 'NOT_APPROVED'
                elif line.get('price_state') != 'FINAL' or line.get('amount') is None or line.get('rate') is None:
                    state = 'RATES_PENDING'
                else:
                    rate, amount = _number(line['rate'], 'rate'), _number(line['amount'], 'sale amount')
                    if qty is None or (qty * rate).quantize(Decimal('0.01')) != amount.quantize(Decimal('0.01')):
                        state, amount = 'REVIEW_AMOUNT_MISMATCH', None
            except ValueError:
                state, qty, rate, amount = 'REVIEW_INVALID_VALUE', None, None, None
            if debtor == 'UNKNOWN' and state == 'FINAL':
                state = 'DEBTOR_UNKNOWN'
            group['states'].add(state)
            if state != 'FINAL':
                group['unknown'] = True
            else:
                group['amount'] += amount
            uom = line.get('uom')
            if qty is None:
                group['qty'][uom] = None
            elif group['qty'].get(uom, Decimal('0')) is not None:
                group['qty'][uom] = group['qty'].get(uom, Decimal('0')) + qty
            group['lines'].append(_row(
                row_type='SALE_LINE', company=company, container=doc.name, debtor=debtor,
                sales_channel=sale.get('sales_channel') or None, end_buyer=sale.get('end_buyer') or None,
                sale=sale['name'], line_key=line.get('line_key'), lot=lot.lot_no if lot else None,
                count_size=getattr(lot, 'count_size', None) if lot else None, uom=uom, qty=qty,
                rate=rate if state == 'FINAL' else None, amount=_money(amount) if state == 'FINAL' else None,
                currency=currency, state=state, source_references=sale.get('source_evidence'), as_of=as_of))
    rows, totals = [], {}
    for (debtor, currency), group in sorted(groups.items(), key=lambda g: (g[0][0] == 'UNKNOWN', str(g[0][0]), str(g[0][1]))):
        group['lines'].sort(key=lambda r: (str(r['lot'] or ''), -Decimal(r['rate']) if r['rate'] is not None else Decimal('0'),
                                           str(r['sale']), str(r['line_key'])))
        rows.extend(group['lines'])
        rows.append(_sheet_total('DEBTOR_SUBTOTAL', company, doc.name, debtor, currency, group, as_of,
                                 '; '.join(sorted(group['sales']))))
        total = totals.setdefault(currency, {'unknown': False, 'qty': {}, 'amount': Decimal('0'), 'states': set()})
        total['unknown'] |= group['unknown']
        total['amount'] += group['amount']
        total['states'] |= group['states']
        for uom, qty in group['qty'].items():
            prior = total['qty'].get(uom, Decimal('0'))
            total['qty'][uom] = None if qty is None or prior is None else prior + qty
    for currency, total in sorted(totals.items(), key=lambda t: str(t[0])):
        rows.append(_sheet_total('CONTAINER_TOTAL', company, doc.name, None, currency, total, as_of, None))
    if not rows:
        rows.append(_row(row_type='NO_SALES', company=company, container=doc.name, debtor=None, sales_channel=None,
                         end_buyer=None, sale=None, line_key=None, lot=None, count_size=None, uom=None, qty=None,
                         rate=None, amount=None, currency=None, state='NO_SALES', source_references=None, as_of=as_of))
    if len(rows) > MAX_ROWS:
        _bad()
    states = {r['state'] for r in rows if r['row_type'] == 'SALE_LINE'}
    if 'RATES_PENDING' in states:
        warnings.append('Rates pending: amounts and totals stay UNKNOWN until rates are approved, never zero.')
    if 'NOT_APPROVED' in states:
        warnings.append('Some sales are not approved yet; their debtor total stays UNKNOWN until approval.')
    if states & {'REVIEW_AMOUNT_MISMATCH', 'REVIEW_INVALID_VALUE'}:
        warnings.append('A line amount does not equal quantity x rate: that total is UNKNOWN; correct the sale by supersession.')
    warnings.append('Average rate is total amount / total quantity, shown only when both are known in one unit.')
    return rows, warnings


def _sheet_total(row_type, company, container, debtor, currency, group, as_of, refs):
    qty_by_uom = group['qty']
    uom = next(iter(qty_by_uom)) if len(qty_by_uom) == 1 else None
    qty = qty_by_uom.get(uom) if uom is not None else None
    amount = None if group['unknown'] else group['amount']
    average = (amount / qty).quantize(Decimal('0.01')) if amount is not None and qty else None
    states = group['states'] - {'FINAL'}
    state = 'FINAL' if not states else sorted(states)[0]
    return _row(row_type=row_type, company=company, container=container, debtor=debtor, sales_channel=None,
                end_buyer=None, sale=None, line_key=None, lot=None, count_size=None, uom=uom, qty=qty,
                rate=average, amount=_money(amount), currency=currency, state=state, source_references=refs, as_of=as_of)


def _receivables(doc, company, cutoff):
    from fresko_universe import money
    as_of = cutoff.isoformat(sep=' ') if cutoff else None
    view = money.get_container_receivable(doc.name, as_of)
    as_of = view.get('as_of')  # Freeze the same canonical cutoff for every subsidiary Money read.
    if type(as_of) is not str or not as_of.strip():
        _bad()
    if view.get('company') != company or view.get('container') != doc.name:
        _deny()
    rows, warnings = [], []
    collections = {}
    inconsistent_bank = set()
    for sale in view.get('sales') or []:
        if sale.get('company') != company or sale.get('container') != doc.name:
            _deny()
        bank_states = set()
        slip_allocated = False
        for app in sale.get('payment_allocations') or []:
            key = app.get('collection')
            if not key:
                _bad()
            if key not in collections:
                pos = money.get_collection_position(key, as_of)
                if not pos.get('exists') or pos.get('company') != company:
                    _deny()
                collections[key] = pos
            pos = collections[key]
            if pos.get('is_bank_pending') and pos.get('bank_state') == 'AUTHORIZATION_INPROCESS':
                # 2026-12-08 owner decision: slip allocation is provisional, not cleared.
                bank_states.add('SLIP_ALLOCATED_BANK_PENDING')
                slip_allocated = True
            elif pos.get('is_bank_pending'):
                bank_states.add('BANK_PENDING')
                inconsistent_bank.add(str(sale.get('sale')))
            elif pos.get('is_bank_cleared'):
                bank_states.add('BANK_CLEARED')
            elif pos.get('is_cash_received'):
                bank_states.add('CASH_RECEIVED')
            else:
                bank_states.add('UNKNOWN')
        # Canonical money service supplies all sums; no independent truth engine.
        inconsistent = str(sale.get('sale')) in inconsistent_bank
        if inconsistent:
            state = 'REVIEW_BANK_PENDING_ALLOCATION'
        elif slip_allocated:
            state = 'SLIP_ALLOCATED_BANK_PENDING'
        elif sale.get('is_qualifying_debt') and sale.get('outstanding_receivable') is not None:
            state = 'QUALIFYING'
        else:
            state = 'PENDING / UNKNOWN'
        rows.append(_row(row_type='SALE_RECEIVABLE',company=company,container=doc.name,sale=sale.get('sale'),
                         customer=sale.get('customer'),currency=sale.get('currency'),
                         gross_amount=sale.get('gross_commercial_amount'),
                         applied_collections=None if inconsistent else sale.get('cash_applied_amount'),
                         noncash_adjustments=sale.get('adjustment_applied_amount'),
                         outstanding_amount=None if inconsistent else sale.get('outstanding_receivable'),
                         receipt_amount=None, bank_state='; '.join(sorted(bank_states)) if bank_states else 'NO_APPLIED_RECEIPT',
                         state=state,
                         source_references='; '.join(sorted({str(a['collection']) for a in sale.get('payment_allocations') or []})),
                         as_of=view.get('as_of')))
    if len(rows) > MAX_ROWS:
        _bad()
    # Company-wide bank-pending records: only the UNALLOCATED remainder is shown here,
    # never attributed to the selected container. Slip-allocated parts appear on Sales.
    pending = money.get_bank_pending_collections(company, as_of)
    if pending.get('company') != company:
        _deny()
    shown_pending = False
    for coll in pending.get('collections') or []:
        if coll.get('company') != company or coll.get('is_bank_cleared') or not coll.get('is_bank_pending'):
            _deny()
        known = coll.get('amount_state') == 'KNOWN'
        remainder = coll.get('unallocated_amount') if known else None
        if remainder is not None and _number(remainder) == 0:
            continue
        shown_pending = True
        rows.append(_row(row_type='COMPANY_BANK_PENDING_UNATTRIBUTED', company=company,
                         container=doc.name, sale=None, customer=None, currency=coll.get('currency'),
                         gross_amount=None, applied_collections=None, noncash_adjustments=None,
                         outstanding_amount=None, receipt_amount=remainder,
                         bank_state=coll.get('bank_state') or 'UNKNOWN', state='BANK_PENDING_NOT_CLEARED',
                         source_references=coll.get('name'), as_of=as_of))
    if shown_pending:
        warnings.append('Company-wide bank-pending receipts shown separately; no container or sale attribution is inferred.')
    for curr, outstanding in (view.get('outstanding_receivable_by_currency') or {}).items():
        rows.append(_row(row_type='CURRENCY_TOTAL',company=company,container=doc.name,sale=None,
                         customer=None,currency=curr,gross_amount=(view.get('gross_sales_by_currency') or {}).get(curr),
                         applied_collections=(view.get('cash_applied_by_currency') or {}).get(curr),
                         noncash_adjustments=(view.get('adjustments_by_currency') or {}).get(curr),
                         outstanding_amount=None if inconsistent_bank else outstanding, receipt_amount=None, bank_state='NOT_APPLICABLE',
                         state='KNOWN' if outstanding is not None and not inconsistent_bank else 'PENDING / UNKNOWN',source_references=None,
                         as_of=view.get('as_of')))
    if inconsistent_bank:
        warnings.append('Bank-pending collection linked to an applied receipt: mark applied/outstanding UNKNOWN and investigate the canonical ledger.')
    if len(rows) > MAX_ROWS:
        _bad()
    if view.get('unresolved_pricing_sales_count'):
        warnings.append('Unresolved pricing: gross/outstanding totals UNKNOWN, not zero.')
    warnings.append('Bank pending is never bank cleared; slip-allocated amounts are provisional until the bank clears them; container-unapplied receipts are separate from sale allocation.')
    warnings.append('No supplier costs, FX rates or profit calculations are included.')
    return rows, warnings


def _statement_state(*, review, debtor, approved, outstanding, gross, applied, slip):
    """Owner statement vocabulary; CLEARED means covered on slips, SETTLED bank-cleared."""
    if review:
        return 'REVIEW_LEDGER_INCONSISTENT'
    if not debtor:
        return 'DEBTOR_UNKNOWN'
    if not approved:
        return 'SALE_NOT_APPROVED'
    if outstanding is None or gross is None:
        return 'RATES_PENDING'
    if outstanding < 0:
        return 'REVIEW_LEDGER_INCONSISTENT'
    if applied == 0 and outstanding > 0:
        return 'FULL_PENDING'
    if outstanding > 0:
        return 'BALANCE_DUE'
    return 'CLEARED' if slip > 0 else 'SETTLED'


def _money(value):
    return None if value is None else format(value.quantize(Decimal('0.01')), 'f')


def _debtor_statement(doc, company, cutoff):
    """Per-container statement by debtor, for example SNS for selling-agent Sales.

    Every figure comes from the canonical Money/Commercial projections. Slip
    allocations (bank still pending) and bank-settled receipts stay separate.
    """
    from fresko_universe import money
    as_of = cutoff.isoformat(sep=' ') if cutoff else None
    view = money.get_container_receivable(doc.name, as_of)
    as_of = view.get('as_of')
    if type(as_of) is not str or not as_of.strip():
        _bad()
    if view.get('company') != company or view.get('container') != doc.name:
        _deny()
    zero = Decimal('0')
    rows, warnings, positions, totals = [], [], {}, {}
    for sale in view.get('sales') or []:
        if sale.get('company') != company or sale.get('container') != doc.name:
            _deny()
        slip = settled = cash = zero
        review = False
        for app in sale.get('payment_allocations') or []:
            key = app.get('collection')
            if not key:
                _bad()
            if key not in positions:
                pos = money.get_collection_position(key, as_of)
                if not pos.get('exists') or pos.get('company') != company:
                    _deny()
                positions[key] = pos
            pos, amount = positions[key], _number(app.get('amount'), 'amount')
            if pos.get('is_bank_cleared'):
                settled += amount
            elif pos.get('is_bank_pending') and pos.get('bank_state') == 'AUTHORIZATION_INPROCESS':
                slip += amount
            elif pos.get('is_cash_received'):
                cash += amount
            else:
                review = True
        if slip + settled + cash != _number(sale.get('cash_applied_amount') or '0', 'amount'):
            review = True
        adjustments = _number(sale.get('adjustment_applied_amount') or '0', 'amount')
        gross = None if sale.get('gross_commercial_amount') is None else _number(sale['gross_commercial_amount'], 'amount')
        outstanding = None if sale.get('outstanding_receivable') is None else _number(sale['outstanding_receivable'], 'amount')
        debtor, currency = sale.get('customer'), sale.get('currency')
        pending_lines = int(sale.get('pending_amount_line_count') or 0)
        approved = sale.get('commercial_status') == 'APPROVED'
        state = _statement_state(review=review, debtor=debtor, approved=approved, outstanding=outstanding,
                                 gross=gross, applied=slip + settled + cash + adjustments, slip=slip)
        rows.append(_row(row_type='SALE', company=company, container=doc.name, debtor=debtor or 'UNKNOWN',
                         sale=sale.get('sale'), currency=currency, gross_amount=_money(gross), rates_pending_lines=pending_lines,
                         slip_allocated_amount=_money(slip), bank_settled_amount=_money(settled), cash_received_amount=_money(cash),
                         noncash_adjustments=_money(adjustments), outstanding_amount=None if review else _money(outstanding),
                         statement_state=state,
                         source_references='; '.join(sorted({str(a['collection']) for a in sale.get('payment_allocations') or []})),
                         as_of=as_of))
        total = totals.setdefault((debtor or 'UNKNOWN', currency), {
            'gross': zero, 'outstanding': zero, 'slip': zero, 'settled': zero, 'cash': zero, 'adjustments': zero,
            'pending_lines': 0, 'unknown': False, 'review': False, 'unapproved': False, 'sales': []})
        total['slip'] += slip
        total['settled'] += settled
        total['cash'] += cash
        total['adjustments'] += adjustments
        total['pending_lines'] += pending_lines
        total['review'] |= review
        total['unapproved'] |= not approved
        total['sales'].append(str(sale.get('sale')))
        if gross is None or outstanding is None:
            total['unknown'] = True
        else:
            total['gross'] += gross
            total['outstanding'] += outstanding
    for (debtor, currency), total in sorted(totals.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))):
        unknown = total['unknown'] or total['review']
        applied = total['slip'] + total['settled'] + total['cash'] + total['adjustments']
        state = _statement_state(review=total['review'], debtor=None if debtor == 'UNKNOWN' else debtor,
                                 approved=not total['unapproved'], outstanding=None if unknown else total['outstanding'],
                                 gross=None if unknown else total['gross'], applied=applied, slip=total['slip'])
        rows.append(_row(row_type='DEBTOR_TOTAL', company=company, container=doc.name, debtor=debtor, sale=None,
                         currency=currency, gross_amount=None if unknown else _money(total['gross']),
                         rates_pending_lines=total['pending_lines'], slip_allocated_amount=_money(total['slip']),
                         bank_settled_amount=_money(total['settled']), cash_received_amount=_money(total['cash']),
                         noncash_adjustments=_money(total['adjustments']),
                         outstanding_amount=None if unknown else _money(total['outstanding']), statement_state=state,
                         source_references='; '.join(sorted(total['sales'])), as_of=as_of))
    for currency, parked in sorted((view.get('container_parked_by_currency') or {}).items()):
        if _number(parked, 'amount') > 0:
            rows.append(_row(row_type='CONTAINER_UNAPPLIED', company=company, container=doc.name, debtor=None,
                             sale=None, currency=currency, gross_amount=None, rates_pending_lines=None,
                             slip_allocated_amount=None, bank_settled_amount=None, cash_received_amount=None,
                             noncash_adjustments=None, outstanding_amount=None, statement_state='UNAPPLIED_NOT_ATTRIBUTED',
                             source_references='; '.join(sorted({str(a['collection']) for a in view.get('container_parked_allocations') or [] if a.get('currency') == currency})),
                             as_of=as_of))
            warnings.append('Container-unapplied receipts are shown separately and reduce no debtor balance.')
    if not rows:
        rows.append(_row(row_type='NO_SALES', company=company, container=doc.name, debtor=None, sale=None,
                         currency=None, gross_amount=None, rates_pending_lines=None, slip_allocated_amount=None,
                         bank_settled_amount=None, cash_received_amount=None, noncash_adjustments=None,
                         outstanding_amount=None, statement_state='NO_SALES', source_references=None, as_of=as_of))
    if len(rows) > MAX_ROWS:
        _bad()
    if any(r['statement_state'] == 'RATES_PENDING' for r in rows):
        warnings.append('Rates pending: gross and outstanding stay UNKNOWN until rates are approved, never zero.')
    if any(r['statement_state'] == 'REVIEW_LEDGER_INCONSISTENT' for r in rows):
        warnings.append('A receipt state could not be classified: outstanding is UNKNOWN; investigate the canonical ledger.')
    warnings.append('CLEARED means fully covered with at least one bank-pending slip; SETTLED means fully bank-cleared or cash-declared.')
    warnings.append('Receipts are attributed only through approved allocations; no amount or date matching is inferred.')
    return rows, warnings


@frappe.whitelist()
def get_report_context():
    user, company = _principal()
    rows = frappe.get_list('Fresko Container', filters={'company': company},
                           fields=['name', 'container_no'], limit_page_length=100, order_by='name asc')
    allowed = []
    for row in rows:
        try:
            doc = _container(row.name, user, company)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            continue
        allowed.append({'name': doc.name, 'container_no': doc.container_no})
    return {'company': company, 'containers': allowed, 'supported_reports': sorted(REPORTS),
            'limit_notice': 'First 100 accessible containers; choose exact ID for others.'}


@frappe.whitelist()
def execute_report(report: str, container: str, as_of: str | None = None):
    if type(report) is not str or report not in REPORTS:
        _bad()
    cutoff = _cutoff(as_of)
    user, company = _principal()
    doc = _container(container, user, company)
    if report == 'container_stock':
        rows, warnings = _stock(doc, company, cutoff)
    elif report == 'sales':
        rows, warnings = _sales(doc, company, cutoff)
    elif report == 'debtor_statement':
        rows, warnings = _debtor_statement(doc, company, cutoff)
    elif report == 'sale_sheet':
        rows, warnings = _sale_sheet(doc, company, cutoff)
    else:
        rows, warnings = _receivables(doc, company, cutoff)
    result = {'report': report, 'company': company, 'container': doc.name,
              'container_no': doc.container_no, 'as_of': cutoff.isoformat(sep=' ') if cutoff else 'LIVE',
              'columns': list(COLUMNS[report]), 'rows': rows, 'warnings': warnings,
              'read_only': True, 'status': 'COMPLETE_WITH_LIMITATIONS' if warnings else 'COMPLETE',
              'source_authority': {'container_stock': 'Fresko Physical posted Outward + Container',
                                   'sales': 'Fresko Commercial reconciliation',
                                   'receivables': 'Fresko Money receivable/collection position',
                                   'debtor_statement': 'Fresko Money receivable/collection position by debtor',
                                   'sale_sheet': 'Fresko Commercial approved sale lines by debtor'}[report]}
    if report in PDF_COLUMNS:
        result['pdf_columns'] = list(PDF_COLUMNS[report])
    return result


def _csv_value(value):
    if value is None:
        return 'UNKNOWN'
    text = str(value)
    # RFC4180 CSV quoting does not prevent Excel/Sheets formula interpretation.
    if re.fullmatch(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?', text):
        return text
    if text.lstrip().startswith(('=', '+', '-', '@', '\t', '\r', '\n')):
        return "'" + text
    return text


@frappe.whitelist()
def export_report_csv(report: str, container: str, as_of: str | None = None):
    """Authorized export recomputes server-side; caller never supplies report rows."""
    result = execute_report(report, container, as_of)
    return _csv_file(result, report, container)


def _csv_file(result, report, identity):
    output = StringIO(newline='')
    writer = csv.writer(output, lineterminator='\r\n')
    writer.writerow(result['columns'])
    for row in result['rows']:
        writer.writerow([_csv_value(row.get(col)) for col in result['columns']])
    data = output.getvalue()
    if len(data.encode('utf-8-sig')) > MAX_EXPORT_BYTES:
        _bad()
    filename_id = re.sub(r'[^A-Za-z0-9_.-]', '_', identity)
    return {'filename': f"fresko_{report}_{filename_id}.csv",
            'mime_type': 'text/csv;charset=utf-8', 'content': '\ufeff' + data,
            'as_of': result['as_of'], 'rows': len(result['rows']), 'read_only': True}


MAX_MASTER_CONTAINERS = 300
MASTER_COLUMNS = (
    'row_type', 'company', 'debtor', 'container', 'container_no', 'arrival_date', 'currency',
    'gross_amount', 'rates_pending_lines', 'slip_allocated_amount', 'bank_settled_amount',
    'cash_received_amount', 'noncash_adjustments', 'outstanding_amount', 'statement_state',
    'source_references', 'as_of',
)
_MASTER_SUMS = ('gross_amount', 'slip_allocated_amount', 'bank_settled_amount', 'cash_received_amount',
                'noncash_adjustments', 'outstanding_amount')


def _debtor_master(debtor, company, user, cutoff):
    """One debtor across every accessible Container, oldest arrival first.

    Each Container row is that Container's canonical DEBTOR_TOTAL; the grand total
    only sums those rows and turns UNKNOWN if any Container is unknown.
    """
    listed = frappe.get_list('Fresko Container', filters={'company': company},
                             fields=['name', 'container_no', 'arrival_date'],
                             limit_page_length=MAX_MASTER_CONTAINERS + 1, order_by='name asc')
    if len(listed) > MAX_MASTER_CONTAINERS:
        _bad()
    containers = []
    for entry in listed:
        try:
            doc = _container(entry.name, user, company)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            continue
        containers.append((getattr(entry, 'arrival_date', None), doc))
    containers.sort(key=lambda c: (c[0] is None, str(c[0] or ''), c[1].name))
    rows, warnings, grand, as_of = [], [], {}, None
    undated = False
    for arrival, doc in containers:
        statement, _ = _debtor_statement(doc, company, cutoff)
        for line in statement:
            if line['row_type'] != 'DEBTOR_TOTAL' or line['debtor'] != debtor:
                continue
            as_of = line['as_of']
            undated |= arrival is None
            rows.append(_row(row_type='CONTAINER', company=company, debtor=debtor, container=doc.name,
                             container_no=doc.container_no, arrival_date=str(arrival) if arrival else None,
                             **{k: line.get(k) for k in MASTER_COLUMNS if k in line and k not in
                                ('row_type', 'company', 'debtor', 'container', 'container_no', 'arrival_date')}))
            total = grand.setdefault(line['currency'], {'sums': {k: Decimal('0') for k in _MASTER_SUMS},
                                                         'unknown': set(), 'states': set(), 'pending': 0, 'containers': []})
            total['states'].add(line['statement_state'])
            total['pending'] += int(line.get('rates_pending_lines') or 0)
            total['containers'].append(doc.name)
            for key in _MASTER_SUMS:
                if line.get(key) is None:
                    total['unknown'].add(key)
                else:
                    total['sums'][key] += _number(line[key], 'amount')
    for currency, total in sorted(grand.items(), key=lambda g: str(g[0])):
        sums = {k: None if k in total['unknown'] else _money(v) for k, v in total['sums'].items()}
        states = total['states']
        applied = sum((total['sums'][k] for k in ('slip_allocated_amount', 'bank_settled_amount',
                                                    'cash_received_amount', 'noncash_adjustments')), Decimal('0'))
        unknown = bool(total['unknown'] & {'gross_amount', 'outstanding_amount'})
        state = _statement_state(review='REVIEW_LEDGER_INCONSISTENT' in states, debtor=debtor,
                                 approved='SALE_NOT_APPROVED' not in states,
                                 outstanding=None if unknown else total['sums']['outstanding_amount'],
                                 gross=None if unknown else total['sums']['gross_amount'],
                                 applied=applied, slip=total['sums']['slip_allocated_amount'])
        rows.append(_row(row_type='DEBTOR_GRAND_TOTAL', company=company, debtor=debtor, container=None,
                         container_no=None, arrival_date=None, currency=currency,
                         rates_pending_lines=total['pending'], statement_state=state,
                         source_references='; '.join(total['containers']), as_of=as_of, **sums))
    if not rows:
        rows.append(_row(row_type='NO_SALES', company=company, debtor=debtor, container=None, container_no=None,
                         arrival_date=None, currency=None, gross_amount=None, rates_pending_lines=None,
                         slip_allocated_amount=None, bank_settled_amount=None, cash_received_amount=None,
                         noncash_adjustments=None, outstanding_amount=None, statement_state='NO_SALES',
                         source_references=None, as_of=cutoff.isoformat(sep=' ') if cutoff else None))
    if len(rows) > MAX_ROWS:
        _bad()
    if any(r['row_type'] == 'DEBTOR_GRAND_TOTAL' and r['outstanding_amount'] is None for r in rows):
        warnings.append('At least one Container is unknown (for example rates pending): the grand total is UNKNOWN, never zero.')
    if undated:
        warnings.append('Containers without an arrival date are listed last.')
    warnings.append('Each Container row is that Container debtor statement total; CLEARED means covered on slips, SETTLED bank-cleared.')
    warnings.append('Only Containers this user may read are included; container-unapplied receipts reduce no debtor balance.')
    return rows, warnings


@frappe.whitelist()
def execute_debtor_master(debtor: str, as_of: str | None = None):
    """Read-only statement for one debtor (for example SNS) across all Containers."""
    if type(debtor) is not str or not debtor.strip() or len(debtor) > 140:
        _bad()
    cutoff = _cutoff(as_of)
    user, company = _principal()
    rows, warnings = _debtor_master(debtor, company, user, cutoff)
    return {'report': 'debtor_master', 'company': company, 'debtor': debtor,
            'as_of': cutoff.isoformat(sep=' ') if cutoff else 'LIVE',
            'columns': list(MASTER_COLUMNS), 'rows': rows, 'warnings': warnings, 'read_only': True,
            'status': 'COMPLETE_WITH_LIMITATIONS' if warnings else 'COMPLETE',
            'source_authority': 'Fresko Money receivable/collection position by debtor across Containers'}


@frappe.whitelist()
def export_debtor_master_csv(debtor: str, as_of: str | None = None):
    return _csv_file(execute_debtor_master(debtor, as_of), 'debtor_master', debtor)

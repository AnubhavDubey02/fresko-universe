"""Isolated offline tests of *actual reporting_engine.py* with synthetic Frappe/service facades.
Not signed-in native Frappe permission proof. No private operational data.
"""
import csv
import importlib.util
import io
import json
import pathlib
import sys
import types
import unittest
from decimal import Decimal
from unittest.mock import patch

SRC = pathlib.Path(__file__).resolve().parents[1] / 'fresko_universe' / 'reporting_engine.py'


def item(**kw):
    return types.SimpleNamespace(**kw)


class FakeDB:
    def __init__(self, scene):
        self.scene = scene
        self.sql_count = 0
    def sql(self, sql, params=(), as_dict=False):
        self.sql_count += 1
        if 'tabUser`' in sql:
            return [(self.scene.enabled,)]
        if 'tabHas Role`' in sql:
            return [(role,) for role in self.scene.roles]
        if 'tabUser Permission`' in sql:
            return [item(for_value=val, applicable_for=scope) for val, scope in self.scene.grants]
        raise AssertionError('No other database query authorized by reporting_engine')
    def get_value(self, doctype, name, field):
        assert (doctype, field) == ('Fresko Commercial Sale', 'container'), 'only the sale container is looked up'
        return self.scene.sale_containers.get(name)


class Scene:
    def __init__(self):
        self.user='synthetic.accounts@example.invalid'
        self.enabled=1
        self.roles={'Fresko Accounts'}
        self.grants=[('SYN-COMPANY-A', None)]
        self.company_allowed=True
        self.container_allowed=True
        self.calls=[]
        self.container=item(name='SYN-CONT-1',company='SYN-COMPANY-A',container_no='SYNX1234567',
                            inward_qty=120, uom='Crate', lots=[item(lot_no='LOT-A',uom='Crate',inward_qty=80),
                                item(lot_no='LOT-B',uom='Crate',inward_qty=40)])
        self.movements=[item(name='SYN-OUT-1',movement_type='OUTWARD',posted_at='2026-09-20 11:00:00',
                             movement_at='2026-09-20 10:00:00',source_evidence='SYN-EVID-1'),
                        item(name='SYN-OUT-R1',movement_type='REVERSAL',posted_at='2026-09-22 11:00:00',
                             movement_at='2026-09-22 10:00:00',source_evidence='SYN-EVID-2')]
        self.lines=[item(outward='SYN-OUT-1',lot_no='LOT-A',uom='Crate',qty='30.000'),
                    item(outward='SYN-OUT-1',lot_no=None,uom='Crate',qty='10'),
                    item(outward='SYN-OUT-R1',lot_no='LOT-A',uom='Crate',qty='5')]
        self.commercial_view={
            'view_scope':'INTERNAL','container':'SYN-CONT-1','as_of':'2026-09-25 23:59:59',
            'unknown_quantity_count':0,'unresolved_buyer_count':1,'pending_sale_count':1,
            'sales':[{'name':'SYN-SALE-1','company':'SYN-COMPANY-A','container':'SYN-CONT-1',
                 'status':'APPROVED','customer':'SYN-CUST-1','currency':'INR','source_evidence':'SYN-EVID-3',
                 'lines':[{'line_key':'L1','qty_state':'KNOWN','qty':'40','allocated_qty':'25',
                           'price_state':'FINAL','amount':'32000.00','lot_no':'LOT-A','lot_state':'KNOWN','uom':'Crate'}]},
                {'name':'SYN-SALE-2','company':'SYN-COMPANY-A','container':'SYN-CONT-1',
                 'status':'PROPOSED','customer':None,'currency':'INR','source_evidence':'SYN-EVID-4',
                 'lines':[{'line_key':'L2','qty_state':'UNKNOWN','qty':None,'allocated_qty':'0',
                           'price_state':'PROPOSED','amount':'10000.00','lot_no':None,'lot_state':'UNKNOWN','uom':'Crate'}]}]}
        self.money_view={
            'company':'SYN-COMPANY-A','container':'SYN-CONT-1','as_of':'2026-09-25 23:59:59',
            'unresolved_pricing_sales_count':1,
            'outstanding_receivable_by_currency': {'INR':None},
            'gross_sales_by_currency':{'INR':None},
            'cash_applied_by_currency':{'INR':'12000.00'},
            'adjustments_by_currency':{'INR':'2000.00'},
            'sales':[{'sale':'SYN-SALE-1','customer':'SYN-CUST-1','currency':'INR',
                      'company':'SYN-COMPANY-A','container':'SYN-CONT-1','gross_commercial_amount':'32000.00',
                      'cash_applied_amount':'12000.00','adjustment_applied_amount':'2000.00',
                      'outstanding_receivable':'18000.00','is_qualifying_debt':True,
                      'payment_allocations':[{'collection':'SYN-COLL-CLEARED','amount':'12000.00'}]},
                     {'sale':'SYN-SALE-2','customer':None,'currency':'INR',
                      'company':'SYN-COMPANY-A','container':'SYN-CONT-1','gross_commercial_amount':None,
                      'cash_applied_amount':'0.00','adjustment_applied_amount':'0.00',
                      'outstanding_receivable':None,'is_qualifying_debt':False,'payment_allocations':[]}]}
        self.bank_pending={'company':'SYN-COMPANY-A','as_of':'2026-09-25 23:59:59',
           'pending_count':1,'collections':[{'name':'SYN-COLL-PENDING','company':'SYN-COMPANY-A',
           'currency':'INR','amount':'9000.00','amount_state':'KNOWN','bank_state':'AUTHORIZATION_INPROCESS',
           'unallocated_amount':'9000.00','is_bank_cleared':False,'is_bank_pending':True}]}
        self.positions={
            'SYN-COLL-CLEARED':{'exists':True,'company':'SYN-COMPANY-A', 'is_bank_cleared':True, 'is_bank_pending':False,'is_cash_received':False},
            'SYN-COLL-PENDING':{'exists':True,'company':'SYN-COMPANY-A', 'is_bank_cleared':False, 'is_bank_pending':True,'is_cash_received':False},
        }
        self.quantity={'container':'SYN-CONT-1','uom':'Crate','operating_quantity':'120',
                       'operating_basis':'OPERATING_INWARD','operating_assertion':'SYN-INWARD-ASSERTION',
                       'reconciliation_status':'MATCH'}
        self.fr=None
        self.arrival=None
        self.extra_containers={}
        self.extra_views={}
        self.receipts=[]
        self.sale_containers={}
        self.customer_view={'company':'SYN-COMPANY-A','customer':'SYN-CUST-1','as_of':'2026-09-25 23:59:59','adjustments':[]}
        self.expense_view={'container':'SYN-CONT-1','company':'SYN-COMPANY-A','as_of':'2026-09-25 23:59:59','expenses':[]}
        self.db=FakeDB(self)

    def modules(self):
        me=self
        f=types.ModuleType('frappe')
        f.PermissionError=type('PermissionError',(Exception,),{})
        f.ValidationError=type('ValidationError',(Exception,),{})
        f.DoesNotExistError=type('DoesNotExistError',(Exception,),{})
        f.session=item(user=me.user)
        f.db=me.db
        f.whitelist=lambda *a,**kw: (lambda fn:fn) if a==() else a[0]
        f.throw=lambda msg,exc=None: (_ for _ in ()).throw((exc or ValueError)(msg))
        f.clear_last_message=lambda:None
        def get_doc(doctype,name):
            me.calls.append(('get_doc',doctype,name))
            if doctype=='Fresko Container' and name=='SYN-CONT-1':return me.container
            if doctype=='Fresko Container' and name in me.extra_containers:return me.extra_containers[name]
            raise f.DoesNotExistError('No such document')
        f.get_doc=get_doc
        f.has_permission=lambda doctype,doc,ptype=None,user=None:me.company_allowed if doctype=='Company' else me.container_allowed
        def get_list(doctype,**kw):
            if doctype=='Fresko Collection':
                me.calls.append(('get_list',doctype,tuple(sorted(kw['filters'].items()))))
                return list(me.receipts)
            return [item(name='SYN-CONT-1',container_no='SYNX1234567',arrival_date=me.arrival)]+[item(name=c.name,container_no=c.container_no,arrival_date=c.arrival_date) for c in me.extra_containers.values()]
        f.get_list=get_list
        root=types.ModuleType('fresko_universe');root.__path__=[]
        core=types.ModuleType('fresko_universe.fresko_core');core.__path__=[]
        physical=types.ModuleType('fresko_universe.fresko_core.physical')
        def snapshot(name):
            me.calls.append(('physical_snapshot',name))
            return {'movements':me.movements,'line_provenance':me.lines}
        physical.physical_snapshot=snapshot
        services=types.ModuleType('fresko_universe.fresko_core.services');services.__path__=[]
        qty=types.ModuleType('fresko_universe.fresko_core.services.quantity_assertion_service')
        def quantity_projection(name):
            me.calls.append(('quantity_projection',name));return me.quantity
        qty.quantity_reconciliation_projection=quantity_projection
        commercial=types.ModuleType('fresko_universe.commercial')
        def sales(name,as_of=None):
            me.calls.append(('commercial',name,as_of));return me.commercial_view
        commercial.get_container_reconciliation=sales
        money=types.ModuleType('fresko_universe.money')
        def get_cont(name,as_of=None):
            me.calls.append(('money',name,as_of));return me.extra_views.get(name,me.money_view)
        def pos(name,as_of=None):
            me.calls.append(('position',name,as_of));return me.positions[name]
        money.get_container_receivable=get_cont
        def pending(company, as_of=None):
            me.calls.append(('bank_pending',company,as_of));return me.bank_pending
        money.get_bank_pending_collections=pending
        money.get_collection_position=pos
        def customer(name,company,as_of=None):
            me.calls.append(('customer',name,company,as_of));return me.customer_view
        money.get_customer_receivable=customer
        def expenses(name,as_of=None):
            me.calls.append(('expenses',name,as_of));return me.expense_view
        money.get_container_expenses=expenses
        return {'frappe':f,'fresko_universe':root,'fresko_universe.fresko_core':core,
                'fresko_universe.fresko_core.physical':physical,
                'fresko_universe.fresko_core.services':services,
                'fresko_universe.fresko_core.services.quantity_assertion_service':qty,
                'fresko_universe.commercial':commercial,'fresko_universe.money':money}


class RealSourceReportingTest(unittest.TestCase):
    def setUp(self):
        self.scene=Scene()
        self.patch=patch.dict(sys.modules,self.scene.modules());self.patch.start()
        self.addCleanup(self.patch.stop)
        spec=importlib.util.spec_from_file_location('fresko_reporting_engine_under_test',SRC)
        self.m=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.m)
        self.f=sys.modules['frappe']
    def report(self,name='container_stock',as_of=None):return self.m.execute_report(name,'SYN-CONT-1',as_of)
    def totals(self):return self.report()['rows'][-1]
    def test_live_stock_exact_numbers(self):
        total=self.totals()
        self.assertEqual([Decimal(total[x]) for x in ('operating_inward_qty','posted_outward_qty','remaining_qty')],[Decimal('120'),Decimal('35'),Decimal('85')])
        self.assertIsNone(total['opening_qty'])
    def test_lot_reversal_and_unmapped(self):
        rows=self.report()['rows'];self.assertEqual(len(rows),4)
        self.assertEqual(Decimal(rows[0]['remaining_qty']),Decimal('55'));self.assertEqual(Decimal(rows[1]['remaining_qty']),Decimal('40'))
        self.assertEqual(rows[2]['posted_outward_qty'],'10');self.assertEqual(rows[2]['state'],'UNMAPPED')
    def test_original_evidence_reference(self):self.assertIn('SYN-EVID-1',self.report()['rows'][0]['source_references'])
    def test_historical_cutoff_preserves_unknown_inward(self):
        rows=self.report(as_of='2026-09-21')['rows']
        self.assertIsNone(rows[-1]['operating_inward_qty']);self.assertIsNone(rows[-1]['remaining_qty'])
        self.assertEqual(Decimal(rows[-1]['posted_outward_qty']),Decimal('40'))
    def test_asof_before_posting_outward_zero(self):self.assertEqual(self.report(as_of='2026-09-19')['rows'][-1]['posted_outward_qty'],'0')
    def test_oversell_flags_unknown(self):
        self.scene.lines[0].qty='180'
        rows=self.report()['rows'];self.assertIsNone(rows[-1]['remaining_qty']);self.assertEqual(rows[-1]['state'],'UNKNOWN')
    def test_invalid_record_qty_fails_closed(self):
        self.scene.lines[0].qty='NaN';self.assertIsNone(self.report()['rows'][-1]['posted_outward_qty'])
    def test_container_lot_inward_conflict_fails_closed(self):
        self.scene.container.lots[1].inward_qty='39'
        self.assertIsNone(self.report()['rows'][-1]['operating_inward_qty'])
    def test_negative_stock_reversal_fails_closed(self):
        self.scene.lines[2].qty='9999';self.assertIsNone(self.report()['rows'][-1]['remaining_qty'])
    def test_sales_approved_only(self):
        rows=self.report('sales')['rows'];self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['approved_qty'],'40');self.assertEqual(rows[0]['final_amount'],'32000.00')
        self.assertIsNone(rows[1]['approved_qty']);self.assertIsNone(rows[1]['final_amount'])
    def test_sales_canonical_api_and_as_of(self):
        self.report('sales','2026-09-25');self.assertIn(('commercial','SYN-CONT-1','2026-09-25 23:59:59'),self.scene.calls)
    def test_sales_resolves_canonical_lot_identity_within_authorized_container(self):
        self.scene.container.lots[0].name = 'CHILD-LOT-A'
        line = self.scene.commercial_view['sales'][0]['lines'][0]
        line.pop('lot_no')
        line['container_lot'] = 'CHILD-LOT-A'
        self.assertEqual(self.report('sales')['rows'][0]['lot'], 'LOT-A')
        line['container_lot'] = 'FOREIGN-LOT'
        self.assertIsNone(self.report('sales')['rows'][0]['lot'])
        line['container_lot'], line['lot_state'] = 'CHILD-LOT-A', 'UNKNOWN'
        self.assertIsNone(self.report('sales')['rows'][0]['lot'])
    def test_sales_never_projects_invisible_company(self):
        self.scene.commercial_view['sales'][0]['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.report('sales')
    def test_sales_missing_internal_scope_denied(self):
        self.scene.commercial_view['view_scope']='ASSIGNED'
        with self.assertRaises(self.f.PermissionError):self.report('sales')
    def test_receivable_canonical_values_and_unknown(self):
        rows=self.report('receivables')['rows']
        self.assertEqual(rows[0]['gross_amount'],'32000.00');self.assertEqual(rows[0]['outstanding_amount'],'18000.00')
        self.assertEqual(rows[0]['noncash_adjustments'],'2000.00')
        self.assertEqual(rows[-1]['state'],'PENDING / UNKNOWN');self.assertIsNone(rows[-1]['outstanding_amount'])
    def test_bank_pending_reported_without_attribution(self):
        rows=self.report('receivables')['rows']
        pending=next(r for r in rows if r['row_type']=='COMPANY_BANK_PENDING_UNATTRIBUTED')
        self.assertEqual(pending['receipt_amount'],'9000.00')
        self.assertEqual(pending['bank_state'],'AUTHORIZATION_INPROCESS')
        self.assertIsNone(pending['outstanding_amount'])
        self.assertIn(('bank_pending','SYN-COMPANY-A','2026-09-25 23:59:59'),self.scene.calls)
    def test_bank_pending_company_mismatch_denied(self):
        self.scene.bank_pending['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.report('receivables')
    def test_bank_cleared_distinct_pending(self):self.assertEqual(self.report('receivables')['rows'][0]['bank_state'],'BANK_CLEARED')
    def test_pending_bank_never_cleared(self):
        self.scene.money_view['sales'][0]['payment_allocations'][0]['collection']='SYN-COLL-PENDING'
        self.assertEqual(self.report('receivables')['rows'][0]['bank_state'],'BANK_PENDING')
        self.assertIsNone(self.report('receivables')['rows'][0]['applied_collections'])
        self.assertIsNone(self.report('receivables')['rows'][-1]['outstanding_amount'])
    def test_inprocess_slip_allocation_is_provisional_not_cleared(self):
        # 2026-12-08 owner decision: slip allocation is shown with its amounts, labelled pending.
        self.scene.positions['SYN-COLL-PENDING']['bank_state']='AUTHORIZATION_INPROCESS'
        self.scene.money_view['sales'][0]['payment_allocations'][0]['collection']='SYN-COLL-PENDING'
        rows=self.report('receivables')['rows']
        self.assertEqual(rows[0]['bank_state'],'SLIP_ALLOCATED_BANK_PENDING')
        self.assertEqual(rows[0]['state'],'SLIP_ALLOCATED_BANK_PENDING')
        self.assertNotIn('BANK_CLEARED',rows[0]['bank_state'])
        self.assertEqual(rows[0]['applied_collections'],'12000.00')
        self.assertEqual(rows[0]['outstanding_amount'],'18000.00')
    def test_fully_slip_allocated_pending_receipt_is_not_listed_as_unattributed(self):
        self.scene.bank_pending['collections'][0]['unallocated_amount']='0.00'
        rows=self.report('receivables')['rows']
        self.assertFalse([r for r in rows if r['row_type']=='COMPANY_BANK_PENDING_UNATTRIBUTED'])
    def test_partly_slip_allocated_pending_receipt_shows_only_remainder(self):
        self.scene.bank_pending['collections'][0]['unallocated_amount']='2500.00'
        pending=next(r for r in self.report('receivables')['rows'] if r['row_type']=='COMPANY_BANK_PENDING_UNATTRIBUTED')
        self.assertEqual(pending['receipt_amount'],'2500.00')
    def test_unknown_pending_remainder_stays_unknown(self):
        self.scene.bank_pending['collections'][0]['amount_state']='UNKNOWN'
        pending=next(r for r in self.report('receivables')['rows'] if r['row_type']=='COMPANY_BANK_PENDING_UNATTRIBUTED')
        self.assertIsNone(pending['receipt_amount'])
    def test_bank_different_tenant_denied(self):
        self.scene.positions['SYN-COLL-CLEARED']['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.report('receivables')
    def test_receivables_not_fake_profit(self):self.assertNotIn('profit', json.dumps(self.report('receivables')['rows']).lower())
    def test_unknown_currency_total_never_zero(self):self.assertIsNone(self.report('receivables')['rows'][-1]['gross_amount'])
    def test_missing_container_denied(self):
        with self.assertRaises(self.f.PermissionError):self.m.execute_report('container_stock','SYN-CONT-OTHER')
    def test_foreign_container_denied(self):
        self.scene.container.company='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_guest_denied(self):
        self.f.session.user='Guest'
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_supplier_with_accounts_denied(self):
        self.scene.roles={'Fresko Accounts','Fresko Supplier Viewer'}
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_salesperson_denied(self):
        self.scene.roles={'Fresko Salesperson'}
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_disabled_user_denied(self):
        self.scene.enabled=0
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_no_company_permission_denied(self):
        self.scene.grants=[]
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_multi_company_permission_denied(self):
        self.scene.grants=[('SYN-COMPANY-A',None),('SYN-COMPANY-B',None)]
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_applicable_for_company_denied(self):
        self.scene.grants=[('SYN-COMPANY-A','Fresko Container')]
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_company_doc_permission_denied(self):
        self.scene.company_allowed=False
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_container_doc_permission_denied(self):
        self.scene.container_allowed=False
        with self.assertRaises(self.f.PermissionError):self.report()
    def test_invalid_report_rejected(self):
        with self.assertRaises(self.f.ValidationError):self.report('profit')
    def test_malformed_date_rejected(self):
        for as_of in ('', '2026-02-30','tomorrow','2026/09/20','2026-09-20T25:00:00',123):
            with self.subTest(as_of=as_of),self.assertRaises(self.f.ValidationError):self.report(as_of=as_of)
    def test_no_mutation_services_called(self):
        for name in ('container_stock','sales','receivables','debtor_statement','sale_sheet','expense_sheet'):self.report(name)
        self.assertTrue(all(item[0] in {'get_doc','physical_snapshot','quantity_projection','commercial','money','position','bank_pending','expenses'} for item in self.scene.calls))
    def test_export_recomputes_canonical_read(self):
        file=self.m.export_report_csv('container_stock','SYN-CONT-1')
        self.assertEqual(file['mime_type'],'text/csv;charset=utf-8')
        rows=list(csv.DictReader(io.StringIO(file['content'].lstrip('\ufeff'))))
        total=rows[-1]
        self.assertEqual(Decimal(total['operating_inward_qty'])-Decimal(total['posted_outward_qty']),Decimal(total['remaining_qty']))
        self.assertEqual(total['opening_qty'],'UNKNOWN')
        self.assertEqual(self.scene.calls.count(('physical_snapshot','SYN-CONT-1')),1)
    def test_csv_injection_guard(self):
        for txt in ('=1+1', '+SUM(A1)', '-1+2', '@cmd', '\t=cmd'):
            self.assertTrue(self.m._csv_value(txt).startswith("'"))
    def test_csv_escape_safe_negative_decimal(self):
        # Numeric values should remain usable for independent CSV verification.
        self.assertEqual(self.m._csv_value('-8.25'),'-8.25')
    def test_csv_sales_recalculation(self):
        out=self.m.export_report_csv('sales','SYN-CONT-1')
        rows=list(csv.DictReader(io.StringIO(out['content'].lstrip('\ufeff'))))
        final=sum((Decimal(r['final_amount']) for r in rows if r['state']=='FINAL'),Decimal(0))
        self.assertEqual(final,Decimal('32000.00'))
    def test_csv_receivable_recalculation(self):
        out=self.m.export_report_csv('receivables','SYN-CONT-1')
        rows=list(csv.DictReader(io.StringIO(out['content'].lstrip('\ufeff'))))
        r=rows[0];self.assertEqual(Decimal(r['gross_amount'])-Decimal(r['applied_collections'])-Decimal(r['noncash_adjustments']),Decimal(r['outstanding_amount']))
        self.assertEqual(rows[-1]['gross_amount'],'UNKNOWN')
    def test_literal_source_csv_escape(self):
        self.scene.commercial_view['sales'][0]['source_evidence']='=HYPERLINK("http://evil")'
        out=self.m.export_report_csv('sales','SYN-CONT-1')['content']
        self.assertIn("'=HYPERLINK",out)
    def test_incomplete_outward_missing_lines_unknown(self):
        self.scene.lines=[]
        self.assertIsNone(self.report()['rows'][-1]['remaining_qty'])
    def test_orphan_line_marks_unknown(self):
        self.scene.lines.append(item(outward='SYN-OUT-OTHER',lot_no='LOT-A',uom='Crate',qty='10'))
        self.assertIsNone(self.report()['rows'][-1]['posted_outward_qty'])
    def test_no_operating_assertion_is_unknown(self):
        self.scene.quantity={'reconciliation_status':'UNRESOLVED'}
        total=self.report()['rows'][-1]
        self.assertIsNone(total['remaining_qty'])
        self.assertIsNone(total['operating_inward_qty'])
    def test_mismatched_operating_assertion_is_unknown(self):
        self.scene.quantity['operating_quantity']='100'
        self.assertIsNone(self.report()['rows'][-1]['remaining_qty'])
    def test_variance_warning_not_secretly_merged(self):
        self.scene.quantity['reconciliation_status']='OPEN_VARIANCE'
        self.assertTrue(any('OPEN_VARIANCE' in w for w in self.report()['warnings']))
    def test_accessible_context_scoped(self):
        context=self.m.get_report_context();self.assertEqual(context['company'],'SYN-COMPANY-A')
        self.assertEqual(context['containers'],[{'name':'SYN-CONT-1','container_no':'SYNX1234567'}])
    def test_max_rows_fail_closed(self):
        self.scene.movements=[self.scene.movements[0]]*1201
        with self.assertRaises(self.f.ValidationError):self.report()

class DebtorStatementTest(unittest.TestCase):
    """Owner statement states from canonical Money reads only (2026-12-08)."""
    report = RealSourceReportingTest.report
    def setUp(self):
        RealSourceReportingTest.setUp(self)
        for sale in self.scene.money_view['sales']:
            sale['commercial_status']='APPROVED'
        self.scene.money_view['sales'][1]['pending_amount_line_count']=1
    def statement(self):return self.report('debtor_statement')
    def sale_row(self,result=None,sale='SYN-SALE-1'):
        return next(r for r in (result or self.statement())['rows'] if r['row_type']=='SALE' and r['sale']==sale)
    def test_registered_with_fixed_columns_and_read_only(self):
        result=self.statement()
        self.assertTrue(result['read_only'])
        self.assertEqual(result['columns'],list(self.m.COLUMNS['debtor_statement']))
        self.assertIn('debtor_statement',self.m.get_report_context()['supported_reports'])
    def test_balance_due_uses_canonical_figures(self):
        row=self.sale_row()
        self.assertEqual(row['debtor'],'SYN-CUST-1')
        self.assertEqual(row['gross_amount'],'32000.00');self.assertEqual(row['bank_settled_amount'],'12000.00')
        self.assertEqual(row['slip_allocated_amount'],'0.00');self.assertEqual(row['noncash_adjustments'],'2000.00')
        self.assertEqual(row['outstanding_amount'],'18000.00');self.assertEqual(row['statement_state'],'BALANCE_DUE')
    def test_fully_covered_on_slip_is_cleared_not_settled(self):
        self.scene.positions['SYN-COLL-PENDING']['bank_state']='AUTHORIZATION_INPROCESS'
        sale=self.scene.money_view['sales'][0]
        sale['payment_allocations'][0]['collection']='SYN-COLL-PENDING';sale['outstanding_receivable']='0.00'
        row=self.sale_row()
        self.assertEqual(row['statement_state'],'CLEARED')
        self.assertEqual(row['slip_allocated_amount'],'12000.00');self.assertEqual(row['bank_settled_amount'],'0.00')
    def test_fully_bank_cleared_is_settled(self):
        self.scene.money_view['sales'][0]['outstanding_receivable']='0.00'
        self.assertEqual(self.sale_row()['statement_state'],'SETTLED')
    def test_nothing_received_is_full_pending(self):
        sale=self.scene.money_view['sales'][0]
        sale.update(payment_allocations=[],cash_applied_amount='0.00',adjustment_applied_amount='0.00',outstanding_receivable='32000.00')
        self.assertEqual(self.sale_row()['statement_state'],'FULL_PENDING')
    def test_rates_pending_stays_unknown_not_zero(self):
        result=self.statement()
        row=self.sale_row(result,'SYN-SALE-2')
        self.assertEqual(row['statement_state'],'DEBTOR_UNKNOWN')
        self.scene.money_view['sales'][1]['customer']='SYN-CUST-1'
        result=self.statement()
        row=self.sale_row(result,'SYN-SALE-2')
        self.assertEqual(row['statement_state'],'RATES_PENDING')
        self.assertIsNone(row['gross_amount']);self.assertIsNone(row['outstanding_amount'])
        self.assertEqual(row['rates_pending_lines'],1)
        total=next(r for r in result['rows'] if r['row_type']=='DEBTOR_TOTAL' and r['debtor']=='SYN-CUST-1')
        self.assertEqual(total['statement_state'],'RATES_PENDING');self.assertIsNone(total['outstanding_amount'])
        self.assertTrue(any('Rates pending' in w for w in result['warnings']))
    def test_unclassified_receipt_makes_outstanding_unknown(self):
        self.scene.positions['SYN-COLL-CLEARED'].update(is_bank_cleared=False,is_bank_pending=False,is_cash_received=False)
        row=self.sale_row()
        self.assertEqual(row['statement_state'],'REVIEW_LEDGER_INCONSISTENT');self.assertIsNone(row['outstanding_amount'])
    def test_non_inprocess_bank_pending_receipt_is_not_called_a_slip(self):
        self.scene.money_view['sales'][0]['payment_allocations'][0]['collection']='SYN-COLL-PENDING'
        row=self.sale_row()
        self.assertEqual(row['statement_state'],'REVIEW_LEDGER_INCONSISTENT');self.assertEqual(row['slip_allocated_amount'],'0.00')
    def test_allocation_total_mismatch_fails_closed(self):
        self.scene.money_view['sales'][0]['cash_applied_amount']='12500.00'
        self.assertIsNone(self.sale_row()['outstanding_amount'])
    def test_debtor_total_sums_same_debtor_sales(self):
        extra=dict(self.scene.money_view['sales'][0],sale='SYN-SALE-3',gross_commercial_amount='1000.00',
                   cash_applied_amount='0.00',adjustment_applied_amount='0.00',outstanding_receivable='1000.00',payment_allocations=[])
        self.scene.money_view['sales'].append(extra)
        total=next(r for r in self.statement()['rows'] if r['row_type']=='DEBTOR_TOTAL' and r['debtor']=='SYN-CUST-1')
        self.assertEqual(total['gross_amount'],'33000.00');self.assertEqual(total['outstanding_amount'],'19000.00')
        self.assertEqual(total['bank_settled_amount'],'12000.00');self.assertEqual(total['statement_state'],'BALANCE_DUE')
        self.assertEqual(total['source_references'],'SYN-SALE-1; SYN-SALE-3')
    def test_unapproved_sale_is_not_a_statement_debt(self):
        self.scene.money_view['sales'][0]['commercial_status']='VERIFIED'
        self.assertEqual(self.sale_row()['statement_state'],'SALE_NOT_APPROVED')
    def test_foreign_sale_denied(self):
        self.scene.money_view['sales'][0]['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.statement()
    def test_export_is_recomputed_and_unknown_is_explicit(self):
        out=self.m.export_report_csv('debtor_statement','SYN-CONT-1')
        rows=list(csv.DictReader(io.StringIO(out['content'].lstrip('\ufeff'))))
        self.assertEqual(rows[0]['statement_state'],'BALANCE_DUE')
        self.assertTrue(any(r['outstanding_amount']=='UNKNOWN' for r in rows))

class DebtorMasterTest(unittest.TestCase):
    """One debtor across all accessible Containers, oldest arrival first."""
    def setUp(self):
        RealSourceReportingTest.setUp(self)
        for sale in self.scene.money_view['sales']:
            sale['commercial_status']='APPROVED'
        self.scene.money_view['sales'][1]['customer']='SYN-OTHER'
        self.scene.arrival='2026-09-10'
    def add_container(self,name,arrival,*,gross='5000.00',outstanding='5000.00',allocations=None):
        self.scene.extra_containers[name]=item(name=name,company='SYN-COMPANY-A',container_no=name+'-NO',arrival_date=arrival,lots=[])
        self.scene.extra_views[name]={'container':name,'company':'SYN-COMPANY-A','as_of':'2026-09-25 23:59:59',
            'sales':[{'sale':name+'-SALE','customer':'SYN-CUST-1','currency':'INR','company':'SYN-COMPANY-A','container':name,
                      'gross_commercial_amount':gross,'cash_applied_amount':'0.00','adjustment_applied_amount':'0.00',
                      'outstanding_receivable':outstanding,'is_qualifying_debt':True,'commercial_status':'APPROVED',
                      'pending_amount_line_count':0 if gross is not None else 1,'payment_allocations':allocations or []}]}
    def master(self,debtor='SYN-CUST-1'):return self.m.execute_debtor_master(debtor)
    def test_containers_oldest_first_with_grand_total(self):
        self.add_container('SYN-CONT-0','2026-08-01')
        result=self.master()
        self.assertTrue(result['read_only'])
        rows=result['rows']
        self.assertEqual([r['container'] for r in rows if r['row_type']=='CONTAINER'],['SYN-CONT-0','SYN-CONT-1'])
        grand=rows[-1]
        self.assertEqual(grand['row_type'],'DEBTOR_GRAND_TOTAL')
        self.assertEqual(grand['gross_amount'],'37000.00');self.assertEqual(grand['outstanding_amount'],'23000.00')
        self.assertEqual(grand['bank_settled_amount'],'12000.00');self.assertEqual(grand['statement_state'],'BALANCE_DUE')
    def test_other_debtors_are_excluded(self):
        rows=self.master()['rows']
        self.assertTrue(all(r['debtor']=='SYN-CUST-1' for r in rows))
        self.assertEqual([r['row_type'] for r in self.master('SYN-NOBODY')['rows']],['NO_SALES'])
    def test_any_unknown_container_makes_grand_total_unknown(self):
        self.add_container('SYN-CONT-0','2026-08-01',gross=None,outstanding=None)
        result=self.master()
        grand=result['rows'][-1]
        self.assertIsNone(grand['outstanding_amount']);self.assertIsNone(grand['gross_amount'])
        self.assertEqual(grand['statement_state'],'RATES_PENDING')
        self.assertTrue(any('UNKNOWN, never zero' in w for w in result['warnings']))
    def test_undated_containers_are_listed_last(self):
        self.add_container('SYN-CONT-A',None)
        rows=self.master()['rows']
        self.assertEqual([r['container'] for r in rows if r['row_type']=='CONTAINER'][-1],'SYN-CONT-A')
    def test_unreadable_container_is_omitted_not_guessed(self):
        self.add_container('SYN-CONT-0','2026-08-01')
        self.scene.extra_containers['SYN-CONT-0'].company='SYN-COMPANY-B'
        rows=self.master()['rows']
        self.assertNotIn('SYN-CONT-0',[r['container'] for r in rows])
    def test_invalid_debtor_rejected_and_supplier_denied(self):
        for debtor in ('',' ',None,'x'*141):
            with self.subTest(debtor=debtor),self.assertRaises(self.f.ValidationError):self.master(debtor)
        self.scene.roles={'Fresko Accounts','Fresko Supplier Viewer'}
        with self.assertRaises(self.f.PermissionError):self.master()
    def test_master_csv_is_recomputed_and_formula_safe(self):
        out=self.m.export_debtor_master_csv('SYN-CUST-1')
        self.assertTrue(out['filename'].startswith('fresko_debtor_master_'))
        rows=list(csv.DictReader(io.StringIO(out['content'].lstrip('\ufeff'))))
        self.assertEqual(rows[-1]['row_type'],'DEBTOR_GRAND_TOTAL')
        self.assertEqual(rows[-1]['outstanding_amount'],'18000.00')

class SaleSheetTest(unittest.TestCase):
    """Shareable container sale sheet: approved FINAL lines by debtor, UNKNOWN never zero."""
    report = RealSourceReportingTest.report
    def setUp(self):
        RealSourceReportingTest.setUp(self)
        self.scene.container.lots=[item(name='CH-A',lot_no='LOT-A',count_size='100 Count',uom='Box',inward_qty=80),
                                   item(name='CH-B',lot_no='LOT-B',count_size='120 Count',uom='Box',inward_qty=40)]
        def line(key,lot,qty,rate,amount=None,price='FINAL'):
            return {'line_key':key,'container_lot':lot,'lot_state':'KNOWN','qty_state':'KNOWN','qty':qty,'uom':'Box',
                    'rate':rate,'price_state':price,'amount':amount if amount is not None or rate is None else str(Decimal(qty)*Decimal(rate))}
        self.line=line
        self.scene.commercial_view['sales']=[
            {'name':'SYN-SALE-A','company':'SYN-COMPANY-A','container':'SYN-CONT-1','status':'APPROVED',
             'customer':'SYN-AGENT','sales_channel':'SELLING_AGENT','end_buyer':'SYN-BUYER-1','currency':'INR',
             'source_evidence':'SYN-EVID-A','lines':[line('L1','CH-B','10','300'),line('L2','CH-A','20','310')]},
            {'name':'SYN-SALE-B','company':'SYN-COMPANY-A','container':'SYN-CONT-1','status':'APPROVED',
             'customer':'SYN-DIRECT','sales_channel':'DIRECT','end_buyer':None,'currency':'INR',
             'source_evidence':'SYN-EVID-B','lines':[line('L1','CH-A','5','400')]},
            {'name':'SYN-SALE-OLD','company':'SYN-COMPANY-A','container':'SYN-CONT-1','status':'SUPERSEDED',
             'customer':'SYN-AGENT','currency':'INR','source_evidence':'SYN-EVID-O','lines':[line('L1','CH-A','99','1')]}]
    def sheet(self):return self.report('sale_sheet')
    def rows(self,row_type,debtor=None,result=None):
        return [r for r in (result or self.sheet())['rows'] if r['row_type']==row_type and (debtor is None or r['debtor']==debtor)]
    def test_lines_grouped_by_debtor_with_subtotals_and_container_total(self):
        result=self.sheet()
        self.assertTrue(result['read_only'])
        self.assertIn('sale_sheet',self.m.get_report_context()['supported_reports'])
        self.assertEqual([(r['row_type'],r['debtor']) for r in result['rows']],
                         [('SALE_LINE','SYN-AGENT'),('SALE_LINE','SYN-AGENT'),('DEBTOR_SUBTOTAL','SYN-AGENT'),
                          ('SALE_LINE','SYN-DIRECT'),('DEBTOR_SUBTOTAL','SYN-DIRECT'),('CONTAINER_TOTAL',None)])
        agent=self.rows('DEBTOR_SUBTOTAL','SYN-AGENT',result)[0]
        self.assertEqual((agent['qty'],agent['amount'],agent['rate'],agent['state']),('30','9200.00','306.67','FINAL'))
        total=self.rows('CONTAINER_TOTAL',result=result)[0]
        self.assertEqual((total['qty'],total['amount'],total['state']),('35','11200.00','FINAL'))
    def test_line_carries_lot_count_rate_and_end_buyer(self):
        first=self.rows('SALE_LINE','SYN-AGENT')[0]
        self.assertEqual((first['lot'],first['count_size'],first['qty'],first['rate'],first['amount']),
                         ('LOT-A','100 Count','20','310','6200.00'))
        self.assertEqual((first['sales_channel'],first['end_buyer']),('SELLING_AGENT','SYN-BUYER-1'))
    def test_superseded_sales_never_appear(self):
        self.assertNotIn('SYN-SALE-OLD',json.dumps(self.sheet()['rows']))
    def test_rates_pending_makes_totals_unknown_not_zero(self):
        self.scene.commercial_view['sales'][0]['lines'].append(self.line('L3','CH-A','7',None,price='UNKNOWN'))
        result=self.sheet()
        pending=[r for r in self.rows('SALE_LINE','SYN-AGENT',result) if r['state']=='RATES_PENDING'][0]
        self.assertEqual(pending['qty'],'7');self.assertIsNone(pending['amount']);self.assertIsNone(pending['rate'])
        agent=self.rows('DEBTOR_SUBTOTAL','SYN-AGENT',result)[0]
        self.assertIsNone(agent['amount']);self.assertEqual(agent['qty'],'37');self.assertEqual(agent['state'],'RATES_PENDING')
        self.assertIsNone(self.rows('CONTAINER_TOTAL',result=result)[0]['amount'])
        self.assertEqual(self.rows('DEBTOR_SUBTOTAL','SYN-DIRECT',result)[0]['amount'],'2000.00')
        self.assertTrue(any('never zero' in w for w in result['warnings']))
    def test_unapproved_sale_is_listed_but_not_counted(self):
        self.scene.commercial_view['sales'][1]['status']='VERIFIED'
        direct=self.rows('DEBTOR_SUBTOTAL','SYN-DIRECT')[0]
        self.assertIsNone(direct['amount']);self.assertEqual(direct['state'],'NOT_APPROVED')
    def test_amount_not_equal_qty_times_rate_fails_closed(self):
        self.scene.commercial_view['sales'][1]['lines'][0]['amount']='2100.00'
        result=self.sheet()
        line=self.rows('SALE_LINE','SYN-DIRECT',result)[0]
        self.assertEqual(line['state'],'REVIEW_AMOUNT_MISMATCH');self.assertIsNone(line['amount'])
        self.assertIsNone(self.rows('DEBTOR_SUBTOTAL','SYN-DIRECT',result)[0]['amount'])
    def test_unknown_debtor_is_grouped_last_and_flagged(self):
        self.scene.commercial_view['sales'][1]['customer']=None
        result=self.sheet()
        self.assertEqual(result['rows'][-2]['debtor'],'UNKNOWN');self.assertEqual(result['rows'][-2]['state'],'DEBTOR_UNKNOWN')
        self.assertIsNone(result['rows'][-2]['amount'])
    def test_foreign_lot_is_not_resolved(self):
        self.scene.commercial_view['sales'][1]['lines'][0]['container_lot']='FOREIGN'
        line=self.rows('SALE_LINE','SYN-DIRECT')[0]
        self.assertIsNone(line['lot']);self.assertIsNone(line['count_size'])
    def test_foreign_company_sale_denied(self):
        self.scene.commercial_view['sales'][0]['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.sheet()
    def test_shareable_pdf_columns_hide_internal_ids(self):
        result=self.sheet()
        self.assertTrue(set(result['pdf_columns'])<=set(result['columns']))
        for hidden in ('sale','line_key','source_references','company'):
            self.assertNotIn(hidden,result['pdf_columns'])
    def test_csv_recomputes_and_totals_add_up(self):
        rows=list(csv.DictReader(io.StringIO(self.m.export_report_csv('sale_sheet','SYN-CONT-1')['content'].lstrip('\ufeff'))))
        lines=sum((Decimal(r['amount']) for r in rows if r['row_type']=='SALE_LINE'),Decimal(0))
        self.assertEqual(lines,Decimal(rows[-1]['amount']))

class PaymentSheetTest(unittest.TestCase):
    """Numbered receipt register for one debtor: splits, set-offs, control totals."""
    def setUp(self):
        RealSourceReportingTest.setUp(self)
        s=self.scene
        s.extra_containers['SYN-CONT-2']=item(name='SYN-CONT-2',company='SYN-COMPANY-A',container_no='SYNX7654321',arrival_date=None,lots=[])
        s.sale_containers={'SYN-SALE-1':'SYN-CONT-1','SYN-SALE-9':'SYN-CONT-2'}
        def receipt(name,at,ref,channel='BANK',rail='RTGS'):
            return item(name=name,effective_at=at,payment_channel=channel,rail=rail,source_classification='RTGS_NEFT',
                        bank_reference=ref,payer_raw='SYN-PAYER',currency='INR')
        s.receipts=[receipt('SYN-COLL-B','2026-09-21 10:00:00','REF-B'),receipt('SYN-COLL-A','2026-09-20 10:00:00','REF-A')]
        def position(name,amount,allocs,bank_state='BANK_CLEARED',status='APPROVED'):
            return {'exists':True,'company':'SYN-COMPANY-A','name':name,'status':status,'amount':amount,'amount_state':'KNOWN',
                    'currency':'INR','bank_state':bank_state,'is_bank_cleared':bank_state=='BANK_CLEARED',
                    'is_bank_pending':bank_state!='BANK_CLEARED','is_cash_received':False,'as_of':'2026-09-25 23:59:59',
                    'allocations':allocs}
        self.position=position
        s.positions['SYN-COLL-A']=position('SYN-COLL-A','10000.00',[{'allocation_type':'SALE','sale':'SYN-SALE-1','amount':'6000.00'},
                                                                  {'allocation_type':'SALE','sale':'SYN-SALE-9','amount':'4000.00'}])
        s.positions['SYN-COLL-B']=position('SYN-COLL-B','5000.00',[{'allocation_type':'SALE','sale':'SYN-SALE-9','amount':'3000.00'}],
                                           bank_state='AUTHORIZATION_INPROCESS')
        s.customer_view['adjustments']=[{'name':'SYN-ADJ-1','adjustment_type':'CUSTOMER_PAID_EXPENSE_SETOFF','amount':'2000.00',
                                         'unapplied_amount':'500.00','currency':'INR'}]
    def sheet(self,debtor='SYN-CUST-1',as_of=None):return self.m.execute_payment_sheet(debtor,as_of)
    def receipts(self,result=None):return [r for r in (result or self.sheet())['rows'] if r['row_type']=='RECEIPT']
    def test_receipts_numbered_by_date_with_container_splits(self):
        result=self.sheet()
        self.assertTrue(result['read_only']);self.assertEqual(result['report'],'payment_sheet')
        first,second=self.receipts(result)
        self.assertEqual((first['entry_no'],first['reference'],first['mode']),(1,'REF-A','BANK / RTGS'))
        self.assertEqual(first['allocated_to'],'SYNX1234567: 6000.00; SYNX7654321: 4000.00')
        self.assertEqual((first['unallocated_amount'],first['state']),('0.00','BANK_CLEARED'))
        self.assertEqual((second['entry_no'],second['state'],second['unallocated_amount']),(2,'SLIP_BANK_PENDING','2000.00'))
        self.assertIn(('get_list','Fresko Collection',(('company','SYN-COMPANY-A'),('customer','SYN-CUST-1'),('direction','INFLOW'))),self.scene.calls)
    def test_setoff_and_control_totals(self):
        rows=self.sheet()['rows']
        setoff=next(r for r in rows if r['row_type']=='SETOFF')
        self.assertEqual((setoff['mode'],setoff['amount'],setoff['allocated_amount']),('CUSTOMER_PAID_EXPENSE_SETOFF','2000.00','1500.00'))
        total=next(r for r in rows if r['row_type']=='RECEIPTS_TOTAL')
        self.assertEqual((total['entry_no'],total['amount'],total['allocated_amount'],total['unallocated_amount']),(2,'15000.00','13000.00','2000.00'))
        grand=rows[-1]
        self.assertEqual(grand['row_type'],'PAYMENTS_GRAND_TOTAL')
        self.assertEqual((grand['amount'],grand['allocated_amount'],grand['unallocated_amount']),('17000.00','14500.00','2500.00'))
    def test_unapproved_receipt_listed_not_counted(self):
        self.scene.positions['SYN-COLL-B']['status']='VERIFIED'
        rows=self.sheet()['rows']
        self.assertEqual(self.receipts({'rows':rows})[1]['state'],'AWAITING_APPROVAL')
        self.assertEqual(next(r for r in rows if r['row_type']=='RECEIPTS_TOTAL')['amount'],'10000.00')
    def test_unknown_amount_makes_totals_unknown(self):
        self.scene.positions['SYN-COLL-B'].update(amount=None,amount_state='UNKNOWN',allocations=[])
        result=self.sheet()
        total=next(r for r in result['rows'] if r['row_type']=='RECEIPTS_TOTAL')
        self.assertIsNone(total['amount']);self.assertIsNone(total['unallocated_amount'])
        self.assertIsNone(result['rows'][-1]['amount'])
        self.assertTrue(any('never zero' in w for w in result['warnings']))
    def test_superseded_receipt_and_future_receipt_are_left_out(self):
        self.scene.positions['SYN-COLL-B']={'exists':False}
        self.assertEqual([r['source_references'] for r in self.receipts()],['SYN-COLL-A'])
        self.scene.positions['SYN-COLL-B']=self.position('SYN-COLL-B','5000.00',[])
        self.assertEqual([r['source_references'] for r in self.receipts(self.sheet(as_of='2026-09-20'))],['SYN-COLL-A'])
    def test_unreadable_container_split_is_not_visible(self):
        self.scene.extra_containers['SYN-CONT-2'].company='SYN-COMPANY-B'
        result=self.sheet()
        self.assertIn('NOT_VISIBLE: 4000.00',self.receipts(result)[0]['allocated_to'])
        self.assertNotIn('SYNX7654321',json.dumps(result['rows']))
    def test_foreign_company_receipt_denied(self):
        self.scene.positions['SYN-COLL-A']['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.sheet()
    def test_no_receipts_row_and_input_validation(self):
        self.scene.receipts=[];self.scene.customer_view['adjustments']=[]
        self.assertEqual([r['row_type'] for r in self.sheet()['rows']],['NO_RECEIPTS'])
        for debtor in ('',None,'x'*141):
            with self.subTest(debtor=debtor),self.assertRaises(self.f.ValidationError):self.sheet(debtor)
        self.scene.roles={'Fresko Accounts','Fresko Supplier Viewer'}
        with self.assertRaises(self.f.PermissionError):self.sheet()
    def test_pdf_columns_are_a_subset_and_csv_reconciles(self):
        result=self.sheet()
        self.assertTrue(set(result['pdf_columns'])<=set(result['columns']))
        rows=list(csv.DictReader(io.StringIO(self.m.export_payment_sheet_csv('SYN-CUST-1')['content'].lstrip('\ufeff'))))
        receipts=sum((Decimal(r['amount']) for r in rows if r['row_type']=='RECEIPT'),Decimal(0))
        self.assertEqual(receipts,Decimal(next(r for r in rows if r['row_type']=='RECEIPTS_TOTAL')['amount']))

class ExpenseSheetTest(unittest.TestCase):
    """Container expense sheet: approved bills count; pending ones keep totals UNKNOWN, never zero."""
    report = RealSourceReportingTest.report
    def setUp(self):
        RealSourceReportingTest.setUp(self)
    def expense(self,name,category,amount,status='APPROVED',paid_by='FRESKO',setoff_status=None,at='2026-09-21 10:00:00'):
        self.scene.expense_view['expenses'].append({
            'name':name,'status':status,'expense_category':category,'payee':'SYN-PAYEE','bill_reference':'SYN-BILL-'+name,
            'incurred_at':at,'paid_by':paid_by,'paid_by_customer':'SYN-CUST-1' if paid_by!='FRESKO' else None,
            'setoff_adjustment':'SYN-ADJ-1' if paid_by!='FRESKO' else None,'setoff_status':setoff_status,
            'amount':amount,'currency':'INR','evidence':'SYN-EVID-'+name})
    def rows(self,row_type,as_of=None):
        return [r for r in self.report('expense_sheet',as_of)['rows'] if r['row_type']==row_type]
    def test_approved_bills_total_by_category_paid_by_and_container(self):
        self.expense('E3','TRANSPORT','1500.00')
        self.expense('E1','CUSTOMS_DUTY','25000.00')
        self.expense('E2','CLEARING_AGENT','4000.50',paid_by='DEBTOR_ON_BEHALF',setoff_status='APPROVED')
        result=self.report('expense_sheet')
        lines=[r for r in result['rows'] if r['row_type']=='EXPENSE_LINE']
        self.assertEqual([r['category'] for r in lines],['CUSTOMS_DUTY','CLEARING_AGENT','TRANSPORT'])
        self.assertTrue(all(r['state']=='FINAL' for r in lines))
        self.assertEqual({r['paid_by']:r['amount'] for r in self.rows('PAID_BY_TOTAL')},{'FRESKO':'26500.00','DEBTOR_ON_BEHALF':'4000.50'})
        self.assertEqual(self.rows('EXPENSES_TOTAL')[0]['amount'],'30500.50')
        self.assertEqual(result['source_authority'],'Fresko Money approved container expenses')
        self.assertIn('payee',result['pdf_columns'])
        self.assertNotIn('expense',result['pdf_columns'])
    def test_pending_bill_listed_but_totals_unknown_not_zero(self):
        self.expense('E1','CUSTOMS_DUTY','25000.00')
        self.expense('E2','CUSTOMS_DUTY','300.00',status='REVIEW_PENDING')
        self.expense('E3','FREIGHT','900.00')
        result=self.report('expense_sheet')
        by_cat={r['category']:r for r in self.rows('CATEGORY_TOTAL')}
        self.assertIsNone(by_cat['CUSTOMS_DUTY']['amount'])
        self.assertEqual(by_cat['CUSTOMS_DUTY']['state'],'AWAITING_APPROVAL')
        self.assertEqual(by_cat['FREIGHT']['amount'],'900.00')
        self.assertIsNone(self.rows('EXPENSES_TOTAL')[0]['amount'])
        self.assertTrue(any('await approval' in w for w in result['warnings']))
    def test_rejected_superseded_reversed_are_left_out(self):
        self.expense('E1','LABOUR','100.00')
        for name,status in (('E2','REJECTED'),('E3','SUPERSEDED'),('E4','REVERSED')):self.expense(name,'LABOUR','999.00',status=status)
        self.assertEqual([r['expense'] for r in self.rows('EXPENSE_LINE')],['E1'])
        self.assertEqual(self.rows('EXPENSES_TOTAL')[0]['amount'],'100.00')
    def test_debtor_paid_bill_without_active_setoff_is_flagged(self):
        self.expense('E1','CLEARING_AGENT','700.00',paid_by='DEBTOR_ON_BEHALF',setoff_status='REVERSED')
        result=self.report('expense_sheet')
        self.assertEqual(self.rows('EXPENSE_LINE')[0]['state'],'SETOFF_NOT_ACTIVE')
        self.assertEqual(self.rows('EXPENSES_TOTAL')[0]['amount'],'700.00')
        self.assertTrue(any('set-off' in w for w in result['warnings']))
    def test_no_expenses_is_not_zero_cost(self):
        result=self.report('expense_sheet')
        self.assertEqual(len(result['rows']),1)
        self.assertEqual(result['rows'][0]['state'],'NO_EXPENSES_RECORDED')
        self.assertIsNone(result['rows'][0]['amount'])
    def test_unreadable_amount_makes_totals_unknown(self):
        self.expense('E1','OTHER','abc')
        self.assertEqual(self.rows('EXPENSE_LINE')[0]['state'],'REVIEW_INVALID_VALUE')
        self.assertIsNone(self.rows('EXPENSES_TOTAL')[0]['amount'])
    def test_cutoff_passed_to_canonical_read(self):
        self.report('expense_sheet','2026-09-20')
        self.assertIn(('expenses','SYN-CONT-1','2026-09-20 23:59:59'),self.scene.calls)
    def test_foreign_company_view_denied(self):
        self.scene.expense_view['company']='SYN-COMPANY-B'
        with self.assertRaises(self.f.PermissionError):self.report('expense_sheet')
    def test_csv_export(self):
        self.expense('E1','CUSTOMS_DUTY','=1+1')
        rows=list(csv.DictReader(io.StringIO(self.m.export_report_csv('expense_sheet','SYN-CONT-1')['content'].lstrip('\ufeff'))))
        self.assertEqual(rows[0]['state'],'REVIEW_INVALID_VALUE')
        self.assertEqual(rows[0]['amount'],'UNKNOWN')


if __name__=='__main__':unittest.main()

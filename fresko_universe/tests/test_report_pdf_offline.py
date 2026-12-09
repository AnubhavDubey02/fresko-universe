"""Offline checks for branded PDF report exports (no Frappe, no wkhtmltopdf)."""
import base64
import importlib.util
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

SRC = pathlib.Path(__file__).resolve().parents[1] / 'fresko_universe' / 'report_pdf.py'


class ReportPdfOfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.images = pathlib.Path(self.tmp.name, 'public', 'images')
        self.images.mkdir(parents=True)
        (self.images / 'fresko-logo.svg').write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        self.rendered, self.calls = [], []
        frappe = types.ModuleType('frappe')
        frappe.whitelist = lambda *a, **k: (lambda fn: fn)
        frappe.get_app_path = lambda app, *parts: os.path.join(self.tmp.name, *parts)
        utils = types.ModuleType('frappe.utils')
        pdf = types.ModuleType('frappe.utils.pdf')

        def get_pdf(markup, options=None):
            self.rendered.append((markup, options))
            return b'%PDF-1.4 synthetic'
        pdf.get_pdf = get_pdf
        frappe.utils = utils
        utils.pdf = pdf
        self.Bad = type('Bad', (Exception,), {})
        engine = types.ModuleType('fresko_universe.reporting_engine')

        def bad():
            raise self.Bad()
        engine._bad = bad
        self.result = {'report': 'debtor_statement', 'company': 'SYN-CO', 'container': 'SYN-CONT', 'container_no': 'SYNX1',
                       'as_of': 'LIVE', 'status': 'COMPLETE', 'read_only': True, 'source_authority': 'Ledger',
                       'columns': ['row_type', 'debtor', 'outstanding_amount'],
                       'rows': [{'row_type': 'SALE', 'debtor': '<script>alert(1)</script>', 'outstanding_amount': None},
                                {'row_type': 'DEBTOR_TOTAL', 'debtor': 'SNS', 'outstanding_amount': '18000.00'}],
                       'warnings': ['Rates pending & <b>unknown</b>']}

        def execute_report(report, container, as_of=None):
            self.calls.append(('report', report, container, as_of))
            return self.result

        def execute_debtor_master(debtor, as_of=None):
            self.calls.append(('master', debtor, as_of))
            return dict(self.result, debtor=debtor)
        engine.execute_report = execute_report
        engine.execute_debtor_master = execute_debtor_master
        package = types.ModuleType('fresko_universe')
        package.__path__ = []
        package.reporting_engine = engine
        self.patch = patch.dict(sys.modules, {'frappe': frappe, 'frappe.utils': utils, 'frappe.utils.pdf': pdf,
                                              'fresko_universe': package, 'fresko_universe.reporting_engine': engine})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        spec = importlib.util.spec_from_file_location('fresko_report_pdf_under_test', SRC)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def markup(self):
        return self.rendered[-1][0]

    def test_pdf_is_recomputed_from_the_authorized_report(self):
        out = self.m.export_report_pdf('debtor_statement', 'SYN-CONT')
        self.assertEqual(self.calls, [('report', 'debtor_statement', 'SYN-CONT', None)])
        self.assertEqual(out['mime_type'], 'application/pdf')
        self.assertEqual(out['filename'], 'fresko_debtor_statement_SYN-CONT.pdf')
        self.assertTrue(out['read_only'])
        self.assertEqual(base64.b64decode(out['content_base64']), b'%PDF-1.4 synthetic')

    def test_owner_logo_is_preferred_in_header_and_watermark(self):
        (self.images / 'fresko-universal-logo.png').write_bytes(b'\x89PNG synthetic')
        self.m.export_report_pdf('debtor_statement', 'SYN-CONT')
        markup = self.markup()
        uri = 'data:image/png;base64,' + base64.b64encode(b'\x89PNG synthetic').decode()
        self.assertIn(f'class="logo" src="{uri}"', markup)
        self.assertIn(f'class="watermark" src="{uri}"', markup)

    def test_svg_fallback_until_the_owner_logo_is_added(self):
        self.m.export_report_pdf('debtor_statement', 'SYN-CONT')
        self.assertIn('data:image/svg+xml;base64,', self.markup())

    def test_report_text_is_escaped_and_unknown_is_explicit(self):
        self.m.export_report_pdf('debtor_statement', 'SYN-CONT')
        markup = self.markup()
        self.assertNotIn('<script>', markup)
        self.assertIn('&lt;script&gt;', markup)
        self.assertNotIn('<b>unknown</b>', markup)
        self.assertIn('<td class="unknown">UNKNOWN</td>', markup)
        self.assertIn('<tr class="total">', markup)

    def test_non_read_only_result_is_refused(self):
        self.result['read_only'] = False
        with self.assertRaises(self.Bad):
            self.m.export_report_pdf('debtor_statement', 'SYN-CONT')
        self.assertEqual(self.rendered, [])

    def test_debtor_master_pdf_and_safe_filename(self):
        out = self.m.export_debtor_master_pdf('SNS / Agent')
        self.assertEqual(self.calls, [('master', 'SNS / Agent', None)])
        self.assertEqual(out['filename'], 'fresko_debtor_master_SNS___Agent.pdf')
        self.assertIn('Debtor SNS / Agent', self.markup())

    def test_pdf_columns_narrow_the_shared_sheet_and_cannot_add_fields(self):
        self.result['report'] = 'sale_sheet'
        self.result['columns'] = ['row_type', 'debtor', 'sale', 'outstanding_amount']
        self.result['rows'][1]['row_type'] = 'DEBTOR_SUBTOTAL'
        self.result['rows'][0]['sale'] = 'SYN-INTERNAL-ID'
        self.result['pdf_columns'] = ['row_type', 'debtor', 'outstanding_amount', 'secret_field']
        self.m.export_report_pdf('sale_sheet', 'SYN-CONT')
        markup = self.markup()
        self.assertIn('<h1>Sale sheet</h1>', markup)
        self.assertNotIn('SYN-INTERNAL-ID', markup)
        self.assertNotIn('secret', markup)
        self.assertIn('<tr class="total">', markup)


if __name__ == '__main__':
    unittest.main()

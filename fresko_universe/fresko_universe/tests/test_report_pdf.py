"""Bench gate: branded report PDFs render through Frappe's real PDF engine.

Run with ``bench --site <site> run-tests --app fresko_universe --module
fresko_universe.tests.test_report_pdf``.
"""
from __future__ import annotations

import base64

from frappe.tests.utils import FrappeTestCase

from fresko_universe import report_pdf


class TestBrandedReportPdf(FrappeTestCase):
    def test_branded_report_renders_a_real_pdf_with_logo(self):
        self.assertTrue(report_pdf.logo_data_uri(), "A Fresko logo asset must ship with the app")
        result = {
            'company': 'Synthetic Company', 'as_of': 'LIVE', 'status': 'COMPLETE', 'read_only': True,
            'source_authority': 'Synthetic ledger', 'columns': ['row_type', 'debtor', 'outstanding_amount'],
            'rows': [{'row_type': 'SALE', 'debtor': 'Synthetic Agent', 'outstanding_amount': None},
                     {'row_type': 'DEBTOR_TOTAL', 'debtor': 'Synthetic Agent', 'outstanding_amount': '1000.00'}],
            'warnings': ['Synthetic warning'],
        }
        out = report_pdf._pdf_file(result, report='debtor_statement', title='Debtor statement',
                                   subject='Container SYN', identity='SYN')
        pdf = base64.b64decode(out['content_base64'])
        self.assertTrue(pdf.startswith(b'%PDF'), "Frappe did not produce a PDF")
        self.assertEqual(out['mime_type'], 'application/pdf')
        self.assertTrue(out['read_only'])

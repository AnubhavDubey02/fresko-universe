"""Branded, read-only PDF exports of Fresko reports.

The PDF is rendered server-side from the same authorized report the screen shows;
callers never supply rows. Every page carries the Fresko Universal logo in the
header and as a faint watermark. UNKNOWN stays UNKNOWN, never zero.
"""
from __future__ import annotations

import base64
import html
import re

import frappe

from fresko_universe import reporting_engine as engine

# The owner-supplied logo is preferred; the original SVG mark is the fallback.
LOGO_FILES = (("fresko-universal-logo.png", "image/png"), ("fresko-logo.svg", "image/svg+xml"))
MAX_PDF_BYTES = 5_000_000
TITLES = {
    'container_stock': 'Container stock',
    'sales': 'Sales',
    'receivables': 'Receivables',
    'debtor_statement': 'Debtor statement',
    'debtor_master': 'Debtor statement - all containers',
    'sale_sheet': 'Sale sheet',
    'payment_sheet': 'Payment sheet - receipts and splits',
    'expense_sheet': 'Expense sheet',
}
TOTAL_ROWS = {'TOTAL', 'CURRENCY_TOTAL', 'DEBTOR_TOTAL', 'DEBTOR_GRAND_TOTAL', 'DEBTOR_SUBTOTAL', 'CONTAINER_TOTAL',
              'RECEIPTS_TOTAL', 'SETOFFS_TOTAL', 'PAYMENTS_GRAND_TOTAL', 'CATEGORY_TOTAL', 'PAID_BY_TOTAL', 'EXPENSES_TOTAL'}
FOOTNOTE = ('Read-only ledger report. UNKNOWN is not zero. CLEARED means covered on bank slips '
            '(bank pending); SETTLED means bank-cleared or cash-declared.')


def logo_data_uri():
    for name, mime in LOGO_FILES:
        path = frappe.get_app_path('fresko_universe', 'public', 'images', name)
        try:
            with open(path, 'rb') as handle:
                data = handle.read()
        except OSError:
            continue
        if data:
            return f"data:{mime};base64," + base64.b64encode(data).decode('ascii')
    return None


def _cell(value):
    return 'UNKNOWN' if value is None or value == '' else str(value)


def render_html(result, *, title, subject):
    esc = html.escape
    logo = logo_data_uri()
    logo_img = f'<img class="logo" src="{logo}" alt="Fresko Universal"/>' if logo else ''
    watermark = f'<img class="watermark" src="{logo}" alt=""/>' if logo else ''
    # A report may name a shorter, shareable column set; it must be a subset of its columns.
    columns = [c for c in result.get('pdf_columns') or result['columns'] if c in result['columns']]
    head = ''.join(f'<th>{esc(c.replace("_", " "))}</th>' for c in columns)
    body = []
    for row in result['rows']:
        cls = ' class="total"' if row.get('row_type') in TOTAL_ROWS else ''
        cells = ''.join(
            f'<td class="unknown">UNKNOWN</td>' if row.get(c) in (None, '') else f'<td>{esc(_cell(row.get(c)))}</td>'
            for c in columns)
        body.append(f'<tr{cls}>{cells}</tr>')
    warnings = ''.join(f'<li>{esc(str(w))}</li>' for w in result.get('warnings') or [])
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"/><style>
body{{font-family:Helvetica,Arial,sans-serif;font-size:8.5px;color:#14261c;margin:0}}
.watermark{{position:fixed;top:28%;left:30%;width:40%;opacity:0.07;z-index:-1}}
header{{display:flex;align-items:center;border-bottom:2px solid #b8902c;padding-bottom:6px;margin-bottom:8px}}
.logo{{height:58px;margin-right:14px}}
h1{{font-size:15px;margin:0;color:#0f4d2a}}
.meta{{font-size:9px;color:#333;margin-top:3px}}
table{{width:100%;border-collapse:collapse;page-break-inside:auto}}
tr{{page-break-inside:avoid}}
th{{background:#0f4d2a;color:#fff;text-align:left;padding:3px;font-size:8px}}
td{{border-bottom:1px solid #ddd;padding:3px;vertical-align:top}}
tr.total td{{font-weight:bold;background:#f6efd9}}
td.unknown{{color:#9a5b00;font-style:italic}}
.notes{{margin-top:8px;font-size:8px;color:#444}}
</style></head><body>{watermark}
<header>{logo_img}<div><h1>{esc(title)}</h1>
<div class="meta">{esc(str(result.get('company') or ''))} &middot; {esc(subject)} &middot; As of {esc(str(result.get('as_of') or 'LIVE'))} &middot; {esc(str(result.get('status') or ''))}</div>
<div class="meta">Source: {esc(str(result.get('source_authority') or ''))}</div></div></header>
<table><thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>
<div class="notes"><p>{esc(FOOTNOTE)}</p><ul>{warnings}</ul></div>
</body></html>"""


def _pdf_file(result, *, report, title, subject, identity):
    if result.get('read_only') is not True:
        engine._bad()
    from frappe.utils.pdf import get_pdf
    pdf = get_pdf(render_html(result, title=title, subject=subject),
                  {'orientation': 'Landscape', 'page-size': 'A4', 'footer-right': 'Page [page] of [topage]',
                   'footer-font-size': '7'})
    if not pdf or len(pdf) > MAX_PDF_BYTES:
        engine._bad()
    filename_id = re.sub(r'[^A-Za-z0-9_.-]', '_', identity)
    return {'filename': f"fresko_{report}_{filename_id}.pdf", 'mime_type': 'application/pdf',
            'content_base64': base64.b64encode(pdf).decode('ascii'), 'as_of': result['as_of'],
            'rows': len(result['rows']), 'read_only': True}


@frappe.whitelist()
def export_report_pdf(report: str, container: str, as_of: str | None = None):
    """Authorized export recomputes server-side; caller never supplies report rows."""
    result = engine.execute_report(report, container, as_of)
    subject = f"Container {result.get('container_no') or result.get('container')}"
    return _pdf_file(result, report=report, title=TITLES.get(report, report), subject=subject, identity=container)


@frappe.whitelist()
def export_debtor_master_pdf(debtor: str, as_of: str | None = None):
    result = engine.execute_debtor_master(debtor, as_of)
    return _pdf_file(result, report='debtor_master', title=TITLES['debtor_master'],
                     subject=f"Debtor {result.get('debtor')}", identity=debtor)


@frappe.whitelist()
def export_payment_sheet_pdf(debtor: str, as_of: str | None = None):
    result = engine.execute_payment_sheet(debtor, as_of)
    return _pdf_file(result, report='payment_sheet', title=TITLES['payment_sheet'],
                     subject=f"Debtor {result.get('debtor')}", identity=debtor)

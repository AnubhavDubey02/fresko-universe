"""Bench gates for selling-agent rate sheets (owner decision 2026-12-08).

The agent reports rates; Fresko proposes them in one sheet per Container. Rates
stay PROPOSED until Accounts verify and an Approver approves each corrected Sale.

Run with ``bench --site <site> run-tests --app fresko_universe --module
fresko_universe.tests.test_rate_sheet``.
"""
from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase

from fresko_universe import commercial
from fresko_universe.tests.test_commercial_sale import SALE, CommercialSaleFixtures
from fresko_universe.tests.utils import make_container


class TestRateSheet(CommercialSaleFixtures, FrappeTestCase):
    def setUp(self):
        super().setUp()
        self.sheet_evidence = self._evidence("agent rate sheet")

    def _sheet(self, rows, *, event="rate-sheet", container=None, evidence=None, user=None):
        frappe.set_user(user or self.maker)
        return commercial.propose_rate_sheet(
            container=(container or self.container).name, evidence=(evidence or self.sheet_evidence).name,
            source_event_id=f"{self.token}:{event}", reason="Agent rate sheet received", rows=rows)

    def _row(self, sale, rate, line_key="source-1"):
        return {"sale": sale.name, "line_key": line_key, "rate": rate, "expected_version": sale.version}

    def _projection(self, name):
        frappe.set_user(self.accounts)
        return commercial.get_sale_as_of(name, "2099-12-31 23:59:59")

    def _approve_correction(self, name):
        frappe.set_user(self.accounts)
        commercial.verify_sale(name)
        frappe.set_user(self.approver)
        commercial.approve_sale(name)

    def _corrections(self, sale):
        return frappe.get_all(SALE, filters={"supersedes": sale.name}, pluck="name")

    def test_sheet_rates_stay_proposed_until_approved_then_become_final(self):
        sale = self._approve_sale(self._create())
        result = self._sheet([self._row(sale, "900")])
        self.assertTrue(result["approval_required"])
        [entry] = result["sales"]
        self.assertEqual(entry["status"], "REVIEW_PENDING")
        sale.reload()
        self.assertEqual(sale.status, "APPROVED")
        self.assertFalse(sale.superseded_by)
        pending = self._projection(entry["rate_correction"])
        self.assertEqual(pending["lines"][0]["price_state"], "PROPOSED")
        self._approve_correction(entry["rate_correction"])
        final = self._projection(entry["rate_correction"])
        self.assertEqual(final["lines"][0]["price_state"], "FINAL")
        self.assertEqual(final["lines"][0]["rate"], "900")
        self.assertEqual(final["lines"][0]["evidence"], self.sheet_evidence.name)
        sale.reload()
        self.assertEqual(sale.status, "SUPERSEDED")

    def test_one_sheet_covers_many_sales_and_leaves_unlisted_lines_untouched(self):
        first = self._approve_sale(self._create(lines=[self._line(ref="1"), self._line(ref="2", lot="42074", rate="500")]))
        second = self._approve_sale(self._create(event="sale-2"))
        result = self._sheet([self._row(first, "910"), self._row(second, "920")])
        self.assertEqual({e["sale"] for e in result["sales"]}, {first.name, second.name})
        correction = frappe.get_doc(SALE, next(e["rate_correction"] for e in result["sales"] if e["sale"] == first.name))
        rates = {line.line_key: line.rate for line in correction.lines}
        self.assertEqual(rates, {"source-1": "910", "source-2": "500"})

    def test_invalid_row_writes_nothing_for_any_sale(self):
        first = self._approve_sale(self._create())
        second = self._approve_sale(self._create(event="sale-2"))
        with self.assertRaises(frappe.ValidationError):
            self._sheet([self._row(first, "900"), self._row(second, "900", line_key="no-such-line")])
        self.assertFalse(self._corrections(first))
        self.assertFalse(self._corrections(second))

    def test_stale_sale_version_is_rejected_before_any_write(self):
        sale = self._approve_sale(self._create())
        row = self._row(sale, "900")
        row["expected_version"] = int(sale.version) + 5
        with self.assertRaisesRegex(frappe.ValidationError, "STALE_VERSION"):
            self._sheet([row])
        self.assertFalse(self._corrections(sale))

    def test_sale_from_another_container_is_rejected(self):
        sale = self._approve_sale(self._create())
        other = make_container(self.masters, container_no=f"RATE-OTHER-{self.token}", inward_qty=10)
        other_evidence = self._evidence("other sheet", container=other)
        with self.assertRaises(frappe.ValidationError):
            self._sheet([self._row(sale, "900")], container=other, evidence=other_evidence)
        self.assertFalse(self._corrections(sale))

    def test_evidence_from_another_container_is_rejected(self):
        sale = self._approve_sale(self._create())
        other = make_container(self.masters, container_no=f"RATE-EV-{self.token}", inward_qty=10)
        with self.assertRaises(frappe.ValidationError):
            self._sheet([self._row(sale, "900")], evidence=self._evidence("wrong container", container=other))
        self.assertFalse(self._corrections(sale))

    def test_redelivered_sheet_replays_and_changed_numbers_conflict(self):
        sale = self._approve_sale(self._create())
        row = self._row(sale, "900")
        first = self._sheet([dict(row)])
        again = self._sheet([dict(row)])
        self.assertEqual(again["sales"][0]["rate_correction"], first["sales"][0]["rate_correction"])
        self.assertTrue(again["sales"][0]["replayed"])
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            self._sheet([dict(row, rate="950")])
        self.assertEqual(len(self._corrections(sale)), 1)

    def test_only_a_maker_can_propose_a_rate_sheet(self):
        sale = self._approve_sale(self._create())
        for user in (self.accounts, self.approver):
            with self.subTest(user=user), self.assertRaises(frappe.PermissionError):
                self._sheet([self._row(sale, "900")], user=user)
        self.assertFalse(self._corrections(sale))

"""Bench gates for the SNS selling-agent channel (owner decision 2026-12-08).

SNS sells Fresko stock to its own buyers and pays Fresko for what it sold, so on
an agent Sale the debtor is the selling agent and the end buyer is context only.

Run with ``bench --site <site> run-tests --app fresko_universe --module
fresko_universe.tests.test_sales_channel``.
"""
from __future__ import annotations

import frappe
from frappe.tests.utils import FrappeTestCase

from fresko_universe import commercial
from fresko_universe.tests.test_commercial_sale import ALIAS, SALE, CommercialSaleFixtures


class TestSellingAgentChannel(CommercialSaleFixtures, FrappeTestCase):
    def setUp(self):
        super().setUp()
        self.agent = self._customer("SNS Agent")

    def _agent_sale(self, **changes):
        return self._create(sales_channel="SELLING_AGENT", selling_agent=self.agent, **changes)

    def test_agent_sale_debtor_is_the_agent_and_buyer_is_context(self):
        mapping = self._approve_mapping(self._mapping())
        sale = self._agent_sale()
        self.assertEqual(sale.sales_channel, "SELLING_AGENT")
        self.assertEqual(sale.selling_agent, self.agent)
        self.assertEqual(sale.customer, self.agent)
        self.assertEqual(sale.end_buyer, self.customer)
        self.assertEqual(sale.alias_mapping, mapping.name)
        self.assertEqual(sale.raw_party_alias, f"Raw Buyer {self.token}")
        sale = self._approve_sale(sale)
        self.assertEqual(sale.customer, self.agent)

    def test_unresolved_end_buyer_keeps_agent_debtor_and_does_not_block(self):
        sale = self._agent_sale(raw_party_alias=f"Unmapped Buyer {self.token}")
        self.assertEqual(sale.customer, self.agent)
        self.assertFalse(sale.end_buyer)
        self.assertFalse(self._exceptions(sale, "ALIAS_UNRESOLVED"))
        self.assertFalse(self._exceptions(sale, "PARTY_UNKNOWN"))

    def test_buyer_alias_approved_later_fills_end_buyer_only(self):
        sale = self._approve_sale(self._agent_sale())
        approved_version = sale.version
        mapping = self._approve_mapping(self._mapping())
        sale.reload()
        self.assertEqual(sale.customer, self.agent)
        self.assertEqual(sale.end_buyer, self.customer)
        self.assertEqual(sale.alias_mapping, mapping.name)
        self.assertEqual(sale.status, "APPROVED")
        self.assertGreater(sale.version, approved_version)

    def test_end_buyer_remap_does_not_reopen_agent_sale_or_change_debtor(self):
        first = self._approve_mapping(self._mapping())
        sale = self._approve_sale(self._agent_sale())
        remap = self._mapping(customer=self.second_customer, event="alias-remap",
                              supersedes=first.name, reason="Buyer identity corrected")
        self._approve_mapping(remap)
        sale.reload()
        self.assertEqual(sale.status, "APPROVED")
        self.assertEqual(sale.customer, self.agent)
        self.assertEqual(sale.end_buyer, self.second_customer)
        self.assertEqual(sale.alias_mapping, remap.name)
        self.assertFalse(self._exceptions(sale, "ALIAS_CONFLICT"))
        self.assertEqual(frappe.db.get_value(ALIAS, first.name, "status"), "SUPERSEDED")

    def test_direct_sale_is_unchanged_and_buyer_is_debtor(self):
        self._approve_mapping(self._mapping())
        sale = self._create()
        self.assertEqual(sale.sales_channel, "DIRECT")
        self.assertFalse(sale.selling_agent)
        self.assertFalse(sale.end_buyer)
        self.assertEqual(sale.customer, self.customer)

    def test_direct_payload_hash_is_unchanged_by_the_channel_feature(self):
        # DIRECT payloads carry no channel keys, so legacy replays hash identically.
        sale = self._create()
        payload = frappe.parse_json(sale.source_payload)
        self.assertNotIn("sales_channel", payload)
        self.assertNotIn("selling_agent", payload)
        agent_sale = self._agent_sale(event="agent-sale")
        agent_payload = frappe.parse_json(agent_sale.source_payload)
        self.assertEqual(agent_payload["sales_channel"], "SELLING_AGENT")
        self.assertEqual(agent_payload["selling_agent"], self.agent)

    def test_invalid_channel_inputs_are_rejected(self):
        with self.assertRaises(frappe.ValidationError):
            self._create(sales_channel="SELLING_AGENT", event="no-agent")
        with self.assertRaises(frappe.ValidationError):
            self._create(sales_channel="DIRECT", selling_agent=self.agent, event="direct-agent")
        with self.assertRaises(frappe.ValidationError):
            self._create(sales_channel="CONSIGNMENT", selling_agent=self.agent, event="bad-channel")
        self.assertFalse(frappe.db.exists(SALE, {"source_event_id": ("like", f"{self.token}:no-agent")}))

    def test_channel_and_agent_are_immutable_after_create(self):
        sale = self._agent_sale()
        frappe.set_user("Administrator")
        for field, value in (("sales_channel", "DIRECT"), ("selling_agent", self.second_customer)):
            doc = frappe.get_doc(SALE, sale.name)
            doc.set(field, value)
            with self.subTest(field=field), self.assertRaises(frappe.PermissionError):
                doc.save(ignore_permissions=True)
            self.assertEqual(frappe.db.get_value(SALE, sale.name, field), getattr(sale, field))

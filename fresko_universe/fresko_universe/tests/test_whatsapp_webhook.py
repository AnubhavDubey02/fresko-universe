"""Bench gate: signed WhatsApp Cloud API webhooks become exactly-once Evidence.

Run with ``bench --site <site> run-tests --app fresko_universe --module
fresko_universe.tests.test_whatsapp_webhook``.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from fresko_universe import whatsapp_webhook

SECRET = "synthetic-app-secret"
INTAKE_USER = "whatsapp_intake@example.com"


class TestWhatsAppWebhook(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        if not frappe.db.exists("User", INTAKE_USER):
            # The full suite creates many users; lift Frappe's hourly creation throttle for this fixture only.
            with patch.dict(frappe.local.conf, {"throttle_user_limit": 10 ** 6}):
                frappe.get_doc({"doctype": "User", "email": INTAKE_USER, "first_name": "WhatsApp Intake",
                                "send_welcome_email": 0, "user_type": "System User",
                                "roles": [{"role": "Fresko Salesperson"}]}).insert(ignore_permissions=True)

    def setUp(self):
        frappe.set_user("Guest")
        self.token = frappe.generate_hash(length=10)
        self.conf = patch.dict(frappe.local.conf, {
            "fresko_whatsapp_verify_token": "synthetic-verify", "fresko_whatsapp_app_secret": SECRET,
            "fresko_whatsapp_phone_number_ids": ["PHONE-SYN"], "fresko_whatsapp_intake_user": INTAKE_USER})
        self.conf.start()
        self.addCleanup(self.conf.stop)
        # The endpoint commits for real deliveries; keep test data inside the test transaction.
        commit = patch.object(frappe.db, "commit")
        commit.start()
        self.addCleanup(commit.stop)

    def tearDown(self):
        frappe.set_user("Administrator")

    def _payload(self, phone_id="PHONE-SYN"):
        return {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": phone_id}, "contacts": [{"wa_id": "910000000000"}],
            "messages": [{"id": f"wamid.{self.token}", "from": "910000000000", "timestamp": "1765280000",
                          "type": "text", "text": {"body": "Synthetic slip INR 100"}}]}}]}]}

    def _call(self, method="POST", body=b"", headers=None, query=None):
        builder = EnvironBuilder(method=method, path="/api/method/fresko_universe.whatsapp_webhook.whatsapp_webhook",
                                 data=body, headers=headers or {}, query_string=query,
                                 content_type="application/json" if method == "POST" else None)
        frappe.local.request = Request(builder.get_environ())
        try:
            return whatsapp_webhook.whatsapp_webhook()
        finally:
            frappe.local.request = None

    def _post(self, payload, secret=SECRET):
        body = json.dumps(payload).encode()
        signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self._call(body=body, headers={"X-Hub-Signature-256": signature})

    def _evidence(self):
        return frappe.get_all("Fresko Evidence", filters={"provider_message_id": f"wamid.{self.token}"},
                              fields=["name", "provider", "evidence_type", "source_sender_id", "notes", "evidence_company"])

    def test_signed_message_becomes_evidence_exactly_once(self):
        response = self._post(self._payload())
        self.assertEqual(response.status_code, 200)
        [row] = self._evidence()
        self.assertEqual(row.provider, "whatsapp-cloud")
        self.assertEqual(row.evidence_type, "WhatsApp Message")
        self.assertEqual(row.source_sender_id, "910000000000")
        self.assertEqual(row.notes, "Synthetic slip INR 100")
        self.assertFalse(row.evidence_company, "Unassigned until a person links it to a container")
        self.assertEqual(self._post(self._payload()).status_code, 200)
        self.assertEqual(len(self._evidence()), 1, "Meta redelivery must not duplicate Evidence")
        self.assertEqual(frappe.session.user, "Guest")

    def test_bad_or_missing_signature_is_refused(self):
        self.assertEqual(self._post(self._payload(), secret="wrong").status_code, 403)
        self.assertEqual(self._call(body=json.dumps(self._payload()).encode()).status_code, 403)
        self.assertEqual(self._evidence(), [])

    def test_other_phone_numbers_are_ignored(self):
        self.assertEqual(self._post(self._payload(phone_id="SOMEONE-ELSE")).status_code, 200)
        self.assertEqual(self._evidence(), [])

    def test_handshake_needs_verify_token(self):
        ok = self._call(method="GET", query={"hub.mode": "subscribe", "hub.verify_token": "synthetic-verify", "hub.challenge": "4242"})
        self.assertEqual((ok.status_code, ok.get_data(as_text=True)), (200, "4242"))
        bad = self._call(method="GET", query={"hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "4242"})
        self.assertEqual(bad.status_code, 403)

    def test_unconfigured_intake_fails_closed(self):
        with patch.dict(frappe.local.conf, {"fresko_whatsapp_intake_user": None}):
            self.assertEqual(self._post(self._payload()).status_code, 503)
        self.assertEqual(self._evidence(), [])

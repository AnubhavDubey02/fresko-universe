"""Isolated behavioral contract tests for Money and Reconciliation backend slice."""
import importlib.util
import sys
import types
from datetime import datetime
from pathlib import Path
import hashlib
import json
import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch


class MoneyContractOfflineTest(unittest.TestCase):
    def setUp(self):
        self.frappe = types.ModuleType("frappe")
        def throw(message, exception=ValueError):
            raise exception(message)
        self.frappe.throw = throw
        self.frappe.ValidationError = ValueError
        self.frappe.PermissionError = PermissionError
        self.frappe.session = types.SimpleNamespace(user="test@example.invalid")
        self.frappe.get_roles = lambda user: ["Fresko Accounts"]
        self.frappe.generate_hash = lambda length=8: "a" * length
        self.frappe.db = MagicMock()
        utils = types.ModuleType("frappe.utils")
        utils.get_datetime = datetime.fromisoformat
        utils.now_datetime = datetime.now
        package = types.ModuleType("fresko_universe")
        permissions = types.ModuleType("fresko_universe.permissions")
        package.permissions = permissions
        self.modules = patch.dict(sys.modules, {"frappe": self.frappe, "frappe.utils": utils,
            "fresko_universe": package, "fresko_universe.permissions": permissions})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        path = Path(__file__).resolve().parents[1] / "fresko_universe/fresko_core/services/money_service.py"
        spec = importlib.util.spec_from_file_location("money_contract_subject", path)
        self.service = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.service)

    def test_decimal_text_parsing_and_scale(self):
        money_service = self.service
        self.assertEqual(money_service._decimal("100.50"), "100.50")
        self.assertEqual(money_service._decimal("350000.00"), "350000.00")
        with self.assertRaises(Exception):
            money_service._decimal("100.555")
        with self.assertRaises(Exception):
            money_service._decimal("1e5")
        with self.assertRaises(Exception):
            money_service._decimal("-10.00")

    def test_role_and_supplier_substring_denial(self):
        money_service = self.service
        with patch("frappe.get_roles", return_value=["Supplier User", "Fresko Accounts"]):
            with self.assertRaises(Exception) as ctx:
                money_service._roles("test@example.com")
            self.assertIn("Supplier access to internal money records is denied", str(ctx.exception))

    def test_actor_role_separation(self):
        money_service = self.service
        with patch("frappe.get_roles", return_value=["Fresko Salesperson"]):
            with self.assertRaises(Exception):
                money_service._actor("maker")
        with patch("frappe.get_roles", return_value=["Fresko Accounts"]):
            money_service._actor("maker")
            money_service._actor("verify")
            with self.assertRaises(Exception):
                money_service._actor("approve")
        with patch("frappe.get_roles", return_value=["Fresko Approver"]):
            money_service._actor("approve")
            with self.assertRaises(Exception):
                money_service._actor("maker")

    def test_distinct_maker_verifier_approver(self):
        money_service = self.service
        doc = MagicMock()
        doc.get.side_effect = lambda k: "user1" if k == "prepared_by" else "user2" if k == "verified_by" else None
        with patch("frappe.get_roles", return_value=["Fresko Accounts"]):
            with patch("frappe.session.user", "user1"):
                with self.assertRaises(Exception):
                    money_service._separate(doc, "verify")
            with patch("frappe.session.user", "user2"):
                money_service._separate(doc, "verify")
        with patch("frappe.get_roles", return_value=["Fresko Approver"]):
            with patch("frappe.session.user", "user1"):
                with self.assertRaises(Exception):
                    money_service._separate(doc, "approve")
            with patch("frappe.session.user", "user2"):
                with self.assertRaises(Exception):
                    money_service._separate(doc, "approve")
            with patch("frappe.session.user", "user3"):
                money_service._separate(doc, "approve")

    def test_file_protection_hooks(self):
        money_service = self.service
        file_doc = MagicMock(doctype="File", name="FILE-001", file_url="/files/test.pdf")
        file_doc.get_doc_before_save.return_value = MagicMock()
        with patch("frappe.db.sql", return_value=[{"name": "COLL-001"}]):
            with self.assertRaises(Exception) as ctx:
                money_service.protect_money_file_before_save(file_doc, "before_save")
            self.assertIn("referenced by immutable money record", str(ctx.exception))

    def test_expense_paid_by_rules_fail_before_any_write(self):
        service = self.service
        base = dict(company="CO", container="CONT", expense_category="CUSTOMS_DUTY", payee="CHA",
                    amount="100.00", incurred_at="2026-09-21 09:00:00", evidence="EV", source_event_id="e1")
        setoff = types.SimpleNamespace(company="CO", customer="SNS", currency="INR", adjustment_type="CUSTOMER_PAID_EXPENSE_SETOFF")
        cases = (
            ({"expense_category": "PROFIT"}, "Invalid expense_category"),
            ({"paid_by": "SOMEONE"}, "Invalid paid_by"),
            ({"setoff_adjustment": "ADJ-1"}, "cannot name a paying Customer"),
            ({"paid_by": "DEBTOR_ON_BEHALF", "paid_by_customer": "SNS"}, "requires the paying Customer"),
            ({"paid_by": "DEBTOR_ON_BEHALF", "paid_by_customer": "OTHER", "setoff_adjustment": "ADJ-1"}, "must match"),
            ({"amount": "-5"}, "plain decimal"),
            ({"amount": "1e3"}, "plain decimal"),
        )
        with patch("frappe.get_roles", return_value=["Fresko Accounts"]), \
                patch.object(service, "_locks"), patch.object(service, "_replay_proposal", return_value=None), \
                patch.object(service, "_linked", side_effect=lambda dt, name: setoff), \
                patch.object(service, "_insert") as insert:
            for changes, message in cases:
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                    service.propose_expense(**{**base, **changes})
            insert.assert_not_called()
            discount = types.SimpleNamespace(company="CO", customer="SNS", currency="INR", adjustment_type="DISCOUNT")
            with patch.object(service, "_linked", return_value=discount), self.assertRaisesRegex(ValueError, "CUSTOMER_PAID_EXPENSE_SETOFF"):
                service.propose_expense(**{**base, "paid_by": "DEBTOR_ON_BEHALF", "paid_by_customer": "SNS", "setoff_adjustment": "ADJ-1"})
            insert.assert_not_called()

    def test_payment_priority_accepts_list_or_json_and_refuses_bad_input(self):
        parse = self.service._priority_list
        self.assertEqual(parse(None), [])
        self.assertEqual(parse(""), [])
        self.assertEqual(parse(["C-2", "C-1"]), ["C-2", "C-1"])
        self.assertEqual(parse('["C-2"]'), ["C-2"])
        for bad in ("C-2", '{"a": 1}', [1], [""], ["C-1", "C-1"], ["C"] * 101):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad)

    def test_expense_ledger_is_registered_with_money_protections(self):
        service = self.service
        self.assertIn(service.EXPENSE, service.OPERATIONAL)
        self.assertNotIn("amount", service.OPERATIONAL[service.EXPENSE], "the billed amount is immutable")
        self.assertNotIn("container", service.OPERATIONAL[service.EXPENSE])
        source = (Path(__file__).resolve().parents[1] / "fresko_universe/fresko_core/services/money_service.py").read_text()
        self.assertIn("(COLLECTION, ALLOCATION, ADJUSTMENT, APPLICATION, EXPENSE)", source)
        for name in ("propose_expense", "submit_expense", "verify_expense", "approve_expense", "reject_expense", "reverse_expense"):
            self.assertIn(f'"{name}"', source.split("for _method in (")[1])

    def test_file_hooks_accept_frappe_doc_and_method_arguments(self):
        file_doc = MagicMock(doctype="File", name="FILE-001", file_url="/files/unreferenced.pdf")
        file_doc.get_doc_before_save.return_value = MagicMock()
        with patch.object(self.frappe.db, "table_exists", return_value=True):
            with patch.object(self.frappe.db, "sql", return_value=[]):
                self.service.protect_money_file_before_save(file_doc, "before_save")
                self.service.protect_money_file_on_trash(file_doc, "on_trash")

    def test_evidence_file_prefers_attached_identity_over_shared_url_candidates(self):
        evidence = types.SimpleNamespace(name="EVID-1", file="/files/shared.pdf")
        unrelated = types.SimpleNamespace(
            name="FILE-OTHER", attached_to_doctype="Customer", attached_to_name="CUST-1"
        )
        legacy_attached = types.SimpleNamespace(
            name="FILE-LEGACY", attached_to_doctype="Fresko Evidence", attached_to_name="EVID-1",
            attached_to_field=None,
        )
        field_attached = types.SimpleNamespace(
            name="FILE-EVIDENCE", attached_to_doctype="Fresko Evidence", attached_to_name="EVID-1",
            attached_to_field="file",
        )
        selected_file = types.SimpleNamespace(name="FILE-EVIDENCE")
        self.frappe.has_permission = MagicMock(return_value=True)
        with patch.object(self.frappe, "get_all", create=True, return_value=[unrelated, legacy_attached, field_attached]):
            with patch.object(self.frappe.db, "exists", return_value=True):
                with patch.object(self.frappe, "get_doc", create=True, return_value=selected_file):
                    result = self.service._evidence_file(evidence)
        self.assertIs(result, selected_file)
        self.frappe.has_permission.assert_called_once_with("File", "read", doc=selected_file)

    def test_evidence_file_rejects_ambiguous_attached_or_unbound_candidates(self):
        evidence = types.SimpleNamespace(name="EVID-1", file="/files/shared.pdf")
        rows = [
            types.SimpleNamespace(name="FILE-1", attached_to_doctype="Fresko Evidence", attached_to_name="EVID-1", attached_to_field="file"),
            types.SimpleNamespace(name="FILE-2", attached_to_doctype="Fresko Evidence", attached_to_name="EVID-1", attached_to_field="file"),
        ]
        legacy_rows = [
            types.SimpleNamespace(name="FILE-1", attached_to_doctype="Fresko Evidence", attached_to_name="EVID-1", attached_to_field=None),
            types.SimpleNamespace(name="FILE-2", attached_to_doctype="Fresko Evidence", attached_to_name="EVID-1", attached_to_field=None),
        ]
        self.frappe.has_permission = MagicMock(return_value=True)
        for candidates in (rows, legacy_rows, [
            types.SimpleNamespace(name="FILE-1", attached_to_doctype=None, attached_to_name=None),
            types.SimpleNamespace(name="FILE-2", attached_to_doctype="Customer", attached_to_name="CUST-1"),
        ]):
            with self.subTest(candidates=candidates):
                with patch.object(self.frappe, "get_all", create=True, return_value=candidates):
                    with self.assertRaisesRegex(ValueError, "Evidence File identity is ambiguous"):
                        self.service._evidence_file(evidence)
        self.frappe.has_permission.assert_not_called()

    def test_evidence_file_allows_unique_url_fallback_but_checks_file_acl(self):
        evidence = types.SimpleNamespace(name="EVID-1", file="/files/legacy.pdf")
        row = types.SimpleNamespace(name="FILE-LEGACY", attached_to_doctype=None, attached_to_name=None)
        selected_file = types.SimpleNamespace(name="FILE-LEGACY")
        with patch.object(self.frappe, "get_all", create=True, return_value=[row]):
            with patch.object(self.frappe.db, "exists", return_value=True):
                with patch.object(self.frappe, "get_doc", create=True, return_value=selected_file):
                    self.frappe.has_permission = MagicMock(return_value=True)
                    self.assertIs(self.service._evidence_file(evidence), selected_file)
                    self.frappe.has_permission.assert_called_once_with("File", "read", doc=selected_file)

        with patch.object(self.frappe, "get_all", create=True, return_value=[row]):
            with patch.object(self.frappe.db, "exists", return_value=True):
                with patch.object(self.frappe, "get_doc", create=True, return_value=selected_file):
                    self.frappe.has_permission = MagicMock(return_value=False)
                    with self.assertRaisesRegex(PermissionError, "Access denied to linked File"):
                        self.service._evidence_file(evidence)

    def test_unclassified_adjustment_ineligible_for_approval(self):
        money_service = self.service
        doc = MagicMock(
            adjustment_type="UNCLASSIFIED",
            verified_by="user2",
            status="VERIFIED",
            version=2,
            evidence="EV-001",
            agreement_reference=None
        )
        doc.get.side_effect = lambda k: "user1" if k == "prepared_by" else "user2" if k == "verified_by" else None
        with patch.object(money_service, "_load", return_value=doc):
            with patch.object(money_service, "_separate"):
                with self.assertRaises(Exception) as ctx:
                    money_service.approve_adjustment("ADJ-001")
                self.assertIn("UNCLASSIFIED adjustment cannot be approved", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

class EligibilityRegressionTest(unittest.TestCase):
    setUp = MoneyContractOfflineTest.setUp
    def test_unknown_channel_and_undeclared_cash_are_ineligible(self):
        doc = types.SimpleNamespace(status="APPROVED", direction="INFLOW", amount_state="KNOWN", amount="101.00",
            payment_channel="UNKNOWN", source_classification="OTHER", receipt_state="UNKNOWN")
        self.assertFalse(self.service._collection_eligible(doc))
        doc.payment_channel = "CASH"
        self.assertFalse(self.service._collection_eligible(doc))
        doc.source_classification = "CASH_DECLARATION"
        doc.receipt_state = "RECEIVED"
        self.assertTrue(self.service._collection_eligible(doc))
        doc.direction = "INTERNAL_TRANSFER"
        self.assertFalse(self.service._collection_eligible(doc))

    def test_inprocess_slip_is_provisionally_eligible_other_pending_states_are_not(self):
        # 2026-12-08 owner decision: a complete AUTHORIZATION_INPROCESS slip may be
        # allocated provisionally; NONE/PENDING/UNKNOWN remain ineligible.
        doc = types.SimpleNamespace(status="APPROVED", direction="INFLOW", amount_state="KNOWN", amount="350000.00",
            payment_channel="BANK", bank_state="AUTHORIZATION_INPROCESS", receipt_state="RECEIVED",
            bank_account="Synthetic Bank", bank_reference="OPAQUE-350", source_evidence="Synthetic Evidence")
        self.assertTrue(self.service._collection_eligible(doc))
        for state in ("NONE", "PENDING", "UNKNOWN"):
            doc.bank_state = state
            self.assertFalse(self.service._collection_eligible(doc), state)
        doc.bank_state = "BANK_CLEARED"
        self.assertTrue(self.service._collection_eligible(doc))
        for state in ("BANK_CLEARED", "AUTHORIZATION_INPROCESS"):
            doc.bank_state = state
            for missing in ("source_evidence", "bank_account", "bank_reference"):
                original = getattr(doc, missing)
                setattr(doc, missing, None)
                self.assertFalse(self.service._collection_eligible(doc), (state, missing))
                setattr(doc, missing, original)
            doc.receipt_state = "UNKNOWN"
            self.assertFalse(self.service._collection_eligible(doc), (state, "receipt_state"))
            doc.receipt_state = "RECEIVED"

    def test_history_cutoff_preserves_accepted_before_reversal(self):
        history = [{"recorded_at": "2026-09-15 12:00:00", "snapshot": {"status": "APPROVED"}},
            {"recorded_at": "2026-09-22 12:00:00", "snapshot": {"status": "REVERSED"}}]
        doc = types.SimpleNamespace(decision_history=json.dumps(history))
        self.assertEqual(self.service._state_at(doc, datetime(2026, 9, 18))["status"], "APPROVED")
        self.assertEqual(self.service._state_at(doc, datetime(2026, 9, 23))["status"], "REVERSED")
        self.assertIsNone(self.service._state_at(doc, datetime(2026, 9, 1)))

    def test_allocation_replay_treats_blank_derived_links_as_omitted(self):
        payload = {
            "collection": "COLL-1", "allocation_type": "SALE", "amount": "10.00",
            "currency": "INR", "evidence": "EV-1", "source_event_id": "opaque-1",
            "sale": "SALE-1", "container": "CONT-1", "customer": "CUST-1",
            "supersedes": None, "reason": None,
        }
        doc = types.SimpleNamespace(
            source_payload=json.dumps(payload),
            payload_sha256=self.service._hash(payload),
        )
        with patch.object(self.frappe.db, "sql", return_value=[types.SimpleNamespace(name="PAL-1")]):
            with patch.object(self.frappe, "get_doc", create=True, return_value=doc):
                with patch.object(self.service, "_access"):
                    with patch.object(self.service, "_response", return_value={"name": "PAL-1", "replayed": True}):
                        result = self.service._replay_proposal(
                            self.service.ALLOCATION,
                            "same-event-key",
                            {**payload, "container": "", "customer": ""},
                            derived={"container", "customer"},
                        )
        self.assertEqual(result, {"name": "PAL-1", "replayed": True})

    def test_collection_compensation_does_not_link_parent_as_allocation_successor(self):
        child = types.SimpleNamespace(name="PAL-1")
        collection = types.SimpleNamespace(name="COLL-OLD", amount_state="KNOWN", amount="100.00")
        with patch.object(self.frappe.db, "sql", return_value=[types.SimpleNamespace(name=child.name)]):
            with patch.object(self.frappe, "get_doc", create=True, return_value=child):
                with patch.object(self.service, "_access"):
                    with patch.object(self.service, "_reverse_payment_allocation") as reverse:
                        self.service._reverse_collection_allocations(
                            collection, "Superseded by COLL-NEW: corrected receipt", "EV-1"
                        )
        self.assertNotIn("successor", reverse.call_args.kwargs)
        self.assertIn("COLL-NEW", reverse.call_args.args[1])

    def test_adjustment_compensation_does_not_link_parent_as_application_successor(self):
        child = types.SimpleNamespace(name="ADJA-1")
        adjustment = types.SimpleNamespace(name="ADJ-OLD", amount="100.00")
        with patch.object(self.frappe.db, "sql", return_value=[types.SimpleNamespace(name=child.name)]):
            with patch.object(self.frappe, "get_doc", create=True, return_value=child):
                with patch.object(self.service, "_access"):
                    with patch.object(self.service, "_reverse_adjustment_application") as reverse:
                        self.service._reverse_adjustment_applications(
                            adjustment, "Superseded by ADJ-NEW: corrected adjustment", "EV-1"
                        )
        self.assertNotIn("successor", reverse.call_args.kwargs)
        self.assertIn("ADJ-NEW", reverse.call_args.args[1])

    def test_container_and_customer_rollups_keep_known_partial_gross_subtotals(self):
        partial_sale = {
            "exists": True,
            "sale": "SALE-1",
            "company": "COMPANY-1",
            "container": "CONT-1",
            "customer": "CUSTOMER-1",
            "currency": "INR",
            "gross_commercial_amount": None,
            "known_commercial_amount": "70.00",
            "cash_applied_amount": "0.00",
            "adjustment_applied_amount": "0.00",
            "outstanding_receivable": None,
        }

        def query(sql, *args, **kwargs):
            if "Fresko Commercial Sale" in sql:
                return [types.SimpleNamespace(name="SALE-1")]
            return []

        with patch.object(self.service, "_linked", side_effect=lambda dt, name: types.SimpleNamespace(company="COMPANY-1")):
            with patch.object(self.service, "_locks"):
                with patch.object(self.service, "get_sale_receivable", return_value=partial_sale):
                    with patch.object(self.frappe.db, "sql", side_effect=query):
                        container_view = self.service.get_container_receivable(
                            "CONT-1", as_of="2026-10-03 11:00:00"
                        )

        def query(sql, *args, **kwargs):
            if "Fresko Commercial Sale" in sql:
                return [types.SimpleNamespace(name="SALE-1")]
            return []

        with patch.object(self.service, "_linked", return_value=types.SimpleNamespace(company="COMPANY-1")):
            with patch.object(self.service, "_locks"):
                with patch.object(self.service, "get_sale_receivable", return_value=partial_sale):
                    with patch.object(self.frappe.db, "sql", side_effect=query):
                        customer_view = self.service.get_customer_receivable(
                            "CUSTOMER-1", "COMPANY-1", as_of="2026-10-03 11:00:00"
                        )

        for view in (container_view, customer_view):
            self.assertIsNone(view["gross_sales_by_currency"]["INR"])
            self.assertEqual(view["gross_sales_known_subtotal_by_currency"]["INR"], "70.00")
            self.assertEqual(view["gross_sales_unknown_count_by_currency"]["INR"], 1)
            self.assertIsNone(view["outstanding_receivable_by_currency"]["INR"])

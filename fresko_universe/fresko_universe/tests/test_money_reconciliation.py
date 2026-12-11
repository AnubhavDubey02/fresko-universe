"""Money acceptance tests requiring a real migrated Frappe/MariaDB site.

Run: bench --site <site> run-tests --app fresko_universe --module
fresko_universe.tests.test_money_reconciliation. Source examples are synthetic;
these gates do not certify bank clearance or import private transaction data.
"""
from __future__ import annotations

import hashlib
import json
import threading
from decimal import Decimal
from queue import Queue

import frappe
from frappe import client
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, get_datetime
from frappe.utils.file_manager import save_file

from fresko_universe import commercial, money
from fresko_universe.fresko_core.physical import physical_snapshot
from fresko_universe.tests.test_commercial_sale import _ensure_user
from fresko_universe.tests.utils import ensure_masters, make_container

COLLECTION = "Fresko Collection"
ALLOCATION = "Fresko Payment Allocation"
ADJUSTMENT = "Fresko Receivable Adjustment"
APPLICATION = "Fresko Adjustment Application"
EXPENSE = "Fresko Container Expense"
SALE = "Fresko Commercial Sale"


class TestMoneyReconciliation(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        frappe.set_user("Administrator")
        cls.masters = ensure_masters()
        cls.maker = _ensure_user("money_maker@example.com", ["Fresko Accounts"])
        cls.checker = _ensure_user("money_checker@example.com", ["Fresko Accounts"])
        cls.approver = _ensure_user("money_approver@example.com", ["Fresko Approver"])
        cls.salesperson = _ensure_user("money_salesperson@example.com", ["Fresko Salesperson"])
        cls.manager = _ensure_user("money_manager@example.com", ["System Manager"])
        cls.all_roles = _ensure_user("money_all_roles@example.com", ["Fresko Accounts", "Fresko Approver"])
        if not frappe.db.exists("Role", "Fresko Supplier Viewer"):
            frappe.get_doc({"doctype": "Role", "role_name": "Fresko Supplier Viewer", "desk_access": 0}).insert(ignore_permissions=True)
        cls.supplier = _ensure_user("money_supplier@example.com", ["Fresko Supplier Viewer", "Fresko Accounts"])
        frappe.db.commit()

    def setUp(self):
        frappe.set_user("Administrator")
        self.token = frappe.generate_hash(length=10)
        self.container = make_container(self.masters, lot_no="MONEY-LOT", inward_qty=100)
        self.evidence = frappe.get_doc({
            "doctype": "Fresko Evidence", "container": self.container.name,
            "evidence_type": "Note", "notes": f"Synthetic money source {self.token}",
        }).insert(ignore_permissions=True)
        self.customer = frappe.get_doc({
            "doctype": "Customer", "customer_name": f"Money Buyer {self.token}", "customer_type": "Company",
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
            "territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
        }).insert(ignore_permissions=True).name
        self.documents = {dt: [] for dt in (COLLECTION, ALLOCATION, ADJUSTMENT, APPLICATION, SALE, "Fresko Party Alias Mapping")}

    def tearDown(self):
        frappe.set_user("Administrator")

    def _doc(self, doctype, result):
        self.documents[doctype].append(result["name"])
        return frappe.get_doc(doctype, result["name"])

    def _collection(self, amount="1000", *, event="receipt", user=None, **changes):
        args = {
            "company": self.container.company, "source_namespace": "synthetic-money-v1",
            "source_event_id": f"{self.token}:{event}", "direction": "INFLOW",
            "amount": amount, "currency": self.masters["currency"],
            "payment_channel": "CASH", "bank_state": "NONE", "source_classification": "CASH_DECLARATION",
            "effective_at": "2026-09-21 15:25:48", "payer_raw": f"  Raw Payer {self.token}  ",
            "source_evidence": self.evidence.name,
        }
        args.update(changes)
        frappe.set_user(user or self.maker)
        return self._doc(COLLECTION, money.create_collection(**args))

    def test_operator_money_target_current_record_sod_and_supplier_denial(self):
        from fresko_universe.fresko_core.services import operator_service
        receipt = self._collection()
        money.submit_collection(receipt.name)
        receipt.reload()
        truth = receipt.as_dict()
        maker_view = operator_service.get_money_action_target(COLLECTION, receipt.name, "verify_collection")
        self.assertFalse(maker_view["allowed"])
        frappe.set_user(self.checker)
        checker_view = operator_service.get_money_action_target(COLLECTION, receipt.name, "verify_collection")
        self.assertTrue(checker_view["allowed"])
        self.assertEqual(checker_view["record"]["name"], receipt.name)
        self.assertEqual(checker_view["record"]["version"], receipt.version)
        self.assertNotIn("source_evidence", checker_view["record"])
        receipt.reload()
        self.assertEqual(receipt.as_dict(), truth, "Navigation must not record a Money decision")
        money.verify_collection(receipt.name, expected_version=receipt.version)
        self.assertFalse(operator_service.get_money_action_target(COLLECTION, receipt.name, "approve_collection")["allowed"])
        frappe.set_user(self.approver)
        self.assertTrue(operator_service.get_money_action_target(COLLECTION, receipt.name, "approve_collection")["allowed"])
        frappe.set_user(self.supplier)
        with self.assertRaises(frappe.PermissionError):
            operator_service.get_money_action_target(COLLECTION, receipt.name, "approve_collection")
        frappe.set_user(self.salesperson)
        with self.assertRaises(frappe.PermissionError):
            operator_service.get_money_action_target(COLLECTION, receipt.name, "verify_collection")

    def _review(self, doc, kind):
        frappe.set_user(doc.prepared_by)
        getattr(money, f"submit_{kind}")(doc.name)
        frappe.set_user(self.checker)
        getattr(money, f"verify_{kind}")(doc.name)
        doc.reload()
        self.assertEqual(doc.status, "VERIFIED")
        return doc

    def _approve(self, doc, kind):
        self._review(doc, kind)
        frappe.set_user(self.approver)
        getattr(money, f"approve_{kind}")(doc.name)
        doc.reload()
        self.assertEqual(doc.status, "APPROVED")
        return doc

    def _sale(self, amount="1000", *, event="sale", resolved=True, rate_known=True, container=None, evidence=None):
        container, evidence = container or self.container, evidence or self.evidence
        raw = f"Money Alias {self.token}:{event}"
        if resolved:
            frappe.set_user(self.salesperson)
            mapping = self._doc("Fresko Party Alias Mapping", commercial.propose_alias_mapping(
                company=self.container.company, raw_alias=raw, proposed_customer=self.customer,
                evidence=evidence.name, source_event_id=f"{self.token}:alias:{event}",
            ))
            frappe.set_user(self.maker)
            commercial.verify_alias_mapping(mapping.name)
            frappe.set_user(self.approver)
            commercial.approve_alias_mapping(mapping.name)
        frappe.set_user(self.salesperson)
        sale = self._doc(SALE, commercial.create_sale(
            company=container.company, container=container.name,
            sale_at="2026-09-21 10:00:00", source_evidence=evidence.name,
            source_event_id=f"{self.token}:{event}", raw_party_alias=raw, party_state="KNOWN",
            currency=self.masters["currency"], lines=[{
                "line_key": "source-line-1", "source_line_ref": "1", "item": self.masters["item"],
                "container_lot": container.lots[0].name, "raw_lot_text": "MONEY-LOT", "lot_state": "KNOWN",
                "qty": "1", "qty_state": "KNOWN", "uom": self.masters["uom"],
                "rate": amount if rate_known else None, "price_state": "PROPOSED" if rate_known else "UNKNOWN",
                "rate_basis": "RATE_ASSERTION" if rate_known else "NONE", "evidence": evidence.name,
            }],
        ))
        commercial.submit_sale(sale.name)
        frappe.set_user(self.maker)
        commercial.verify_sale(sale.name)
        frappe.set_user(self.approver)
        commercial.approve_sale(sale.name)
        return sale.reload()

    def _allocation(self, receipt, amount, *, sale=None, event="allocation", **changes):
        args = {
            "collection": receipt.name, "allocation_type": "SALE" if sale else "CONTAINER_UNAPPLIED",
            "amount": str(amount), "currency": self.masters["currency"], "evidence": self.evidence.name,
            "source_event_id": f"{self.token}:{event}", "sale": sale.name if sale else None,
            "container": self.container.name,
        }
        args.update(changes)
        frappe.set_user(self.maker)
        return self._doc(ALLOCATION, money.propose_payment_allocation(**args))

    def _adjustment(self, amount="100", *, event="adjustment", **changes):
        args = {
            "company": self.container.company, "customer": self.customer, "adjustment_type": "DISCOUNT",
            "amount": amount, "currency": self.masters["currency"], "evidence": self.evidence.name,
            "source_event_id": f"{self.token}:{event}", "agreement_reference": f"Synthetic discharge agreement {self.token}",
        }
        args.update(changes)
        frappe.set_user(self.maker)
        return self._doc(ADJUSTMENT, money.propose_adjustment(**args))

    def _application(self, adjustment, sale, amount, *, event="application", **changes):
        args = {
            "receivable_adjustment": adjustment.name, "sale": sale.name, "amount": str(amount),
            "currency": self.masters["currency"], "evidence": self.evidence.name,
            "source_event_id": f"{self.token}:{event}",
        }
        args.update(changes)
        frappe.set_user(self.maker)
        return self._doc(APPLICATION, money.propose_adjustment_application(**args))

    def _bank_account(self):
        frappe.set_user("Administrator")
        bank = "Synthetic Money Bank"
        if not frappe.db.exists("Bank", bank):
            frappe.get_doc({"doctype": "Bank", "bank_name": bank}).insert(ignore_permissions=True)
        ledger_account = frappe.db.get_value("Account", {
            "company": self.container.company, "account_type": "Bank", "is_group": 0,
        }, "name")
        if not ledger_account:
            parent_account = frappe.db.get_value("Account", {
                "company": self.container.company, "root_type": "Asset", "is_group": 1,
            }, "name")
            self.assertTrue(parent_account, "The integration site must have an Asset account group")
            ledger_account = frappe.get_doc({
                "doctype": "Account", "account_name": f"Money Bank Ledger {self.token}",
                "company": self.container.company, "parent_account": parent_account,
                "account_type": "Bank", "is_group": 0,
            }).insert(ignore_permissions=True).name
        # ERPNext links a ledger to one company Bank Account; reuse it across tests.
        # Isolation comes from each test's unique bank reference, not the account.
        existing = frappe.db.get_value("Bank Account", {
            "company": self.container.company, "account": ledger_account, "is_company_account": 1,
        }, "name")
        if existing:
            return existing
        return frappe.get_doc({
            "doctype": "Bank Account", "account_name": f"Money Test {self.token}", "bank": bank,
            "is_company_account": 1, "company": self.container.company,
            "account": ledger_account,
            "bank_account_no": f"SYNTHETIC-{self.token}",
        }).insert(ignore_permissions=True).name

    def _position(self, receipt, as_of=None):
        frappe.set_user(self.checker)
        return money.get_collection_position(receipt.name, as_of=as_of)

    def _receivable(self, sale, as_of=None):
        frappe.set_user(self.checker)
        return money.get_sale_receivable(sale.name, as_of=as_of)

    def test_cash_declaration_is_received_without_bank_account_or_slip(self):
        receipt = self._approve(self._collection("630000"), "collection")
        view = self._position(receipt)
        self.assertTrue(view["is_cash_received"])
        self.assertFalse(view["is_bank_cleared"])
        self.assertEqual(Decimal(view["unallocated_amount"]), Decimal("630000"))
        self.assertFalse(receipt.bank_account)
        self.assertFalse(receipt.bank_reference)
        self.assertFalse(receipt.evidence_file)
        self.assertFalse(receipt.customer)
        self.assertEqual(receipt.payer_raw, f"  Raw Payer {self.token}  ")

    def test_authorization_inprocess_slip_allocates_provisionally_and_stays_bank_pending(self):
        # 2026-12-08 owner decision: an InProcess slip is an expected receipt and may be
        # allocated provisionally; it is never reported as bank cleared.
        account = self._bank_account()
        receipt = self._approve(self._collection(
            "350000", payment_channel="BANK", bank_state="AUTHORIZATION_INPROCESS",
            source_classification="RTGS_NEFT", rail="RTGS", bank_reference=f"PENDING-{self.token}",
            bank_account=account,
        ), "collection")
        allocation = self._review(self._allocation(receipt, "100"), "payment_allocation")
        frappe.set_user(self.approver)
        money.approve_payment_allocation(allocation.name)
        position = self._position(receipt)
        self.assertEqual(position["allocated_amount"], "100.00")
        self.assertTrue(position["is_bank_pending"])
        self.assertFalse(position["is_bank_cleared"])
        self.assertTrue(frappe.db.exists("Fresko Exception", {
            "collection": receipt.name, "exception_type": "BANK_PENDING", "status": "Open"}))

    def test_bank_pending_without_slip_identity_or_inprocess_state_does_not_approve_allocation(self):
        account = self._bank_account()
        for index, changes in enumerate((
            {"bank_state": "AUTHORIZATION_INPROCESS"},  # no bank account: not a complete slip
            {"bank_state": "PENDING", "bank_account": account},
        )):
            receipt = self._approve(self._collection(
                "350000", event=f"pending-{index}", payment_channel="BANK",
                source_classification="RTGS_NEFT", rail="RTGS", bank_reference=f"PENDING-{index}-{self.token}",
                **changes,
            ), "collection")
            allocation = self._review(self._allocation(receipt, "100", event=f"pending-alloc-{index}"), "payment_allocation")
            frappe.set_user(self.approver)
            with self.subTest(index=index), self.assertRaisesRegex(frappe.ValidationError, "BANK_PENDING_INELIGIBLE"):
                money.approve_payment_allocation(allocation.name)
            self.assertEqual(self._position(receipt)["allocated_amount"], "0.00")
            self.assertTrue(self._position(receipt)["is_bank_pending"])

    def test_direction_unknown_and_labour_outflow_do_not_create_customer_funds(self):
        for index, direction in enumerate(("UNKNOWN", "OUTFLOW", "INTERNAL_TRANSFER")):
            receipt = self._approve(self._collection("101", event=f"direction-{index}", direction=direction), "collection")
            with self.subTest(direction=direction), self.assertRaises(frappe.ValidationError):
                self._allocation(receipt, "1", event=f"invalid-{index}")
            self.assertFalse(self._position(receipt)["is_cash_received"])
        unallocated = money.get_unallocated_collections(self.container.company)
        self.assertFalse(set(self.documents[COLLECTION]) & {row["name"] for row in unallocated["unallocated_collections"]})

    def test_unknown_amount_stays_null_and_invalid_decimal_forms_leave_no_rows(self):
        receipt = self._collection(None, direction="UNKNOWN", payment_channel="UNKNOWN", source_classification="NONE")
        self.assertIsNone(self._position(receipt)["amount"])
        self.assertIsNone(self._position(receipt)["unallocated_amount"])
        before = frappe.db.count(COLLECTION)
        for value in ("NaN", "1e3", "-1", "0", "1.001", 1.0, "9" * 30):
            with self.subTest(value=value), self.assertRaises(frappe.ValidationError):
                self._collection(value, event=f"invalid-{value}")
        self.assertEqual(frappe.db.count(COLLECTION), before)

    def test_money_maker_verifier_approver_are_distinct_even_with_all_roles(self):
        receipt = self._collection(user=self.all_roles)
        money.submit_collection(receipt.name)
        with self.assertRaises(frappe.PermissionError):
            money.verify_collection(receipt.name)
        frappe.set_user(self.checker)
        money.verify_collection(receipt.name)
        frappe.set_user(self.all_roles)
        with self.assertRaises(frappe.PermissionError):
            money.approve_collection(receipt.name)
        frappe.set_user(self.approver)
        money.approve_collection(receipt.name)
        receipt.reload()
        self.assertEqual(len({receipt.prepared_by, receipt.verified_by, receipt.approved_by}), 3)

    def test_wrong_roles_cannot_prepare_and_system_manager_cannot_approve(self):
        for user in (self.salesperson, self.manager, self.approver):
            with self.subTest(user=user), self.assertRaises(frappe.PermissionError):
                self._collection(user=user)
        receipt = self._review(self._collection(), "collection")
        frappe.set_user(self.manager)
        with self.assertRaises(frappe.PermissionError):
            money.approve_collection(receipt.name)

    def test_stale_version_and_rejection_preserve_source(self):
        receipt = self._collection()
        old_version = receipt.version
        money.submit_collection(receipt.name)
        frappe.set_user(self.checker)
        with self.assertRaisesRegex(frappe.ValidationError, "STALE_VERSION"):
            money.verify_collection(receipt.name, expected_version=old_version)
        frappe.set_user(self.approver)
        money.reject_collection(receipt.name, reason="No receipt established by this source")
        receipt.reload()
        self.assertEqual(receipt.status, "REJECTED")
        self.assertEqual(Decimal(receipt.amount), Decimal("1000"))
        self.assertEqual(receipt.source_evidence, self.evidence.name)

    def test_decimal_idempotence_and_payload_conflict_do_not_change_source(self):
        receipt = self._collection("1000.00")
        self.assertEqual(self._collection("1000").name, receipt.name)
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            self._collection("1001")
        receipt.reload()
        self.assertEqual(receipt.amount, "1000.00")

    def test_source_namespace_and_event_are_distinct_opaque_identity_parts(self):
        first = self._collection(source_namespace=f"{self.token}:bank", source_event_id="message")
        second = self._collection(source_namespace=self.token, source_event_id="bank:message")
        self.assertNotEqual(first.name, second.name)
        self.assertEqual(first.source_namespace, f"{self.token}:bank")
        self.assertEqual(second.source_event_id, "bank:message")
        self.assertEqual(self._collection(source_namespace=self.token, source_event_id="bank:message").name, second.name)

    def test_replay_without_effective_time_preserves_original_server_time(self):
        receipt = self._collection(effective_at=None)
        original_time = str(receipt.effective_at)
        digest = receipt.payload_sha256
        replay = self._collection(effective_at=None)
        self.assertEqual(replay.name, receipt.name)
        self.assertEqual(str(replay.effective_at), original_time)
        self.assertEqual(replay.payload_sha256, digest)
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            self._collection(effective_at="2099-01-01 00:00:00")

    def test_container_park_consumes_receipt_without_reducing_sale_receivable(self):
        sale = self._sale()
        receipt = self._approve(self._collection(), "collection")
        park = self._approve(self._allocation(receipt, "600"), "payment_allocation")
        view = self._position(receipt)
        self.assertEqual(view["container_parked_amount"], "600.00")
        self.assertEqual(view["sale_allocated_amount"], "0.00")
        self.assertEqual(view["unallocated_amount"], "400.00")
        self.assertFalse(park.customer)
        self.assertFalse(park.sale)
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "1000.00")

    def test_cash_applications_are_many_to_many_without_physical_mutation(self):
        first, second = self._sale("1000"), self._sale("800", event="second-sale")
        a = self._approve(self._collection("900", event="cash-a"), "collection")
        b = self._approve(self._collection("1000", event="cash-b"), "collection")
        physical_before = physical_snapshot(self.container.name)
        for receipt, sale, amount, event in ((a, first, "700", "a-first"), (a, second, "200", "a-second"),
                                            (b, first, "300", "b-first"), (b, second, "600", "b-second")):
            self._approve(self._allocation(receipt, amount, sale=sale, event=event), "payment_allocation")
        self.assertEqual(self._receivable(first)["outstanding_receivable"], "0.00")
        self.assertEqual(self._receivable(second)["outstanding_receivable"], "0.00")
        self.assertEqual(self._position(b)["unallocated_amount"], "100.00")
        self.assertEqual(physical_snapshot(self.container.name), physical_before)

    def test_receipt_cap_counts_container_park_and_sale_applications(self):
        receipt = self._approve(self._collection(), "collection")
        self._approve(self._allocation(receipt, "700", event="park"), "payment_allocation")
        sale = self._sale()
        allocation = self._review(self._allocation(receipt, "400", sale=sale, event="excess"), "payment_allocation")
        frappe.set_user(self.approver)
        with self.assertRaisesRegex(frappe.ValidationError, "COLLECTION_CAP_EXCEEDED"):
            money.approve_payment_allocation(allocation.name)
        self.assertEqual(self._position(receipt)["allocated_amount"], "700.00")
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "1000.00")

    def test_unresolved_customer_and_unknown_sale_amount_cannot_receive_final_cash(self):
        receipt = self._approve(self._collection(), "collection")
        unresolved = self._sale(resolved=False)
        with self.assertRaises(frappe.ValidationError):
            self._allocation(receipt, "1", sale=unresolved)
        unknown = self._sale(event="unknown-price", rate_known=False)
        candidate = self._review(self._allocation(receipt, "1", sale=unknown), "payment_allocation")
        frappe.set_user(self.approver)
        with self.assertRaisesRegex(frappe.ValidationError, "SALE_GROSS_INCOMPLETE"):
            money.approve_payment_allocation(candidate.name)
        self.assertIsNone(self._receivable(unknown)["outstanding_receivable"])

    def test_park_to_sale_correction_is_atomic_and_replayable(self):
        receipt = self._approve(self._collection(), "collection")
        park = self._approve(self._allocation(receipt, "1000", event="park"), "payment_allocation")
        sale = self._sale()
        correction = self._allocation(receipt, "1000", sale=sale, event="apply-park", supersedes=park.name,
                                      reason="Exact receipt attribution now establishes buyer and Sale")
        self._approve(correction, "payment_allocation")
        park.reload()
        self.assertEqual(park.status, "REVERSED")
        self.assertEqual(park.superseded_by, correction.name)
        self.assertEqual(self._position(receipt)["container_parked_amount"], "0.00")
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "0.00")
        replay = self._allocation(receipt, "1000", sale=sale, event="apply-park", supersedes=park.name,
                                  reason="Exact receipt attribution now establishes buyer and Sale")
        self.assertEqual(replay.name, correction.name)
        self.assertEqual(json.loads(park.decision_history)[-1]["recorded_at"], json.loads(correction.decision_history)[-1]["recorded_at"])

    def test_payment_proposal_replay_after_collection_reversal_preserves_reversed_record(self):
        receipt = self._approve(self._collection(), "collection")
        sale = self._sale()
        original = self._approve(self._allocation(receipt, "400", sale=sale), "payment_allocation")
        frappe.set_user(self.approver)
        money.reverse_collection(receipt.name, reason="Receipt source establishes reversal", evidence=self.evidence.name)
        original.reload()
        digest, history, version = original.payload_sha256, original.decision_history, original.version
        replay = self._allocation(receipt, "400", sale=sale)
        self.assertEqual(replay.name, original.name)
        self.assertEqual(replay.status, "REVERSED")
        self.assertEqual((replay.payload_sha256, replay.decision_history, replay.version), (digest, history, version))
        self.assertEqual(self._receivable(sale)["cash_applied_amount"], "0.00")
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            self._allocation(receipt, "401", sale=sale)
        self.assertEqual(frappe.db.count(ALLOCATION, {"collection": receipt.name}), 1)

    def test_ui_blank_optional_fields_replay_reversed_sale_and_park_allocations(self):
        sale = self._sale()
        for index, target in enumerate((sale, None)):
            with self.subTest(allocation_type="SALE" if target else "CONTAINER_UNAPPLIED"):
                receipt = self._approve(self._collection(event=f"blank-receipt-{index}"), "collection")
                event = f"blank-allocation-{index}"
                original = self._approve(self._allocation(receipt, "100", sale=target, event=event), "payment_allocation")
                frappe.set_user(self.approver)
                money.reverse_collection(receipt.name, reason="Receipt reversal before UI redelivery", evidence=self.evidence.name)
                original.reload()
                history, version = original.decision_history, original.version
                frappe.set_user(self.maker)
                result = money.propose_payment_allocation(
                    collection=receipt.name, allocation_type="SALE" if target else "CONTAINER_UNAPPLIED",
                    amount="100.00", currency=self.masters["currency"], evidence=self.evidence.name,
                    source_event_id=f"{self.token}:{event}", sale=target.name if target else "",
                    container="" if target else self.container.name, customer="", supersedes="", reason="",
                )
                self.assertEqual(result["name"], original.name)
                self.assertEqual(result["status"], "REVERSED")
                original.reload()
                self.assertEqual((original.decision_history, original.version), (history, version))
                self.assertEqual(frappe.db.count(ALLOCATION, {"collection": receipt.name}), 1)
                if target is None:
                    with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
                        money.propose_payment_allocation(
                            collection=receipt.name, allocation_type="CONTAINER_UNAPPLIED", amount="100.00",
                            currency=self.masters["currency"], evidence=self.evidence.name,
                            source_event_id=f"{self.token}:{event}", container="",
                        )
        self.assertEqual(self._receivable(sale)["cash_applied_amount"], "0.00")

    def test_allocation_cannot_silently_replace_caller_container_with_sale_container(self):
        receipt = self._approve(self._collection(), "collection")
        sale = self._sale()
        frappe.set_user("Administrator")
        other_container = make_container(self.masters, lot_no="OTHER-MONEY-LOT")
        with self.assertRaises(frappe.ValidationError):
            self._allocation(receipt, "100", sale=sale, container=other_container.name)
        self.assertEqual(frappe.db.count(ALLOCATION, {"collection": receipt.name}), 0)
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "1000.00")

    def test_allocations_reject_unknown_channel_or_undeclared_cash(self):
        for index, changes in enumerate((
            {"payment_channel": "UNKNOWN", "source_classification": "NONE"},
            {"payment_channel": "CASH", "source_classification": "NONE"},
        )):
            receipt = self._approve(self._collection(event=f"unestablished-{index}", **changes), "collection")
            allocation = self._review(self._allocation(receipt, "1", event=f"ineligible-{index}"), "payment_allocation")
            frappe.set_user(self.approver)
            with self.subTest(index=index), self.assertRaises(frappe.ValidationError):
                money.approve_payment_allocation(allocation.name)
            self.assertEqual(self._position(receipt)["allocated_amount"], "0.00")

    def test_cleared_bank_requires_identity_and_same_transaction_cannot_count_twice(self):
        account = self._bank_account()
        args = {"payment_channel": "BANK", "bank_state": "BANK_CLEARED", "source_classification": "BANK_CREDIT_CONFIRMATION",
                "bank_account": account, "bank_reference": f"BANK-{self.token}", "rail": "RTGS"}
        invalid = self._review(self._collection(event="missing-ref", **{**args, "bank_reference": None}), "collection")
        frappe.set_user(self.approver)
        with self.assertRaises(frappe.ValidationError):
            money.approve_collection(invalid.name)
        first = self._approve(self._collection(event="bank-original", **args), "collection")
        second = self._review(self._collection(event="bank-second-message", **args), "collection")
        frappe.set_user(self.approver)
        with self.assertRaisesRegex(frappe.ValidationError, "CONCURRENT_STATE_CONFLICT"):
            money.approve_collection(second.name)
        self.assertTrue(self._position(first)["is_bank_cleared"])
        second.reload()
        self.assertEqual(second.status, "VERIFIED")
        self.assertEqual(self._position(first)["unallocated_amount"], "1000.00")

    def test_expense_estimate_or_unclassified_bridge_cannot_be_approved_setoff(self):
        for index, changes in enumerate(({"agreement_reference": None}, {"adjustment_type": "UNCLASSIFIED"})):
            adjustment = self._review(self._adjustment("77600", event=f"unsupported-{index}", **changes), "adjustment")
            frappe.set_user(self.approver)
            with self.subTest(index=index), self.assertRaises(frappe.ValidationError):
                money.approve_adjustment(adjustment.name)
            adjustment.reload()
            self.assertEqual(adjustment.status, "VERIFIED")
        self.assertEqual(frappe.db.count(COLLECTION, {"source_evidence": self.evidence.name}), 0)

    def test_approved_noncash_adjustments_reduce_debt_without_creating_cash(self):
        sale = self._sale()
        for index, kind in enumerate(("DISCOUNT", "COMMISSION_SETOFF", "CUSTOMER_PAID_EXPENSE_SETOFF")):
            adjustment = self._approve(self._adjustment("100", event=f"kind-{index}", adjustment_type=kind), "adjustment")
            self._approve(self._application(adjustment, sale, "100", event=f"apply-{index}"), "adjustment_application")
        view = self._receivable(sale)
        self.assertEqual(view["cash_applied_amount"], "0.00")
        self.assertEqual(view["adjustment_applied_amount"], "300.00")
        self.assertEqual(view["outstanding_receivable"], "700.00")
        self.assertEqual(frappe.db.count(COLLECTION, {"source_evidence": self.evidence.name}), 0)

    def test_combined_sale_cash_and_adjustment_cap_is_not_two_independent_caps(self):
        sale = self._sale()
        receipt = self._approve(self._collection(), "collection")
        self._approve(self._allocation(receipt, "800", sale=sale), "payment_allocation")
        adjustment = self._approve(self._adjustment("300"), "adjustment")
        application = self._review(self._application(adjustment, sale, "300"), "adjustment_application")
        frappe.set_user(self.approver)
        with self.assertRaisesRegex(frappe.ValidationError, "SALE_RECEIVABLE_CAP_EXCEEDED"):
            money.approve_adjustment_application(application.name)
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "200.00")
        application.reload()
        self.assertEqual(application.status, "VERIFIED")

    def test_adjustment_capacity_spans_multiple_sales_and_reversal_restores_it(self):
        first, second = self._sale(), self._sale(event="second-sale")
        adjustment = self._approve(self._adjustment("100"), "adjustment")
        application = self._approve(self._application(adjustment, first, "60", event="first"), "adjustment_application")
        excess = self._review(self._application(adjustment, second, "50", event="second"), "adjustment_application")
        frappe.set_user(self.approver)
        with self.assertRaisesRegex(frappe.ValidationError, "ADJUSTMENT_CAP_EXCEEDED"):
            money.approve_adjustment_application(excess.name)
        money.reverse_adjustment_application(application.name, reason="Wrong attribution", evidence=self.evidence.name)
        money.approve_adjustment_application(excess.name)
        application.reload()
        adjustment.reload()
        self.assertEqual(application.status, "REVERSED")
        self.assertEqual(adjustment.unapplied_amount, "50.00")
        self.assertEqual(self._receivable(first)["adjustment_applied_amount"], "0.00")
        self.assertEqual(self._receivable(second)["adjustment_applied_amount"], "50.00")

    def test_adjustment_successor_replay_after_prior_supersession_preserves_decision(self):
        original = self._approve(self._adjustment("100"), "adjustment")
        reason = "Exact discharge agreement corrects the setoff amount"
        successor = self._approve(self._adjustment(
            "200", event="adjustment-correction", supersedes=original.name, reason=reason,
        ), "adjustment")
        original.reload()
        self.assertEqual(original.status, "SUPERSEDED")
        history, version = successor.decision_history, successor.version
        replay = self._adjustment("200", event="adjustment-correction", supersedes=original.name, reason=reason)
        self.assertEqual(replay.name, successor.name)
        self.assertEqual(replay.status, "APPROVED")
        self.assertEqual((replay.decision_history, replay.version), (history, version))
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            self._adjustment("201", event="adjustment-correction", supersedes=original.name, reason=reason)
        self.assertEqual(frappe.db.count(ADJUSTMENT, {"supersedes": original.name}), 1)
        self.assertEqual(frappe.db.count(COLLECTION, {"source_evidence": self.evidence.name}), 0)

    def test_adjustment_parent_supersession_reverses_application_without_child_successor(self):
        sale = self._sale()
        original = self._approve(self._adjustment("100"), "adjustment")
        application = self._approve(self._application(original, sale, "60"), "adjustment_application")
        cutoff = json.loads(application.decision_history)[-1]["recorded_at"]
        reason = "Exact discharge agreement corrects the parent adjustment"
        successor = self._adjustment("200", event="parent-adjustment-correction", supersedes=original.name, reason=reason)
        self.assertEqual(self._receivable(sale)["adjustment_applied_amount"], "60.00")
        self._approve(successor, "adjustment")
        original.reload()
        application.reload()
        self.assertEqual(original.status, "SUPERSEDED")
        self.assertEqual(original.superseded_by, successor.name)
        self.assertEqual(successor.supersedes, original.name)
        self.assertEqual(application.status, "REVERSED")
        self.assertFalse(application.superseded_by)
        self.assertEqual(application.receivable_adjustment, original.name)
        self.assertIn(successor.name, json.loads(application.decision_history)[-1]["reason"])
        self.assertEqual(frappe.db.count(APPLICATION, {"sale": sale.name}), 1)
        self.assertEqual(self._receivable(sale)["adjustment_applied_amount"], "0.00")
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "1000.00")
        self.assertEqual(self._receivable(sale, cutoff)["adjustment_applied_amount"], "60.00")
        events = [json.loads(doc.decision_history)[-1] for doc in (original, application, successor)]
        self.assertEqual(len({event["recorded_at"] for event in events}), 1)
        self.assertEqual(len({event["operation_id"] for event in events}), 1)

    def test_application_replay_after_parent_adjustment_reversal_does_not_restore_setoff(self):
        sale = self._sale()
        adjustment = self._approve(self._adjustment(), "adjustment")
        original = self._approve(self._application(adjustment, sale, "100"), "adjustment_application")
        frappe.set_user(self.approver)
        money.reverse_adjustment(adjustment.name, reason="Discharge agreement revoked", evidence=self.evidence.name)
        original.reload()
        history, version = original.decision_history, original.version
        replay = self._application(adjustment, sale, "100")
        self.assertEqual(replay.name, original.name)
        self.assertEqual(replay.status, "REVERSED")
        self.assertEqual((replay.decision_history, replay.version), (history, version))
        self.assertEqual(self._receivable(sale)["adjustment_applied_amount"], "0.00")
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "1000.00")
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            self._application(adjustment, sale, "101")
        self.assertEqual(frappe.db.count(APPLICATION, {"receivable_adjustment": adjustment.name}), 1)

    def test_reversing_collection_reverses_all_applications_with_one_timestamp(self):
        sale = self._sale()
        receipt = self._approve(self._collection(), "collection")
        allocation = self._approve(self._allocation(receipt, "600", sale=sale), "payment_allocation")
        park = self._approve(self._allocation(receipt, "400", event="park"), "payment_allocation")
        before = physical_snapshot(self.container.name)
        frappe.set_user(self.approver)
        money.reverse_collection(receipt.name, reason="Exact source says receipt reversed", evidence=self.evidence.name)
        events = []
        for doc in (receipt, allocation, park):
            doc.reload()
            self.assertEqual(doc.status, "REVERSED")
            events.append(json.loads(doc.decision_history)[-1])
        self.assertEqual(len({event["recorded_at"] for event in events}), 1)
        self.assertEqual(len({event["operation_id"] for event in events}), 1)
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "1000.00")
        self.assertEqual(physical_snapshot(self.container.name), before)

    def test_collection_successor_preserves_old_source_and_compensates_on_approval(self):
        sale = self._sale()
        original = self._approve(self._collection(), "collection")
        allocation = self._approve(self._allocation(original, "600", sale=sale), "payment_allocation")
        digest, payload = original.payload_sha256, original.source_payload
        frappe.set_user(self.maker)
        successor = self._doc(COLLECTION, money.supersede_collection(
            original.name, source_event_id=f"{self.token}:receipt-correction", reason="Exact source corrects amount",
            source_evidence=self.evidence.name, changes={"amount": "900"}, expected_version=original.reload().version,
        ))
        self.assertEqual(self._receivable(sale)["cash_applied_amount"], "600.00")
        self._approve(successor, "collection")
        original.reload()
        allocation.reload()
        self.assertEqual(original.status, "SUPERSEDED")
        self.assertEqual(original.superseded_by, successor.name)
        self.assertEqual(original.source_payload, payload)
        self.assertEqual(original.payload_sha256, digest)
        self.assertEqual(allocation.status, "REVERSED")
        self.assertFalse(allocation.superseded_by)
        self.assertEqual(allocation.collection, original.name)
        self.assertEqual(successor.supersedes, original.name)
        self.assertEqual(self._receivable(sale)["cash_applied_amount"], "0.00")
        self.assertEqual(self._position(successor)["unallocated_amount"], "900.00")
        self.assertEqual(json.loads(original.decision_history)[-1]["recorded_at"], json.loads(successor.decision_history)[-1]["recorded_at"])

    def test_historical_positions_keep_pre_reversal_allocations(self):
        sale = self._sale()
        receipt = self._approve(self._collection(), "collection")
        allocation = self._approve(self._allocation(receipt, "400", sale=sale), "payment_allocation")
        cutoff = json.loads(allocation.decision_history)[-1]["recorded_at"]
        frappe.set_user(self.approver)
        money.reverse_payment_allocation(allocation.name, reason="Later attribution correction", evidence=self.evidence.name)
        historical = self._receivable(sale, cutoff)
        self.assertEqual(historical["cash_applied_amount"], "400.00")
        self.assertEqual(historical["outstanding_receivable"], "600.00")
        self.assertEqual(self._position(receipt, cutoff)["unallocated_amount"], "600.00")
        self.assertEqual(self._receivable(sale)["cash_applied_amount"], "0.00")
        self.assertEqual(self._position(receipt)["unallocated_amount"], "1000.00")
        container_history = money.get_container_receivable(self.container.name, as_of=cutoff)
        self.assertEqual(container_history["cash_applied_by_currency"][self.masters["currency"]], "400.00")

    def test_future_effective_receipt_is_recorded_but_not_current_available_cash(self):
        receipt = self._approve(self._collection(effective_at="2099-01-01 00:00:00"), "collection")
        cutoff = json.loads(receipt.decision_history)[-1]["recorded_at"]
        view = self._position(receipt, cutoff)
        self.assertTrue(view["exists"])
        current = money.get_unallocated_collections(self.container.company, as_of=cutoff)
        self.assertNotIn(receipt.name, {row["name"] for row in current["unallocated_collections"]})
        allocation = self._review(self._allocation(receipt, "1"), "payment_allocation")
        frappe.set_user(self.approver)
        with self.assertRaises(frappe.ValidationError):
            money.approve_payment_allocation(allocation.name)
        self.assertEqual(self._position(receipt)["allocated_amount"], "0.00")

    def test_collection_reversal_requires_evidence_from_its_company(self):
        receipt = self._approve(self._collection(), "collection")
        frappe.set_user("Administrator")
        other_company = frappe.get_doc({
            "doctype": "Company", "company_name": f"Money Scope {self.token}",
            "abbr": f"M{self.token[:4]}", "default_currency": self.masters["currency"],
            "country": frappe.db.get_value("Company", self.container.company, "country") or "India",
        }).insert(ignore_permissions=True)
        other_container = make_container({**self.masters, "company": other_company.name})
        foreign_evidence = frappe.get_doc({
            "doctype": "Fresko Evidence", "container": other_container.name,
            "evidence_type": "Note", "notes": "Synthetic unrelated Company reversal source",
        }).insert(ignore_permissions=True)
        frappe.set_user(self.approver)
        with self.assertRaises(frappe.ValidationError):
            money.reverse_collection(receipt.name, reason="Unrelated Company source", evidence=foreign_evidence.name)
        receipt.reload()
        self.assertEqual(receipt.status, "APPROVED")
        self.assertEqual(self._position(receipt)["unallocated_amount"], "1000.00")

    def test_sale_supersession_compensates_cash_and_noncash_without_retargeting(self):
        sale = self._sale()
        receipt = self._approve(self._collection(), "collection")
        cash = self._approve(self._allocation(receipt, "400", sale=sale), "payment_allocation")
        adjustment = self._approve(self._adjustment("100"), "adjustment")
        noncash = self._approve(self._application(adjustment, sale, "100"), "adjustment_application")
        before = physical_snapshot(self.container.name)
        frappe.set_user(self.salesperson)
        proposal = commercial.propose_rate(sale.name, line_key=sale.lines[0].line_key, rate="900",
                                           evidence=self.evidence.name, source_event_id=f"{self.token}:sale-correction",
                                           reason="Exact corrected Sale price")
        successor = self._doc(SALE, proposal)
        commercial.submit_sale(successor.name)
        frappe.set_user(self.maker)
        commercial.verify_sale(successor.name)
        frappe.set_user(self.approver)
        commercial.approve_sale(successor.name)
        for doc in (cash, noncash):
            doc.reload()
            self.assertEqual(doc.status, "REVERSED")
            self.assertEqual(doc.sale, sale.name)
        self.assertEqual(self._position(receipt)["unallocated_amount"], "1000.00")
        self.assertEqual(self._receivable(successor)["cash_applied_amount"], "0.00")
        self.assertEqual(self._receivable(successor)["adjustment_applied_amount"], "0.00")
        self.assertEqual(physical_snapshot(self.container.name), before)

    def test_supplier_with_accounts_and_salesperson_cannot_read_pooled_money(self):
        receipt = self._approve(self._collection(), "collection")
        sale = self._sale()
        allocation = self._approve(self._allocation(receipt, "100", sale=sale), "payment_allocation")
        adjustment = self._approve(self._adjustment(), "adjustment")
        application = self._approve(self._application(adjustment, sale, "100"), "adjustment_application")
        for user in (self.supplier, self.salesperson):
            frappe.set_user(user)
            for doctype, doc in ((COLLECTION, receipt), (ALLOCATION, allocation), (ADJUSTMENT, adjustment), (APPLICATION, application)):
                with self.subTest(user=user, doctype=doctype), self.assertRaises(frappe.PermissionError):
                    client.get(doctype, doc.name)
            for call in (lambda: money.get_collection_position(receipt.name), lambda: money.get_sale_receivable(sale.name),
                         lambda: money.get_customer_receivable(self.customer, self.container.company),
                         lambda: money.get_unallocated_collections(self.container.company)):
                with self.assertRaises(frappe.PermissionError):
                    call()
            with self.assertRaises(frappe.PermissionError):
                self._collection(user=user)

    def test_direct_api_save_delete_and_forged_capability_flags_cannot_write_money(self):
        receipt = self._collection()
        frappe.set_user(self.manager)
        for field, value in (("amount", "1"), ("status", "APPROVED"), ("prepared_by", self.approver)):
            with self.subTest(field=field), self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
                client.set_value(COLLECTION, receipt.name, field, value)
        forged = receipt.as_dict()
        forged.pop("name")
        forged["flags"] = {"in_service": True, "in_money_service": True}
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            client.insert(forged)
        receipt.flags.in_service = True
        receipt.flags.in_money_service = True
        receipt.amount = "1"
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            receipt.save(ignore_permissions=True)
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            frappe.delete_doc(COLLECTION, receipt.name, ignore_permissions=True)
        receipt.reload()
        self.assertEqual(receipt.amount, "1000.00")
        self.assertEqual(receipt.status, "DRAFT")

    def test_source_binding_hashes_persisted_bytes_and_protects_original_file(self):
        frappe.set_user("Administrator")
        source_bytes = f"Synthetic source {self.token}: bank credit, INR 1000; no real transaction data.\n".encode()
        other_evidence = frappe.get_doc({
            "doctype": "Fresko Evidence", "container": self.container.name,
            "evidence_type": "Note", "notes": f"Synthetic duplicate attachment {self.token}",
        }).insert(ignore_permissions=True)
        file_names = []
        self.addCleanup(self._cleanup_test_files, file_names, [self.evidence.name, other_evidence.name])
        # Pinned Frappe's Attach on_update hook matches parent AND field; df
        # prevents Evidence.save from creating another copy for its Attach field.
        file_doc = save_file(f"money-{self.token}.txt", source_bytes, "Fresko Evidence", self.evidence.name, is_private=1, df="file")
        file_names.append(file_doc.name)
        duplicate = save_file(f"money-duplicate-{self.token}.txt", source_bytes, "Fresko Evidence", other_evidence.name, is_private=1, df="file")
        file_names.append(duplicate.name)
        self.assertNotEqual(file_doc.name, duplicate.name)
        self.assertEqual(file_doc.file_url, duplicate.file_url)
        self.assertEqual(file_doc.attached_to_name, self.evidence.name)
        self.assertEqual(duplicate.attached_to_name, other_evidence.name)
        self.assertEqual(frappe.db.count("File", {"file_url": file_doc.file_url}), 2)
        self.evidence.file = file_doc.file_url
        self.evidence.save(ignore_permissions=True)
        other_evidence.file = duplicate.file_url
        other_evidence.save(ignore_permissions=True)
        self.assertEqual(set(frappe.get_all("File", filters={"file_url": file_doc.file_url}, pluck="name")),
                         {file_doc.name, duplicate.name})
        file_doc.reload()
        duplicate.reload()
        self.assertEqual(file_doc.attached_to_field, "file")
        self.assertEqual(duplicate.attached_to_field, "file")
        receipt = self._collection()
        self.assertEqual(receipt.evidence_file, file_doc.name)
        self.assertEqual(receipt.evidence_sha256, hashlib.sha256(source_bytes).hexdigest())
        snapshot = json.loads(receipt.evidence_snapshot)
        self.assertEqual(snapshot["file_sha256"], receipt.evidence_sha256)
        self.assertEqual(snapshot["file_name"], file_doc.name)
        frappe.set_user("Administrator")
        file_doc.file_name = "forged-replacement.txt"
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            file_doc.save(ignore_permissions=True)
        with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
            frappe.delete_doc("File", file_doc.name, ignore_permissions=True)
        file_doc.reload()
        retained = file_doc.get_content()
        retained_bytes = retained.encode("utf-8") if isinstance(retained, str) else retained
        self.assertEqual(retained_bytes, source_bytes)

    # --- Oldest-first allocation proposal (owner decision 2026-12-08) ---

    def _dated_container(self, arrival, *, label):
        frappe.set_user("Administrator")
        container = make_container(self.masters, lot_no="MONEY-LOT", inward_qty=100,
                                   container_no=f"OLDEST-{label}-{self.token}")
        # make_container defaults arrival_date to today; set or clear it explicitly.
        frappe.db.set_value("Fresko Container", container.name, "arrival_date", arrival)
        evidence = frappe.get_doc({"doctype": "Fresko Evidence", "container": container.name, "evidence_type": "Note",
                                   "notes": f"Synthetic oldest-first source {label} {self.token}"}).insert(ignore_permissions=True)
        return container.reload(), evidence

    def _waterfall(self, *, old_rate="600", new_rate="1000", receipt="1000", new_arrival="2026-09-10"):
        frappe.set_user("Administrator")
        frappe.db.set_value("Fresko Container", self.container.name, "arrival_date", "2026-09-01")
        newer, newer_evidence = self._dated_container(new_arrival, label="NEW")
        old_sale = self._sale(old_rate or "1", event="old", rate_known=old_rate is not None)
        new_sale = self._sale(new_rate, event="new", container=newer, evidence=newer_evidence)
        frappe.set_user("Administrator")
        slip_evidence = frappe.get_doc({"doctype": "Fresko Evidence", "container": self.container.name, "evidence_type": "Note",
                                        "notes": f"Synthetic pooled receipt {self.token}"}).insert(ignore_permissions=True)
        slip_evidence.container = None
        slip_evidence.save(ignore_permissions=True)
        coll = self._approve(self._collection(receipt, event="waterfall", customer=self.customer,
                                              source_evidence=slip_evidence.name), "collection")
        return coll, old_sale, new_sale, slip_evidence

    def _oldest_plan(self, coll, user=None):
        frappe.set_user(user or self.checker)
        return money.plan_oldest_first_allocation(collection=coll.name)

    def test_oldest_first_plan_pays_oldest_container_and_carries_forward(self):
        coll, old_sale, new_sale, _ = self._waterfall()
        plan = self._oldest_plan(coll)
        self.assertEqual([(a["sale"], a["amount"]) for a in plan["allocations"]],
                         [(old_sale.name, "600.00"), (new_sale.name, "400.00")])
        self.assertEqual(plan["proposed_amount"], "1000.00")
        self.assertEqual(plan["unallocated_remainder"], "0.00")
        self.assertTrue(plan["approval_required"])
        self.assertFalse(frappe.get_all(ALLOCATION, filters={"collection": coll.name}))

    def test_oldest_first_proposal_needs_review_and_approval_then_settles_in_order(self):
        coll, old_sale, new_sale, slip = self._waterfall()
        frappe.set_user(self.maker)
        result = money.propose_oldest_first_allocation(collection=coll.name, evidence=slip.name,
                                                       source_event_id=f"{self.token}:oldest")
        self.assertEqual({a["status"] for a in result["allocations"]}, {"REVIEW_PENDING"})
        self.assertEqual(self._receivable(old_sale)["cash_applied_amount"], "0.00")
        for entry in result["allocations"]:
            self.documents[ALLOCATION].append(entry["allocation"])
            frappe.set_user(self.checker)
            money.verify_payment_allocation(entry["allocation"])
            frappe.set_user(self.approver)
            money.approve_payment_allocation(entry["allocation"])
        self.assertEqual(self._receivable(old_sale)["outstanding_receivable"], "0.00")
        self.assertEqual(self._receivable(new_sale)["outstanding_receivable"], "600.00")
        frappe.set_user(self.maker)
        again = money.propose_oldest_first_allocation(collection=coll.name, evidence=slip.name,
                                                      source_event_id=f"{self.token}:oldest")
        self.assertTrue(again["replayed"])
        self.assertEqual(len(frappe.get_all(ALLOCATION, filters={"collection": coll.name})), 2)

    def test_payment_queue_skips_a_container_still_waiting_for_rates(self):
        coll, old_sale, new_sale, _ = self._waterfall(old_rate=None)
        plan = self._oldest_plan(coll)
        self.assertEqual([(a["sale"], a["amount"]) for a in plan["allocations"]], [(new_sale.name, "1000.00")])
        self.assertEqual([(w["container"], w["reason"]) for w in plan["awaiting_rates"]],
                         [(old_sale.container, "RATES_NOT_FINAL")])
        self.assertEqual([q["container"] for q in plan["queue"]], [new_sale.container])
        self.assertEqual(plan["unallocated_remainder"], "0.00")

    def test_payment_queue_includes_undated_containers_and_leaves_surplus(self):
        coll, old_sale, new_sale, _ = self._waterfall(receipt="2000", new_arrival=None)
        plan = self._oldest_plan(coll)
        self.assertEqual([(a["sale"], a["amount"]) for a in plan["allocations"]],
                         [(old_sale.name, "600.00"), (new_sale.name, "1000.00")])
        self.assertEqual(plan["unallocated_remainder"], "400.00")

    def test_payment_queue_follows_rates_final_time_not_arrival(self):
        # The newer container arrived first, but its rates were approved later.
        coll, old_sale, new_sale, _ = self._waterfall(new_arrival="2026-08-01")
        plan = self._oldest_plan(coll)
        self.assertEqual(plan["order_basis"], "RATES_FINAL")
        self.assertEqual([(a["sale"], a["amount"]) for a in plan["allocations"]],
                         [(old_sale.name, "600.00"), (new_sale.name, "400.00")])

    def test_payment_queue_manual_priority_moves_a_priced_container_first(self):
        coll, old_sale, new_sale, slip = self._waterfall()
        frappe.set_user(self.checker)
        plan = money.plan_oldest_first_allocation(collection=coll.name, priority=json.dumps([new_sale.container]))
        self.assertEqual(plan["order_basis"], "MANUAL_PRIORITY_THEN_RATES_FINAL")
        self.assertEqual([(q["container"], q["moved_up"]) for q in plan["queue"]],
                         [(new_sale.container, True), (old_sale.container, False)])
        self.assertEqual([(a["sale"], a["amount"]) for a in plan["allocations"]], [(new_sale.name, "1000.00")])
        with self.assertRaisesRegex(frappe.ValidationError, "PRIORITY_NOT_IN_QUEUE"):
            money.plan_oldest_first_allocation(collection=coll.name, priority=["NOT-A-QUEUED-CONTAINER"])
        with self.assertRaises(frappe.ValidationError):
            money.plan_oldest_first_allocation(collection=coll.name, priority=[new_sale.container, new_sale.container])
        frappe.set_user(self.maker)
        result = money.propose_oldest_first_allocation(collection=coll.name, evidence=slip.name,
                                                       source_event_id=f"{self.token}:priority", priority=[new_sale.container])
        self.assertEqual([(a["sale"], a["amount"], a["status"]) for a in result["allocations"]],
                         [(new_sale.name, "1000.00", "REVIEW_PENDING")])
        self.documents[ALLOCATION].extend(a["allocation"] for a in result["allocations"])

    def test_oldest_first_requires_attributed_eligible_receipt_and_maker(self):
        frappe.set_user("Administrator")
        frappe.db.set_value("Fresko Container", self.container.name, "arrival_date", "2026-09-01")
        self._sale("600", event="old")
        unattributed = self._approve(self._collection("100", event="unattributed"), "collection")
        with self.assertRaisesRegex(frappe.ValidationError, "DEBTOR_UNATTRIBUTED"):
            self._oldest_plan(unattributed)
        pending = self._approve(self._collection(
            "100", event="pending-bank", customer=self.customer, payment_channel="BANK", bank_state="PENDING",
            source_classification="RTGS_NEFT", rail="RTGS", bank_reference=f"OLDEST-{self.token}",
            bank_account=self._bank_account()), "collection")
        with self.assertRaisesRegex(frappe.ValidationError, "BANK_PENDING_INELIGIBLE"):
            self._oldest_plan(pending)
        coll = self._approve(self._collection("100", event="attributed", customer=self.customer), "collection")
        self.assertEqual(self._oldest_plan(coll, user=self.approver)["proposed_amount"], "100.00")
        frappe.set_user(self.approver)
        with self.assertRaises(frappe.PermissionError):
            money.propose_oldest_first_allocation(collection=coll.name, evidence=self.evidence.name,
                                                  source_event_id=f"{self.token}:approver")
        self.assertFalse(frappe.get_all(ALLOCATION, filters={"collection": coll.name}))

    def test_payment_sheet_lists_attributed_receipt_with_container_splits(self):
        from fresko_universe import reporting_engine
        coll, old_sale, new_sale, slip = self._waterfall()
        frappe.set_user(self.maker)
        result = money.propose_oldest_first_allocation(collection=coll.name, evidence=slip.name,
                                                       source_event_id=f"{self.token}:sheet")
        for entry in result["allocations"]:
            self.documents[ALLOCATION].append(entry["allocation"])
            frappe.set_user(self.checker)
            money.verify_payment_allocation(entry["allocation"])
            frappe.set_user(self.approver)
            money.approve_payment_allocation(entry["allocation"])
        frappe.set_user("Administrator")
        grant = frappe.get_doc({"doctype": "User Permission", "user": self.checker, "allow": "Company",
                                "for_value": self.container.company}).insert(ignore_permissions=True)
        try:
            frappe.set_user(self.checker)
            sheet = reporting_engine.execute_payment_sheet(self.customer)
        finally:
            frappe.set_user("Administrator")
            frappe.delete_doc("User Permission", grant.name, ignore_permissions=True, force=True)
        receipts = [r for r in sheet["rows"] if r["row_type"] == "RECEIPT"]
        self.assertEqual([(r["entry_no"], r["source_references"], r["amount"], r["state"]) for r in receipts],
                         [(1, coll.name, "1000.00", "CASH_DECLARED")])
        old_no = frappe.db.get_value("Fresko Container", old_sale.container, "container_no")
        new_no = frappe.db.get_value("Fresko Container", new_sale.container, "container_no")
        self.assertEqual(receipts[0]["allocated_to"], f"{old_no}: 600.00; {new_no}: 400.00")
        self.assertEqual(receipts[0]["unallocated_amount"], "0.00")
        total = next(r for r in sheet["rows"] if r["row_type"] == "RECEIPTS_TOTAL")
        self.assertEqual((total["amount"], total["allocated_amount"]), ("1000.00", "1000.00"))
        self.assertTrue(sheet["read_only"])

    def _expense(self, amount="100.00", *, event="expense", **changes):
        args = {
            "company": self.container.company, "container": self.container.name, "expense_category": "CUSTOMS_DUTY",
            "payee": f"Synthetic CHA {self.token}", "amount": amount, "incurred_at": "2026-09-21 09:00:00",
            "evidence": self.evidence.name, "source_event_id": f"{self.token}:{event}",
            "currency": self.masters["currency"], "bill_reference": f"SYN-BILL-{event}",
        }
        args.update(changes)
        frappe.set_user(self.maker)
        result = money.propose_expense(**args)
        return frappe.get_doc(EXPENSE, result["name"])

    def _expense_sheet(self):
        from fresko_universe import reporting_engine
        frappe.set_user("Administrator")
        grant = frappe.get_doc({"doctype": "User Permission", "user": self.checker, "allow": "Company",
                                "for_value": self.container.company}).insert(ignore_permissions=True)
        try:
            frappe.set_user(self.checker)
            return reporting_engine.execute_report("expense_sheet", self.container.name)
        finally:
            frappe.set_user("Administrator")
            frappe.delete_doc("User Permission", grant.name, ignore_permissions=True, force=True)

    def test_container_expense_needs_maker_checker_approver_and_is_permanent(self):
        bill = self._expense("25000.00")
        self.assertEqual((bill.status, bill.version, bill.paid_by), ("DRAFT", 1, "FRESKO"))
        replay = money.propose_expense(
            company=self.container.company, container=self.container.name, expense_category="CUSTOMS_DUTY",
            payee=f"Synthetic CHA {self.token}", amount="25000.00", incurred_at="2026-09-21 09:00:00",
            evidence=self.evidence.name, source_event_id=f"{self.token}:expense",
            currency=self.masters["currency"], bill_reference="SYN-BILL-expense")
        self.assertTrue(replay["replayed"])
        with self.assertRaises(frappe.ValidationError):
            money.propose_expense(
                company=self.container.company, container=self.container.name, expense_category="CUSTOMS_DUTY",
                payee=f"Synthetic CHA {self.token}", amount="25001.00", incurred_at="2026-09-21 09:00:00",
                evidence=self.evidence.name, source_event_id=f"{self.token}:expense", currency=self.masters["currency"])
        money.submit_expense(bill.name)
        with self.assertRaises(frappe.PermissionError):
            money.verify_expense(bill.name)
        frappe.set_user(self.checker)
        money.verify_expense(bill.name)
        with self.assertRaises(frappe.PermissionError):
            money.approve_expense(bill.name)
        frappe.set_user(self.approver)
        money.approve_expense(bill.name)
        bill.reload()
        self.assertEqual(bill.status, "APPROVED")
        self.assertEqual([e["action"] for e in json.loads(bill.decision_history)], ["CREATE", "SUBMIT", "VERIFY", "APPROVE"])
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc(EXPENSE, bill.name).save()
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(EXPENSE, bill.name, force=True)
        frappe.set_user(self.salesperson)
        try:
            visible = frappe.get_list(EXPENSE, filters={"name": bill.name})
        except frappe.PermissionError:
            visible = []
        self.assertEqual(visible, [], "Salespeople never see pooled money records")

        pending = self._expense("300.00", event="expense-pending")
        sheet = self._expense_sheet()
        lines = {r["expense"]: r for r in sheet["rows"] if r["row_type"] == "EXPENSE_LINE"}
        self.assertEqual((lines[bill.name]["state"], lines[bill.name]["amount"]), ("FINAL", "25000.00"))
        self.assertEqual(lines[pending.name]["state"], "AWAITING_APPROVAL")
        total = next(r for r in sheet["rows"] if r["row_type"] == "EXPENSES_TOTAL")
        self.assertIsNone(total["amount"], "a pending bill keeps the total UNKNOWN, never a partial number")

    def test_debtor_paid_expense_needs_approved_setoff_within_its_amount(self):
        with self.assertRaises(frappe.ValidationError):
            self._expense(event="expense-no-setoff", paid_by="DEBTOR_ON_BEHALF", paid_by_customer=self.customer)
        discount = self._adjustment("500.00", event="discount")
        with self.assertRaises(frappe.ValidationError):
            self._expense(event="expense-discount", paid_by="DEBTOR_ON_BEHALF", paid_by_customer=self.customer,
                          setoff_adjustment=discount.name)
        setoff = self._adjustment("500.00", event="setoff", adjustment_type="CUSTOMER_PAID_EXPENSE_SETOFF")
        with self.assertRaises(frappe.ValidationError):
            self._expense(event="expense-fresko-with-setoff", setoff_adjustment=setoff.name)
        first = self._expense("300.00", event="expense-sns-1", expense_category="CLEARING_AGENT",
                              paid_by="DEBTOR_ON_BEHALF", paid_by_customer=self.customer, setoff_adjustment=setoff.name)
        self._review(first, "expense")
        frappe.set_user(self.approver)
        with self.assertRaises(frappe.ValidationError):
            money.approve_expense(first.name)
        self._approve(setoff, "adjustment")
        frappe.set_user(self.approver)
        money.approve_expense(first.name)
        second = self._expense("250.00", event="expense-sns-2", expense_category="CLEARING_AGENT",
                               paid_by="DEBTOR_ON_BEHALF", paid_by_customer=self.customer, setoff_adjustment=setoff.name)
        self._review(second, "expense")
        frappe.set_user(self.approver)
        with self.assertRaisesRegex(frappe.ValidationError, "SETOFF_CAP_EXCEEDED"):
            money.approve_expense(second.name)
        sheet = self._expense_sheet()
        paid_by = {r["paid_by"]: r["amount"] for r in sheet["rows"] if r["row_type"] == "PAID_BY_TOTAL"}
        self.assertIsNone(paid_by["DEBTOR_ON_BEHALF"], "the unapproved second bill keeps the debtor-paid total UNKNOWN")
        line = next(r for r in sheet["rows"] if r.get("expense") == first.name)
        self.assertEqual((line["state"], line["setoff_adjustment"]), ("FINAL", setoff.name))

    def test_expense_correction_supersedes_and_history_keeps_old_amount(self):
        old = self._approve(self._expense("100.00", event="expense-old"), "expense")
        before = str(frappe.utils.now_datetime())
        new = self._expense("120.00", event="expense-new", supersedes=old.name, reason="Bill re-issued")
        self._approve(new, "expense")
        old.reload()
        self.assertEqual((old.status, old.superseded_by, old.amount), ("SUPERSEDED", new.name, "100.00"))
        frappe.set_user(self.checker)
        live = {e["name"]: e["status"] for e in money.get_container_expenses(self.container.name)["expenses"]}
        self.assertEqual((live[old.name], live[new.name]), ("SUPERSEDED", "APPROVED"))
        then = {e["name"]: e["status"] for e in money.get_container_expenses(self.container.name, before)["expenses"]}
        self.assertEqual(then[old.name], "APPROVED")
        self.assertNotIn(new.name, then)

    def test_debtor_cycle_logs_steps_and_queries_permanently(self):
        from fresko_universe import cycle
        base = {"container": self.container.name, "customer": self.customer}
        frappe.set_user(self.maker)
        asked = cycle.record_cycle_step(**base, step="RATES_ASKED", source_event_id=f"{self.token}:asked",
                                        occurred_at="2026-09-21 09:00:00")
        self.assertTrue(cycle.record_cycle_step(**base, step="RATES_ASKED", source_event_id=f"{self.token}:asked",
                                                occurred_at="2026-09-21 09:00:00")["replayed"])
        with self.assertRaisesRegex(frappe.ValidationError, "IDEMPOTENCY_PAYLOAD_CONFLICT"):
            cycle.record_cycle_step(**base, step="PAYMENT_ASKED", source_event_id=f"{self.token}:asked")
        cycle.record_cycle_step(**base, step="SALE_SHEET_SHARED", source_event_id=f"{self.token}:shared",
                                occurred_at="2026-09-23 18:00:00")
        with self.assertRaises(frappe.ValidationError):
            cycle.record_cycle_step(**base, step="QUERY_RAISED", source_event_id=f"{self.token}:q-bad", query_kind="QUANTITY")
        query = cycle.record_cycle_step(**base, step="QUERY_RAISED", source_event_id=f"{self.token}:q1",
                                        query_kind="QUANTITY", query_amount="1400.00", description="1 box extra")
        frappe.set_user(self.checker)
        view = cycle.get_container_cycle(self.container.name)["debtors"][0]
        self.assertEqual((view["stage"], [q["query"] for q in view["open_queries"]]), ("SALE_SHEET_SHARED", [query["name"]]))
        cycle.record_cycle_step(**base, step="QUERY_RESOLVED", source_event_id=f"{self.token}:r1",
                                resolves=query["name"], resolution_reference="Superseding sale")
        with self.assertRaisesRegex(frappe.ValidationError, "already resolved"):
            cycle.record_cycle_step(**base, step="QUERY_RESOLVED", source_event_id=f"{self.token}:r2",
                                    resolves=query["name"], resolution_reference="Again")
        summary = cycle.get_debtor_cycle(self.customer)["containers"][self.container.name]
        self.assertEqual((summary["open_queries"], summary["resolved_queries"][0]["resolved_by"]), ([], "Superseding sale"))
        frappe.set_user("Administrator")
        with self.assertRaises(frappe.PermissionError):
            frappe.get_doc("Fresko Debtor Cycle Event", asked["name"]).save()
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc("Fresko Debtor Cycle Event", asked["name"], force=True)
        frappe.set_user(self.salesperson)
        with self.assertRaises(frappe.PermissionError):
            cycle.record_cycle_step(**base, step="PAYMENT_ASKED", source_event_id=f"{self.token}:sales")

    @staticmethod
    def _cleanup_test_files(file_names, evidence_names):
        # Scope by this test's Evidence identity even if a faulty binding chose
        # the other duplicate File. Removing entire owned rows clears snapshots.
        frappe.set_user("Administrator")
        collections = frappe.get_all(COLLECTION, filters={"source_evidence": ("in", evidence_names)}, pluck="name")
        if collections:
            frappe.db.delete("Fresko Exception", {"collection": ("in", collections)})
            frappe.db.delete(COLLECTION, {"name": ("in", collections)})
        for evidence_name in evidence_names:
            if frappe.db.exists("Fresko Evidence", evidence_name):
                frappe.db.set_value("Fresko Evidence", evidence_name, "file", None, update_modified=False)
        for file_name in set(file_names):
            if frappe.db.exists("File", file_name):
                attached_to = frappe.db.get_value("File", file_name, ["attached_to_doctype", "attached_to_name"])
                if attached_to[0] != "Fresko Evidence" or attached_to[1] not in evidence_names:
                    raise AssertionError("Refusing to clean a File outside the synthetic test Evidence")
                frappe.delete_doc("File", file_name, ignore_permissions=True)

    def _cleanup_committed_rows(self):
        """Surgical cleanup of fixture rows committed for real worker connections."""
        frappe.set_user("Administrator")
        frappe.db.rollback()
        frappe.db.delete("Fresko Exception", {"container": self.container.name})
        collections = list(set(self.documents[COLLECTION]))
        if collections:
            frappe.db.delete("Fresko Exception", {"collection": ("in", collections)})
        for dt in (APPLICATION, ALLOCATION, ADJUSTMENT, COLLECTION):
            names = list(set(self.documents[dt]))
            if names:
                frappe.db.delete(dt, {"name": ("in", names)})
        sales = list(set(self.documents[SALE]))
        if sales:
            frappe.db.delete("Fresko Commercial Sale Line", {"parent": ("in", sales)})
            frappe.db.delete(SALE, {"name": ("in", sales)})
        aliases = list(set(self.documents["Fresko Party Alias Mapping"]))
        if aliases:
            frappe.db.delete("Fresko Party Alias Mapping", {"name": ("in", aliases)})
        frappe.db.delete("Fresko Evidence", {"name": self.evidence.name})
        frappe.db.delete("Fresko Container Lot", {"parent": self.container.name})
        frappe.db.delete("Fresko Container", {"name": self.container.name})
        frappe.db.delete("Customer", {"name": self.customer})
        frappe.db.commit()

    def _race_approve(self, allocations):
        site = frappe.local.site
        barrier = threading.Barrier(2)
        outcomes = Queue()

        def worker(name):
            frappe.init(site=site)
            frappe.connect()
            try:
                frappe.set_user(self.approver)
                barrier.wait(timeout=20)
                money.approve_payment_allocation(name)
                frappe.db.commit()
                outcomes.put((name, "OK", ""))
            except Exception as exc:
                frappe.db.rollback()
                outcomes.put((name, "DENIED", str(exc)))
            finally:
                frappe.destroy()

        threads = [threading.Thread(target=worker, args=(row.name,)) for row in allocations]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(thread.is_alive() for thread in threads), "Money allocation worker hung")
        self.assertEqual(outcomes.qsize(), 2)
        frappe.db.rollback()
        result = [outcomes.get_nowait(), outcomes.get_nowait()]
        self.assertEqual([row[1] for row in result].count("OK"), 1, result)
        self.assertEqual([row[1] for row in result].count("DENIED"), 1, result)
        return next(row[2] for row in result if row[1] == "DENIED")

    def test_two_connections_cannot_spend_one_receipt_twice(self):
        receipt = self._approve(self._collection(), "collection")
        first, second = self._sale(), self._sale(event="second-sale")
        allocations = [self._review(self._allocation(receipt, "600", sale=first, event="race-a"), "payment_allocation"),
                       self._review(self._allocation(receipt, "600", sale=second, event="race-b"), "payment_allocation")]
        self.addCleanup(self._cleanup_committed_rows)
        frappe.db.commit()
        denial = self._race_approve(allocations)
        self.assertIn("COLLECTION_CAP_EXCEEDED", denial)
        self.assertEqual(self._position(receipt)["allocated_amount"], "600.00")
        self.assertEqual(self._position(receipt)["unallocated_amount"], "400.00")
        self.assertEqual(physical_snapshot(self.container.name)["posted_physical_total"], 0)

    def test_two_connections_cannot_overpay_one_sale(self):
        sale = self._sale()
        first = self._approve(self._collection("600", event="receipt-a"), "collection")
        second = self._approve(self._collection("600", event="receipt-b"), "collection")
        allocations = [self._review(self._allocation(first, "600", sale=sale, event="race-a"), "payment_allocation"),
                       self._review(self._allocation(second, "600", sale=sale, event="race-b"), "payment_allocation")]
        self.addCleanup(self._cleanup_committed_rows)
        frappe.db.commit()
        denial = self._race_approve(allocations)
        self.assertIn("SALE_RECEIVABLE_CAP_EXCEEDED", denial)
        self.assertEqual(self._receivable(sale)["cash_applied_amount"], "600.00")
        self.assertEqual(self._receivable(sale)["outstanding_receivable"], "400.00")

    def test_frappe_rpc_preserves_transport_cmd_and_rejects_forged_actor(self):
        frappe.set_user(self.maker)
        args = {"company": self.container.company, "source_namespace": "synthetic-rpc",
                "source_event_id": self.token, "direction": "UNKNOWN", "amount": None,
                "payment_channel": "UNKNOWN"}
        result = frappe.call(money.create_collection, cmd="fresko_universe.money.create_collection", **args)
        doc = self._doc(COLLECTION, result)
        self.assertEqual(doc.prepared_by, self.maker)
        before = frappe.db.count(COLLECTION)
        with self.assertRaises(frappe.ValidationError):
            frappe.call(money.create_collection, cmd="fresko_universe.money.create_collection",
                        approved_by=self.approver, **{**args, "source_event_id": self.token + "-forged"})
        self.assertEqual(frappe.db.count(COLLECTION), before)

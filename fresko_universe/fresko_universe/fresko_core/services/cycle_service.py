"""Debtor cycle log: rates asked, sale sheet shared, payment asked, queries.

Each step is an append-only event for one Container and debtor. Nothing here
changes a Sale, receipt or balance: a query is resolved by a correction made in
the ledger (for example a superseding Sale or a set-off), and the resolving
event names that correction.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import frappe

from fresko_universe.fresko_core.services import money_service as money

CYCLE = "Fresko Debtor Cycle Event"
STEPS = ("RATES_ASKED", "SALE_SHEET_SHARED", "PAYMENT_ASKED", "QUERY_RAISED", "QUERY_RESOLVED")
QUERY_KINDS = ("QUANTITY", "RATE", "PAYMENT", "EXPENSE", "OTHER")
_SCOPE = ContextVar("cycle_service_write", default=False)
_PAYLOAD_FIELDS = ("company", "container", "customer", "step", "occurred_at", "query_kind", "query_amount",
                   "description", "resolves", "resolution_reference", "evidence", "source_event_id")


def _reader(user: str | None = None) -> set[str]:
    roles = money._roles(user)
    if not roles & {"Fresko Accounts", "Fresko Approver"}:
        money._fail("Debtor cycle requires the Accounts or Approver role", True)
    return roles


def _payload(doc_or_dict) -> dict[str, Any]:
    # One canonical text form for both a fresh payload and a stored row.
    get = doc_or_dict.get
    return {field: (str(get(field)) if get(field) not in (None, "") else None) for field in _PAYLOAD_FIELDS}


@contextmanager
def _write():
    token = _SCOPE.set(True)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def record_cycle_step(
    *,
    container: str,
    customer: str,
    step: str,
    source_event_id: str,
    occurred_at: str | None = None,
    query_kind: str | None = None,
    query_amount: str | None = None,
    description: str | None = None,
    resolves: str | None = None,
    resolution_reference: str | None = None,
    evidence: str | None = None
) -> dict[str, Any]:
    _reader()
    parent = money._linked("Fresko Container", container)
    money._linked("Customer", customer)
    if step not in STEPS:
        money._fail("Invalid cycle step")
    query_kind, query_amount, resolves = query_kind or None, query_amount or None, resolves or None
    resolution_reference, evidence, description = resolution_reference or None, evidence or None, description or None
    if description is not None and (not isinstance(description, str) or len(description) > 500):
        money._fail("description must be text of at most 500 characters")
    if step == "QUERY_RAISED":
        if query_kind not in QUERY_KINDS or not description:
            money._fail("A query needs what it is about and a description")
        if query_amount is not None:
            query_amount = money._decimal(query_amount, "query_amount", 2)
    elif query_kind or query_amount:
        money._fail("Only a raised query has a kind or amount")
    resolved_key = None
    if step == "QUERY_RESOLVED":
        if not resolves:
            money._fail("Name the query being resolved")
        money._text(resolution_reference, "resolution_reference")
        raised = frappe.get_doc(CYCLE, resolves)
        if raised.step != "QUERY_RAISED" or raised.container != parent.name or raised.customer != customer:
            money._fail("That is not an open query for this Container and debtor")
        resolved_key = money._hash([parent.company, resolves])
    elif resolves or resolution_reference:
        money._fail("Only a resolving step names a query and resolution")
    if evidence:
        ev_co = money._evidence(evidence, parent.name)
        if ev_co and ev_co != parent.company:
            money._fail("Evidence company mismatch")
    payload = {
        "company": parent.company, "container": parent.name, "customer": customer, "step": step,
        "occurred_at": money._time(occurred_at, "occurred_at") if occurred_at else str(money._now()),
        "query_kind": query_kind, "query_amount": query_amount, "description": description,
        "resolves": resolves, "resolution_reference": resolution_reference, "evidence": evidence,
        "source_event_id": money._text(source_event_id, "source_event_id"),
    }
    key = money._key(parent.company, "debtor-cycle", source_event_id)
    existing = frappe.db.get_value(CYCLE, {"source_event_key": key}, "name")
    if existing:
        prior = frappe.get_doc(CYCLE, existing)
        if not occurred_at:
            payload["occurred_at"] = prior.occurred_at  # a redelivery without a time keeps the original
        if _payload(prior) != _payload(payload):
            money._fail("IDEMPOTENCY_PAYLOAD_CONFLICT")
        return _response(prior, True)
    if resolved_key and frappe.db.exists(CYCLE, {"resolved_query_key": resolved_key}):
        money._fail("That query is already resolved")
    doc = frappe.get_doc({"doctype": CYCLE, "naming_series": "CYC-.YYYY.-", **payload,
                          "resolved_query_key": resolved_key, "source_event_key": key,
                          "payload_sha256": money._hash(_payload(payload)),
                          "recorded_by": frappe.session.user, "recorded_at": money._now()})
    with _write():
        doc.insert(ignore_permissions=True)
    return _response(doc)


def _response(doc, replayed: bool = False) -> dict[str, Any]:
    return {"name": doc.name, "step": doc.step, "container": doc.container, "customer": doc.customer,
            "occurred_at": str(doc.occurred_at), "replayed": replayed}


_FIELDS = ["name", "container", "customer", "step", "occurred_at", "query_kind", "query_amount",
           "description", "resolves", "resolution_reference", "recorded_by"]


def _summarize(rows) -> list[dict[str, Any]]:
    debtors: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = debtors.setdefault(row.customer, {"customer": row.customer, "last": {}, "queries": {}, "events": []})
        entry["events"].append({k: (str(v) if v is not None else None) for k, v in row.items()})
        entry["last"][row.step] = str(row.occurred_at)
        if row.step == "QUERY_RAISED":
            entry["queries"][row.name] = {"query": row.name, "kind": row.query_kind, "amount": row.query_amount,
                                          "description": row.description, "raised_at": str(row.occurred_at),
                                          "resolved_by": None}
        elif row.step == "QUERY_RESOLVED" and row.resolves in entry["queries"]:
            entry["queries"][row.resolves]["resolved_by"] = row.resolution_reference
    result = []
    for entry in debtors.values():
        queries = list(entry.pop("queries").values())
        last = entry["last"]
        stage = next((s for s in ("PAYMENT_ASKED", "SALE_SHEET_SHARED", "RATES_ASKED") if s in last), "NOT_STARTED")
        result.append({**entry, "stage": stage, "open_queries": [q for q in queries if not q["resolved_by"]],
                       "resolved_queries": [q for q in queries if q["resolved_by"]]})
    return result


def get_container_cycle(container: str, customer: str | None = None) -> dict[str, Any]:
    """Where each debtor stands for one Container, with open queries. Read-only."""
    _reader()
    parent = money._linked("Fresko Container", container)
    filters = {"container": parent.name, "company": parent.company}
    if customer:
        filters["customer"] = customer
    rows = frappe.get_all(CYCLE, filters=filters, order_by="occurred_at asc, name asc", limit_page_length=0, fields=_FIELDS)
    return {"container": parent.name, "company": parent.company, "debtors": _summarize(rows), "read_only": True}


def get_debtor_cycle(customer: str) -> dict[str, Any]:
    """One debtor's cycle on every Container the user may read. Read-only."""
    _reader()
    money._linked("Customer", customer)
    rows = frappe.get_all(CYCLE, filters={"customer": customer}, order_by="occurred_at asc, name asc",
                          limit_page_length=0, fields=_FIELDS)
    containers, allowed = {}, {}
    for row in rows:
        if row.container not in allowed:
            try:
                money._linked("Fresko Container", row.container)
                allowed[row.container] = True
            except frappe.PermissionError:
                allowed[row.container] = False
        if allowed[row.container]:
            containers.setdefault(row.container, []).append(row)
    summary = {}
    for name, items in containers.items():
        entry = _summarize(items)[0]
        entry.pop("events")
        summary[name] = entry
    return {"customer": customer, "containers": summary, "read_only": True}


def validate_cycle_event(doc):
    if not _SCOPE.get():
        money._fail("Debtor cycle events are service-only; direct writes and imports are forbidden", True)
    if doc.get_doc_before_save():
        money._fail("Debtor cycle events are permanent; record a new step instead", True)
    if money._hash(_payload(doc)) != doc.payload_sha256:
        money._fail("Debtor cycle payload hash mismatch")


def forbid_cycle_change(doc, *args, **kwargs):
    money._fail("Debtor cycle events are permanent audit records and cannot be deleted or renamed", True)


def cycle_permission_query(user: str | None = None) -> str:
    return money.money_permission_query(CYCLE, user)


def cycle_has_permission(doc, ptype: str | None = None, user: str | None = None) -> bool:
    if (ptype or "read") not in money.READ_TYPES:
        return False
    try:
        _reader(user or frappe.session.user)
    except frappe.PermissionError:
        return False
    return True

"""Whitelisted debtor-cycle API: record a step, read where a container stands."""
from __future__ import annotations

import frappe

from fresko_universe.fresko_core.services import cycle_service as service


def _reject_unexpected(fields):
    # Frappe RPC adds cmd when dispatching form_dict; it is transport metadata.
    fields.pop("cmd", None)
    if fields:
        frappe.throw("Unexpected debtor cycle fields", frappe.ValidationError)


@frappe.whitelist(methods=['POST'])
def record_cycle_step(*, container: str, customer: str, step: str, source_event_id: str, occurred_at: str | None=None, query_kind: str | None=None, query_amount: str | None=None, description: str | None=None, resolves: str | None=None, resolution_reference: str | None=None, evidence: str | None=None, **unexpected):
    _reject_unexpected(unexpected)
    return service.record_cycle_step(container=container, customer=customer, step=step, source_event_id=source_event_id, occurred_at=occurred_at, query_kind=query_kind, query_amount=query_amount, description=description, resolves=resolves, resolution_reference=resolution_reference, evidence=evidence)


@frappe.whitelist()
def get_container_cycle(container: str, customer: str | None=None, **unexpected):
    _reject_unexpected(unexpected)
    return service.get_container_cycle(container=container, customer=customer)


@frappe.whitelist()
def get_debtor_cycle(customer: str, **unexpected):
    _reject_unexpected(unexpected)
    return service.get_debtor_cycle(customer=customer)

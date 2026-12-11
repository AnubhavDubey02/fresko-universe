"""Seeded upgrade proof for the Container Expense ledger.

Migration creates `Fresko Container Expense` empty. It must not fabricate any
expense, and must not change an existing Receivable Adjustment that a
debtor-paid expense may later name as its set-off.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import frappe

EXPENSE = "Fresko Container Expense"
ADJUSTMENT = "Fresko Receivable Adjustment"
FIELDS = {
    "container": "Link", "expense_category": "Select", "payee": "Data", "paid_by": "Select",
    "paid_by_customer": "Link", "setoff_adjustment": "Link", "amount": "Data", "currency": "Link",
    "evidence": "Link", "effective_at": "Datetime", "source_payload": "Long Text",
    "payload_sha256": "Data", "decision_history": "Long Text", "version": "Int",
}
UNIQUE = ("source_event_key", "active_expense_key")
STATE = "container_expense_upgrade_seed.json"
FIRST = "container_expense_upgrade_first.json"


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _path(name):
    return Path(frappe.get_site_path("private", name))


def _write(name, value):
    path = _path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, indent=2, default=str) + "\n")


def _read(name):
    return json.loads(_path(name).read_text())


def _adjustments():
    if not frappe.db.table_exists(ADJUSTMENT, cached=False):
        return []
    rows = frappe.db.sql(
        f"SELECT name, customer, adjustment_type, amount, status, payload_sha256 FROM `tab{ADJUSTMENT}` ORDER BY name",
        as_dict=True,
    )
    return json.loads(json.dumps(rows, sort_keys=True, default=str))


def seed_phase1():
    """Phase 1 predates the expense ledger; record that it is absent."""
    _require(not frappe.db.exists("DocType", EXPENSE), f"Baseline already contains {EXPENSE}")
    _require(not frappe.db.table_exists(EXPENSE, cached=False), f"Baseline already contains table {EXPENSE}")
    _write(STATE, {"adjustments": _adjustments()})
    print("Container expense seed: expense ledger absent on the baseline")


def _snapshot():
    seed = _read(STATE)
    _require(frappe.db.table_exists(EXPENSE, cached=False), f"Missing migrated table {EXPENSE}")
    frappe.clear_cache(doctype=EXPENSE)
    meta = frappe.get_meta(EXPENSE, cached=False)
    for field, kind in FIELDS.items():
        df = meta.get_field(field)
        _require(df and df.fieldtype == kind, f"Wrong {EXPENSE}.{field} schema")
        _require(int(df.read_only or 0) == 1, f"{EXPENSE}.{field} must be read-only")
    count = frappe.db.count(EXPENSE)
    _require(count == 0, f"Migration fabricated {count} expense(s)")
    indexes = frappe.db.sql(f"SHOW INDEX FROM `tab{EXPENSE}`", as_dict=True)
    for field in UNIQUE:
        _require(any(row.Column_name == field and not int(row.Non_unique) for row in indexes),
                 f"Missing unique index {EXPENSE}.{field}")
    adjustments = _adjustments()
    _require(adjustments == seed["adjustments"] or not seed["adjustments"],
             "Migration changed an existing Receivable Adjustment")
    return {"adjustments": adjustments, "fields": FIELDS, "expense_count": count}


def verify_first_migrate():
    _write(FIRST, _snapshot())
    print("Container expense first migration: empty ledger created, adjustments unchanged")


def verify_second_migrate():
    _require(_snapshot() == _read(FIRST), "Container expense second migration is not idempotent")
    print("Container expense second migration: identical snapshot")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("stage", choices=("seed_phase1", "verify_first_migrate", "verify_second_migrate"))
    args = parser.parse_args()
    cwd = Path.cwd()
    sites = cwd / "sites" if (cwd / "sites").is_dir() else cwd
    os.chdir(sites)
    frappe.init(site=args.site, sites_path=".")
    frappe.connect()
    try:
        globals()[args.stage]()
        frappe.db.commit()
    except Exception:
        frappe.db.rollback()
        raise
    finally:
        frappe.destroy()
        os.chdir(cwd)


if __name__ == "__main__":
    main()

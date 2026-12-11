"""Seeded upgrade proof for the Debtor Cycle log.

Migration creates `Fresko Debtor Cycle Event` empty. It must not fabricate any
cycle step or query, and must not change an existing Receivable Adjustment.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import frappe

CYCLE = "Fresko Debtor Cycle Event"
ADJUSTMENT = "Fresko Receivable Adjustment"
FIELDS = {
    "container": "Link", "customer": "Link", "step": "Select", "occurred_at": "Datetime",
    "query_kind": "Select", "query_amount": "Data", "resolves": "Link", "evidence": "Link",
    "payload_sha256": "Data",
}
UNIQUE = ("source_event_key", "resolved_query_key")
STATE = "debtor_cycle_upgrade_seed.json"
FIRST = "debtor_cycle_upgrade_first.json"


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
    """Phase 1 predates the debtor cycle log; record that it is absent."""
    _require(not frappe.db.exists("DocType", CYCLE), f"Baseline already contains {CYCLE}")
    _require(not frappe.db.table_exists(CYCLE, cached=False), f"Baseline already contains table {CYCLE}")
    _write(STATE, {"adjustments": _adjustments()})
    print("Debtor cycle seed: cycle log absent on the baseline")


def _snapshot():
    seed = _read(STATE)
    _require(frappe.db.table_exists(CYCLE, cached=False), f"Missing migrated table {CYCLE}")
    frappe.clear_cache(doctype=CYCLE)
    meta = frappe.get_meta(CYCLE, cached=False)
    for field, kind in FIELDS.items():
        df = meta.get_field(field)
        _require(df and df.fieldtype == kind, f"Wrong {CYCLE}.{field} schema")
        _require(int(df.read_only or 0) == 1, f"{CYCLE}.{field} must be read-only")
    count = frappe.db.count(CYCLE)
    _require(count == 0, f"Migration fabricated {count} cycle event(s)")
    indexes = frappe.db.sql(f"SHOW INDEX FROM `tab{CYCLE}`", as_dict=True)
    for field in UNIQUE:
        _require(any(row.Column_name == field and not int(row.Non_unique) for row in indexes),
                 f"Missing unique index {CYCLE}.{field}")
    adjustments = _adjustments()
    _require(adjustments == seed["adjustments"] or not seed["adjustments"],
             "Migration changed an existing Receivable Adjustment")
    return {"adjustments": adjustments, "fields": FIELDS, "event_count": count}


def verify_first_migrate():
    _write(FIRST, _snapshot())
    print("Debtor cycle first migration: empty log created, adjustments unchanged")


def verify_second_migrate():
    _require(_snapshot() == _read(FIRST), "Debtor cycle second migration is not idempotent")
    print("Debtor cycle second migration: identical snapshot")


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

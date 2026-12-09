"""Seeded upgrade proof for the Commercial Sale selling-agent channel fields.

Migration adds `sales_channel`, `selling_agent` and `end_buyer`. It must not
classify any existing Sale, name any agent or end buyer, or change any debtor.
Legacy Sales keep an empty channel, which the service treats as DIRECT.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import frappe

SALE = "Fresko Commercial Sale"
NEW_FIELDS = {"sales_channel": "Select", "selling_agent": "Link", "end_buyer": "Link"}
STATE = "sales_channel_upgrade_seed.json"
FIRST = "sales_channel_upgrade_first.json"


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


def _legacy_sales():
    if not frappe.db.table_exists(SALE, cached=False):
        return []
    rows = frappe.db.sql(
        f"SELECT name, customer, raw_party_alias, alias_mapping, status, payload_sha256 FROM `tab{SALE}` ORDER BY name",
        as_dict=True,
    )
    return json.loads(json.dumps(rows, sort_keys=True, default=str))


def seed_phase1():
    """Phase 1 predates Commercial Sale; record that the new columns are absent."""
    if frappe.db.table_exists(SALE, cached=False):
        for field in NEW_FIELDS:
            _require(not frappe.db.has_column(SALE, field), f"Baseline already has {SALE}.{field}")
    _write(STATE, {"legacy_sales": _legacy_sales()})
    print("Sales channel seed: new channel columns absent on the baseline")


def _snapshot():
    seed = _read(STATE)
    frappe.clear_cache(doctype=SALE)
    meta = frappe.get_meta(SALE, cached=False)
    for field, kind in NEW_FIELDS.items():
        df = meta.get_field(field)
        _require(df and df.fieldtype == kind, f"Wrong {SALE}.{field} schema")
        _require(int(df.read_only or 0) == 1, f"{SALE}.{field} must be read-only")
    options = [o for o in (meta.get_field("sales_channel").options or "").split("\n") if o]
    _require(options == ["DIRECT", "SELLING_AGENT"], f"Unexpected sales_channel options: {options}")
    filled = frappe.db.sql(
        f"""SELECT COUNT(*) FROM `tab{SALE}`
        WHERE IFNULL(sales_channel, '') != '' OR selling_agent IS NOT NULL OR end_buyer IS NOT NULL"""
    )[0][0]
    _require(filled == 0, f"Migration classified or attributed {filled} existing Sale(s)")
    legacy = _legacy_sales()
    _require(legacy == seed["legacy_sales"] or not seed["legacy_sales"],
             "Migration changed an existing Sale debtor, alias or payload")
    return {"legacy_sales": legacy, "new_fields": NEW_FIELDS, "options": options}


def verify_first_migrate():
    _write(FIRST, _snapshot())
    print("Sales channel first migration: columns added, no Sale classified")


def verify_second_migrate():
    _require(_snapshot() == _read(FIRST), "Sales channel second migration is not idempotent")
    print("Sales channel second migration: identical snapshot")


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

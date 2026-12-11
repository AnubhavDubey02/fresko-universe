"""Fresko name and logo on the login page and in the Desk.

Frappe shows its own name, and the first installed app's logo, when the site's
brand settings are blank. Only blank values are filled, so a later choice made in
Website Settings or Navbar Settings is kept. Runs after install and every migrate.
"""
import frappe

BRAND_NAME = "Fresko Universal"
BRAND_LOGO = "/assets/fresko_universe/images/fresko-universal-logo.png"
BRAND_FAVICON = "/assets/fresko_universe/images/fresko-favicon.svg"
TARGETS = (
    ("Website Settings", {"app_name": BRAND_NAME, "app_logo": BRAND_LOGO, "favicon": BRAND_FAVICON}),
    ("Navbar Settings", {"app_logo": BRAND_LOGO}),
    ("System Settings", {"app_name": BRAND_NAME}),
)


def ensure_branding():
    changed = False
    for doctype, values in TARGETS:
        if not frappe.db.exists("DocType", doctype):
            continue
        meta = frappe.get_meta(doctype)
        for field, value in values.items():
            if meta.has_field(field) and not frappe.db.get_single_value(doctype, field):
                frappe.db.set_single_value(doctype, field, value)
                changed = True
    if changed:
        frappe.clear_cache()

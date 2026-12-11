"""Login and Desk show the Fresko name and logo; owner choices are never overwritten."""
import frappe
from frappe.core.doctype.navbar_settings.navbar_settings import get_app_logo
from frappe.tests.utils import FrappeTestCase

from fresko_universe import branding


class TestBranding(FrappeTestCase):
    def test_blank_brand_settings_get_fresko_name_and_logo(self):
        frappe.db.set_single_value("Website Settings", "app_name", None)
        frappe.db.set_single_value("Website Settings", "app_logo", None)
        frappe.db.set_single_value("Navbar Settings", "app_logo", None)
        frappe.clear_cache()
        branding.ensure_branding()
        self.assertEqual(frappe.get_website_settings("app_name"), branding.BRAND_NAME)
        self.assertEqual(get_app_logo(), branding.BRAND_LOGO)

    def test_owner_choice_is_kept(self):
        frappe.db.set_single_value("Website Settings", "app_name", "Owner Chosen Name")
        frappe.clear_cache()
        branding.ensure_branding()
        self.assertEqual(frappe.get_website_settings("app_name"), "Owner Chosen Name")

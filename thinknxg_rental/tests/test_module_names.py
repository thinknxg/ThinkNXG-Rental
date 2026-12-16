"""The rental Subcontracting module must not share a name with ERPNext's "Subcontracting" module."""
import frappe
from frappe.tests import IntegrationTestCase

MODULE = "ThinkNXG Rental Subcontracting"


class TestModuleNames(IntegrationTestCase):
	def test_module_names_are_distinct_and_owned(self):
		frappe.local.module_app = {}
		frappe.setup_module_map()
		self.assertEqual(frappe.local.module_app[frappe.scrub(MODULE)], "thinknxg_rental")
		if "erpnext" in frappe.get_installed_apps():
			self.assertEqual(frappe.local.module_app["subcontracting"], "erpnext")

	def test_rental_doctypes_use_the_new_module(self):
		modules = set(frappe.get_all("DocType", filters={"name": ["like", "Subcontract%"], "custom": 0}, pluck="module"))
		self.assertNotIn("Subcontracting", modules - {m for m in modules if frappe.db.get_value("Module Def", m, "app_name") == "erpnext"})
		self.assertEqual(frappe.db.get_value("DocType", "Subcontract Work Order", "module"), MODULE)

	def test_erpnext_doctypes_still_load_from_erpnext(self):
		if not frappe.db.exists("DocType", "Subcontracting Receipt Supplied Item"):
			self.skipTest("ERPNext is not installed")
		module = frappe.get_meta("Subcontracting Receipt Supplied Item").module
		self.assertEqual(module, "Subcontracting")
		self.assertTrue(frappe.get_module_app(module) == "erpnext")

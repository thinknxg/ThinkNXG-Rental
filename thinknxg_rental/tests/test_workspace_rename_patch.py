"""patches/v2_12/rename_subcontracting_workspace.py against the real Workspace DocType (Frappe v16)."""
import json

import frappe
from frappe.tests import IntegrationTestCase

from thinknxg_rental.patches.v2_12 import rename_subcontracting_workspace as patch

OLD, NEW, MODULE = "Subcontracting", "Rental Subcontracting", "ThinkNXG Rental Subcontracting"


def heading(name):
	return next(b for b in json.loads(frappe.db.get_value("Workspace", name, "content")) if b["type"] == "header")["data"]["text"]


class TestWorkspaceRenamePatch(IntegrationTestCase):
	def setUp(self):
		# put the page back the way a site had it before the rename: old name, old module, old heading
		if frappe.db.exists("Workspace", NEW):
			if frappe.db.exists("Workspace", OLD):
				frappe.delete_doc("Workspace", OLD, force=True, ignore_permissions=True)
			frappe.rename_doc("Workspace", NEW, OLD, force=True)
		content = frappe.db.get_value("Workspace", OLD, "content").replace("Rental Subcontracting", "Subcontracting")
		frappe.db.set_value(
			"Workspace", OLD, {"label": OLD, "title": OLD, "module": "Subcontracting", "content": content, "for_user": ""}
		)

	def tearDown(self):
		# leave the shipped page behind, whatever the test did
		frappe.db.set_value("Workspace", OLD, "for_user", "") if frappe.db.exists("Workspace", OLD) else None
		patch.execute()

	def test_rename_keeps_one_page_with_module_and_heading(self):
		patch.execute()
		self.assertFalse(frappe.db.exists("Workspace", OLD))
		self.assertEqual(frappe.db.get_value("Workspace", NEW, ["label", "title", "module"]), (NEW, NEW, MODULE))
		self.assertIn("Rental Subcontracting", heading(NEW))
		self.assertTrue(frappe.get_all("Has Role", filters={"parenttype": "Workspace", "parent": NEW}))

	def test_rename_is_repeatable(self):
		patch.execute()
		patch.execute()
		self.assertEqual(frappe.db.get_value("Workspace", NEW, "module"), MODULE)

	def test_stale_old_page_is_removed_when_the_new_one_exists(self):
		new = frappe.copy_doc(frappe.get_doc("Workspace", OLD))
		new.name = new.label = new.title = NEW
		new.module = MODULE
		new.insert(ignore_permissions=True)
		patch.execute()
		self.assertFalse(frappe.db.exists("Workspace", OLD))
		self.assertTrue(frappe.db.exists("Workspace", NEW))

	def test_a_private_page_of_that_name_is_left_alone(self):
		frappe.db.set_value("Workspace", OLD, "for_user", "Administrator")
		patch.execute()
		self.assertTrue(frappe.db.exists("Workspace", OLD))

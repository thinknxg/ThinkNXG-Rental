import frappe
from frappe.tests import IntegrationTestCase

from thinknxg_rental.services import print_formats


class TestHireOrderPrints(IntegrationTestCase):
	"""The Hire Order and Hire Order Contract print formats ship with the app and render real documents."""

	def test_formats_are_synced_and_render(self):
		print_formats.sync()
		for name, doctype, title in (("Hire Order Prints", "Hire Order", "HIRE ORDER"),
				("Hire Order Contract Prints", "Hire Order Contract", "HIRE ORDER CONTRACT")):
			fmt = frappe.db.get_value("Print Format", name, ["doc_type", "disabled"], as_dict=True)
			self.assertTrue(fmt, name)
			self.assertEqual((fmt.doc_type, fmt.disabled), (doctype, 0))
			docs = frappe.get_all(doctype, pluck="name", limit=1, order_by="creation desc")
			if not docs:
				continue
			html = frappe.get_print(doctype, docs[0], print_format=name)
			self.assertIn(title, html)
			self.assertIn(docs[0], html)
			self.assertIn("Terms and Conditions", html)

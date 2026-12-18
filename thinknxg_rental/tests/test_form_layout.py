"""Form layout guards: a field must not end up inside a section that is hidden by a condition."""
import frappe
from frappe.tests import UnitTestCase

ALWAYS_VISIBLE = {
	"Rental Contract": ["contract_date", "status", "start_date", "end_date", "minimum_hire_days", "grace_days", "company", "customer", "rental_site"],
	"Hire Order Amendment": ["hire_order", "effective_date", "amendment_reason", "items"],
}


class TestFormLayout(UnitTestCase):
	def test_core_fields_are_not_inside_a_conditional_section(self):
		for doctype, names in ALWAYS_VISIBLE.items():
			meta = frappe.get_meta(doctype)
			section = None
			owner = {}
			for df in meta.fields:
				if df.fieldtype in ("Section Break", "Tab Break"):
					section = df
				owner[df.fieldname] = section
			for name in names:
				s = owner.get(name)
				self.assertFalse(s and (s.depends_on or s.hidden), f"{doctype}.{name} sits in the conditional section {s and s.fieldname}")

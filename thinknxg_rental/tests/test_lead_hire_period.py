"""Hire Period on the Lead: Required From, Expected Return Date, Default Rate Basis and Billing Cycle are entered on the
Lead (all optional) and go to the Quotation it is made into, under the same field names.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_lead_hire_period
"""
import frappe
from frappe.tests import UnitTestCase, IntegrationTestCase
from frappe.utils import add_days, nowdate

from thinknxg_rental.services.deal_flow import make_quotation_from_lead

FIELDS = ("nxg_required_from", "nxg_expected_return_date", "nxg_default_rate_basis", "nxg_billing_cycle")


class TestLeadHirePeriod(IntegrationTestCase):
	def lead(self, **values):
		doc = frappe.get_doc({"doctype": "Lead", "first_name": "HP " + frappe.generate_hash(length=6),
			"company_name": "HP Co " + frappe.generate_hash(length=6), "deal_type": "Material Hire", **values})
		return doc.insert()

	def quotation(self, lead):
		return make_quotation_from_lead(lead.name)

	def test_fields_are_on_the_lead_and_optional(self):
		meta = frappe.get_meta("Lead")
		for f in FIELDS + ("nxg_hire_period_days",):
			df = meta.get_field(f)
			self.assertIsNotNone(df, f)
			self.assertFalse(df.reqd or df.mandatory_depends_on, f)
			self.assertFalse(df.hidden, f)
		# same definitions as on the Quotation
		q = frappe.get_meta("Quotation")
		for f in FIELDS:
			lead_options = [o for o in (meta.get_field(f).options or "").split("\n") if o]  # the Lead's Selects also allow blank
			quotation_options = [o for o in (q.get_field(f).options or "").split("\n") if o]
			self.assertEqual((meta.get_field(f).fieldtype, lead_options), (q.get_field(f).fieldtype, quotation_options), f)

	def test_1_lead_without_rental_details(self):
		lead = self.lead()  # saves without any of the new fields
		for f in FIELDS:
			self.assertFalse(lead.get(f), f)
		q = self.quotation(lead)
		# Quotation keeps its own defaults
		self.assertEqual((q.nxg_default_rate_basis, q.nxg_billing_cycle), ("Monthly", "Monthly"))
		self.assertFalse(q.nxg_required_from or q.nxg_expected_return_date)

	def test_2_lead_with_all_rental_details(self):
		start, end = nowdate(), add_days(nowdate(), 45)
		lead = self.lead(nxg_required_from=start, nxg_expected_return_date=end, nxg_default_rate_basis="Weekly", nxg_billing_cycle="Daily")
		q = self.quotation(lead)
		self.assertEqual((str(q.nxg_required_from), str(q.nxg_expected_return_date), q.nxg_default_rate_basis, q.nxg_billing_cycle),
			(start, end, "Weekly", "Daily"))

	def test_3_partly_filled(self):
		lead = self.lead(nxg_default_rate_basis="Daily")
		self.assertEqual(self.quotation(lead).nxg_default_rate_basis, "Daily")
		q = self.quotation(lead)
		self.assertEqual(q.nxg_billing_cycle, "Monthly")  # not set on the Lead: the Quotation's default stays
		self.assertFalse(q.nxg_required_from)

	def test_4_quotation_without_a_lead(self):
		q = frappe.new_doc("Quotation")
		self.assertEqual((q.nxg_default_rate_basis, q.nxg_billing_cycle), ("Monthly", "Monthly"))

	def test_return_date_before_start_is_still_only_a_form_check(self):
		# no new server-side rule on the Lead: dates in any order save (the form's existing check is unchanged)
		self.lead(nxg_required_from=nowdate(), nxg_expected_return_date=add_days(nowdate(), -1))

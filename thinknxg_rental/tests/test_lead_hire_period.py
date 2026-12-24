"""Hire Period on the Lead: Required From, Expected Return Date, Default Rate Basis and Billing Cycle are entered on the
Lead (all optional) and go to the Quotation it is made into, under the same field names.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_lead_hire_period
"""
import frappe
from frappe.tests import UnitTestCase, IntegrationTestCase
from frappe.utils import add_days, nowdate

from thinknxg_rental.services.deal_flow import make_quotation_from_lead
from thinknxg_rental.tests.test_admin_portal import prepare

FIELDS = ("nxg_required_from", "nxg_expected_return_date", "nxg_default_rate_basis", "nxg_billing_cycle")


class TestLeadHirePeriod(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		prepare(cls)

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

	# ------------------------------------------------------------------ Items table
	def test_items_table_is_on_the_lead_and_optional(self):
		df = frappe.get_meta("Lead").get_field("items")
		self.assertEqual((df.fieldtype, df.options, df.reqd), ("Table", "Lead Item", 0))
		self.lead()  # a Lead without items saves

	def test_item_row_fields_match_the_quotation_item(self):
		lead_item, quotation_item = frappe.get_meta("Lead Item"), frappe.get_meta("Quotation Item")
		for df in lead_item.fields:
			if df.fieldtype in ("Section Break", "Column Break"):
				continue
			q = quotation_item.get_field(df.fieldname)
			self.assertIsNotNone(q, df.fieldname)
			self.assertEqual(q.fieldtype, df.fieldtype, df.fieldname)

	def test_items_go_to_the_quotation_rows(self):
		lead = self.lead(items=[
			{"item_code": self.tube, "qty": 12, "nxg_rate_basis": "Weekly", "nxg_hire_days": 30},
			{"item_code": self.tube, "qty": 3},
		])
		row = lead.items[0]
		self.assertTrue(row.item_name and row.uom)  # fetched from the Item as on a Quotation row
		q = self.quotation(lead)
		self.assertEqual([r.item_code for r in q.items], [self.tube, self.tube])
		self.assertEqual((q.items[0].qty, q.items[0].nxg_rate_basis, q.items[0].nxg_hire_days), (12, "Weekly", 30))
		self.assertEqual(q.items[1].qty, 3)
		self.assertEqual(q.items[1].nxg_rate_basis, "Monthly")  # blank on the Lead: the Quotation's own default
		# the mapped Quotation saves and prices the rows like any new one
		q.valid_till = add_days(nowdate(), 30)
		q.insert()
		self.assertEqual(len(q.items), 2)
		self.assertTrue(q.items[0].nxg_monthly_rate or q.items[0].nxg_weekly_rate or q.items[0].rate is not None)

	def test_lead_without_items_gives_a_quotation_without_rows(self):
		self.assertEqual(len(self.quotation(self.lead()).items), 0)

	# ------------------------------------------------------------------ Form layout
	def test_every_lead_section_is_on_the_details_tab_once(self):
		fields = frappe.get_meta("Lead").fields
		names = [f.fieldname for f in fields]
		self.assertEqual(len(names), len(set(names)))  # no field twice
		labels = [f.label for f in fields if f.fieldtype == "Section Break" and f.label and not f.hidden]
		self.assertEqual(len(labels), len(set(labels)), labels)  # no section twice
		first_tab = next(i for i, f in enumerate(fields) if f.fieldtype == "Tab Break")
		for name in ("nxg_project_sb", "nxg_lead_hire_sb", "nxg_lead_items_sb", "items", "nxg_tender_sb", "nxg_owner_sb"):
			self.assertLess(names.index(name), first_tab, name)  # before Activities / Notes / Connections

	def test_old_stored_order_is_healed(self):
		from thinknxg_rental.services.setup import lead_order
		stale = ["organization_section", "activities_tab", "nxg_tender_sb", "dashboard_tab", "nxg_tender_sb", "items", "nxg_project_sb"]
		order = lead_order(stale)
		self.assertEqual(order.count("nxg_tender_sb"), 1)
		self.assertLess(order.index("nxg_tender_sb"), order.index("activities_tab"))
		self.assertEqual(order[-2:], ["activities_tab", "dashboard_tab"])

	def test_blank_rows_follow_the_lead_defaults_in_the_quotation(self):
		lead = self.lead(nxg_default_rate_basis="Weekly", nxg_required_from=nowdate(), nxg_expected_return_date=add_days(nowdate(), 9),
			items=[{"item_code": self.tube, "qty": 2}, {"item_code": self.tube, "qty": 1, "nxg_rate_basis": "Daily", "nxg_hire_days": 3}])
		q = self.quotation(lead)
		self.assertEqual((q.items[0].nxg_rate_basis, q.items[0].nxg_hire_days), ("Weekly", 10))
		self.assertEqual((q.items[1].nxg_rate_basis, q.items[1].nxg_hire_days), ("Daily", 3))  # set by hand: kept

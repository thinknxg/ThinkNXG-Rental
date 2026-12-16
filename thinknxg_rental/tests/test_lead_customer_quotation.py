"""A Lead that already has a Customer is quoted to that Customer, never to a Prospect, so no second
Customer is made on the way to the Rental Site (services/deal_flow.py).

    bench --site <site> run-tests --module thinknxg_rental.tests.test_lead_customer_quotation
"""
import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from thinknxg_rental.portal import entry as portal
from thinknxg_rental.services import deal_flow
from thinknxg_rental.tests.test_admin_portal import STAFF, create, form, prepare, save


def unique(prefix):
	return f"{prefix} {frappe.generate_hash(length=6)}"


class TestLeadCustomerQuotation(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		prepare(cls)

	def setUp(self):
		frappe.set_user(STAFF)

	def tearDown(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------ helpers
	def customer(self):
		frappe.set_user("Administrator")
		doc = frappe.get_doc({"doctype": "Customer", "customer_name": unique("LC Customer"), "customer_type": "Company",
			"customer_group": self.customer_group, "territory": self.territory}).insert()
		frappe.set_user(STAFF)
		return doc.name

	def lead(self, customer=None, deal_type="Material Hire"):
		boot = form("lead")
		boot["doc"].update(first_name=unique("LC"), company_name=unique("LC Co"), deal_type=deal_type, company=self.company,
			customer=customer)
		return save("lead", boot["doc"])

	def quotation(self, lead, submit=True):
		key, q = create(form("lead", lead), "Create Quotation")
		q["doc"].update(items=[{"item_code": self.tube, "qty": 10, "rate": 4, "uom": "Nos", "nxg_rate_basis": "Daily"}],
			valid_till=add_days(nowdate(), 30), nxg_required_from=nowdate(), nxg_expected_return_date=add_days(nowdate(), 30))
		return save("quotation", q["doc"], submit=submit), q

	def party(self, quotation):
		return tuple(frappe.db.get_value("Quotation", quotation, ["quotation_to", "party_name"]))

	def site(self, quotation):
		key, site = create(form("quotation", quotation), "Create Rental Site")
		site["doc"]["site_name"] = unique("LC Site")
		return save("rental-site", site["doc"])

	# ------------------------------------------------------------------ Lead -> Quotation
	def test_lead_with_a_customer_is_quoted_to_the_customer(self):
		customer = self.customer()
		lead = self.lead(customer)
		_name, boot = self.quotation(lead, submit=False)
		self.assertEqual((boot["doc"]["quotation_to"], boot["doc"]["party_name"]), ("Customer", customer))
		self.assertFalse(frappe.db.exists("Prospect Lead", {"lead": lead, "parenttype": "Prospect"}))

	def test_lead_without_a_customer_is_still_quoted_to_a_prospect(self):
		lead = self.lead()
		_name, boot = self.quotation(lead, submit=False)
		self.assertEqual(boot["doc"]["quotation_to"], "Prospect")

	# ------------------------------------------------------------------ on to the Rental Site
	def test_no_second_customer_up_to_the_hire_order(self):
		customer = self.customer()
		before = frappe.db.count("Customer")
		lead = self.lead(customer)
		quotation, _boot = self.quotation(lead)
		self.assertEqual(self.party(quotation), ("Customer", customer))
		site = self.site(quotation)
		self.assertEqual(frappe.db.get_value("Rental Site", site, "customer"), customer)
		self.assertEqual(frappe.db.count("Customer"), before)
		key, ho = create(form("rental-site", site), "Create Hire Order")
		self.assertEqual(ho["doc"]["customer"], customer)
		ho["doc"]["order_date"] = nowdate()
		ho_name = save("hire-order", ho["doc"], submit=True)
		self.assertEqual(frappe.db.get_value("Hire Order", ho_name, "customer"), customer)
		self.assertEqual(frappe.db.count("Customer"), before)

	def test_no_second_customer_up_to_the_hire_order_contract(self):
		job = "PT-JOB-TOWER"
		if not frappe.db.exists("Job Type", job):
			self.skipTest("run test_admin_portal first: it makes the test Job Type")
		customer = self.customer()
		before = frappe.db.count("Customer")
		lead = self.lead(customer, deal_type="Hire Order Contract")
		key, q = create(form("lead", lead), "Create Quotation")
		q["doc"].update(items=[{"item_code": job, "qty": 1, "rate": 1000, "uom": "Nos", "nxg_included_days": 30}],
			valid_till=add_days(nowdate(), 30))
		quotation = save("quotation", q["doc"], submit=True)
		self.assertEqual(self.party(quotation), ("Customer", customer))
		site = self.site(quotation)
		key, hoc = create(form("rental-site", site), "Create Hire Order Contract")
		self.assertEqual(hoc["doc"]["customer"], customer)
		self.assertEqual(frappe.db.count("Customer"), before)

	# ------------------------------------------------------------------ a quotation already made to a Prospect
	def test_prospect_quotation_uses_the_customer_chosen_on_its_lead_later(self):
		lead = self.lead()
		quotation, _boot = self.quotation(lead)
		self.assertEqual(self.party(quotation)[0], "Prospect")
		self.assertEqual(frappe.db.get_value("Quotation", quotation, "nxg_lead"), lead)
		customer = self.customer()
		frappe.db.set_value("Lead", lead, "customer", customer)
		before = frappe.db.count("Customer")
		self.assertEqual(deal_flow.make_customer_from_quotation(quotation), customer)
		self.assertEqual(frappe.db.count("Customer"), before)

	# ------------------------------------------------------------------ the Lead's own list of quotations
	def test_lead_lists_its_quotations_to_the_customer_only(self):
		customer = self.customer()
		lead = self.lead(customer)
		quotation, _boot = self.quotation(lead)
		listed = [r.name for r in portal._lead_quotations(frappe.get_doc("Lead", lead))]
		self.assertIn(quotation, listed)
		# another Lead of the same Customer does not show this Lead's quotation
		other = frappe.get_doc("Lead", self.lead(customer))
		self.assertNotIn(quotation, [r.name for r in portal._lead_quotations(other)])

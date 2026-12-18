"""Discount and VAT on the Hire Order, and the three ways to start one:
Lead -> Quotation -> Hire Order, existing Customer -> Quotation -> Hire Order, existing Customer -> Hire Order.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_hire_order_vat

The figures are worked out here independently of the code under test.
"""
import frappe
from frappe.utils import add_days, flt, nowdate

from thinknxg_rental.tests import test_hoc_amendments as tha
from thinknxg_rental.tests import test_multi_warehouse as tmw
from thinknxg_rental.tests.test_admin_portal import STAFF, create, form, save
from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.doctype.hire_order.hire_order import make_contract

LPO, LPO_DATE = "LPO-OM-5120", add_days(nowdate(), -3)


def expected(rows, pct=0, amount=0):
	"""rows: (estimated amount, vat %). Discount on the net total, spread over the rows, VAT on what is left."""
	net = sum(a for a, _v in rows)
	disc = min(flt(net * pct / 100, 3) if pct else amount, net)
	ratio = (net - disc) / net if net else 1
	vat = sum(flt(a * ratio * v / 100, 3) for a, v in rows)
	return net, disc, net - disc, vat, net - disc + vat


class TestHireOrderVat(tmw.TestMultiWarehouse):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.template = tha.TestHOCAmendments.make_tax_template.__func__(cls)

	# ------------------------------------------------------------------ fixtures
	def customer_and_site(self):
		item = self.item({self.kochi: 5})
		rc, _site = self.contract([(item, 1)])
		return frappe.db.get_value("Rental Contract", rc, ["customer", "rental_site"], as_dict=True)

	def direct_order(self, who, rows, submit=True, **header):
		items = [dict({"qty": 1, "rate": 10, "rate_basis": "Daily", "expected_hire_days": 10}, **r) for r in rows]
		doc = frappe.get_doc(dict({"doctype": "Hire Order", "company": self.company, "customer": who.customer, "rental_site": who.rental_site,
			"order_date": nowdate(), "required_from": add_days(nowdate(), -10), "expected_return_date": add_days(nowdate(), 20),
			"rate_basis": "Daily", "items": items}, **header))
		doc.insert()
		if submit:
			doc.submit()
		return doc

	def figures(self, doc):
		return tuple(flt(doc.get(f), 3) for f in ("net_total_before_disc", "disc_amount", "net_after_disc", "total_vat", "grand_total_incl_vat"))

	def amounts(self, doc):
		return [(flt(d.estimated_amount), flt(d.vat_percent)) for d in doc.items]

	# ------------------------------------------------------------------ direct Hire Order (no Lead, no Quotation)
	def test_direct_order_with_discount_and_vat_flows_to_the_contract_and_delivery(self):
		who = self.customer_and_site()
		a, b = self.item({self.kochi: 20}), self.item({self.kochi: 20})
		ho = self.direct_order(who, [{"item_code": a, "qty": 4, "rate": 12}, {"item_code": b, "qty": 2, "rate": 9}],
			taxes_and_charges=self.template, disc_percentage=10, customer_reference=LPO, customer_reference_date=LPO_DATE)
		self.assertFalse(ho.quotation)
		self.assertEqual([d.vat_percent for d in ho.items], [5, 5])  # from the template
		self.assertGreater(ho.net_total_before_disc, 0)
		want = expected(self.amounts(ho), pct=10)
		for got, exp in zip(self.figures(ho), want):
			self.assertAlmostEqual(got, flt(exp, 3), places=3)
		self.assertAlmostEqual(sum(d.vat_amount for d in ho.items), ho.total_vat, places=3)
		# contract: template, LPO and amounts carried; then the existing delivery and return flow
		rc = make_contract(ho.name)
		rc.contract_date = nowdate()
		rc.insert()
		rc.submit()
		self.assertEqual((rc.taxes_and_charges, rc.customer_reference, str(rc.customer_reference_date)), (self.template, LPO, str(LPO_DATE)))
		res = self.reserve(rc.name, default=self.kochi)
		self.deliver(rc.name, get_dispatch_items(rc.name, res), res)
		oh = self.off_hire(rc.name, [{"item_code": a, "ownership": "Own", "returned_qty": 4}, {"item_code": b, "ownership": "Own", "returned_qty": 2}])
		self.assertEqual((oh.customer_reference, oh.hire_order, oh.off_hire_type), (LPO, ho.name, "Full"))

	def test_fixed_discount_amount_and_it_cannot_exceed_the_net_total(self):
		who = self.customer_and_site()
		a = self.item({self.kochi: 5})
		ho = self.direct_order(who, [{"item_code": a, "qty": 3, "rate": 10}], taxes_and_charges=self.template, disc_amount=25, submit=False)
		want = expected(self.amounts(ho), amount=25)
		for got, exp in zip(self.figures(ho), want):
			self.assertAlmostEqual(got, flt(exp, 3), places=3)
		ho.disc_amount = 10 ** 6
		ho.save()
		self.assertEqual((flt(ho.disc_amount, 3), flt(ho.grand_total_incl_vat, 3)), (flt(ho.net_total_before_disc, 3), 0))

	def test_an_exempt_row_stays_exempt_and_no_template_means_no_vat(self):
		who = self.customer_and_site()
		a, b = self.item({self.kochi: 5}), self.item({self.kochi: 5})
		ho = self.direct_order(who, [{"item_code": a, "vat_percent": 0}, {"item_code": b}], taxes_and_charges=self.template, submit=False)
		self.assertEqual([d.vat_percent for d in ho.items], [0, 5])
		plain = self.direct_order(who, [{"item_code": a}], submit=False)
		self.assertEqual((flt(plain.total_vat), flt(plain.grand_total_incl_vat, 3)), (0, flt(plain.net_total_before_disc, 3)))

	# ------------------------------------------------------------------ Lead -> Quotation -> Hire Order
	def test_quotation_discount_and_template_reach_the_hire_order(self):
		item = self.item({self.kochi: 10})
		frappe.set_user(STAFF)
		try:
			lead = form("lead")
			lead["doc"].update(first_name="Vat", company_name=f"Vat Co {tmw.hash5()}", deal_type="Material Hire", company=self.company)
			lead_name = save("lead", lead["doc"])
			_key, q = create(form("lead", lead_name), "Create Quotation")
			q["doc"].update(items=[{"item_code": item, "qty": 5, "rate": 8, "uom": "Nos", "nxg_rate_basis": "Daily", "nxg_hire_days": 10}],
				valid_till=add_days(nowdate(), 30), nxg_required_from=nowdate(), nxg_expected_return_date=add_days(nowdate(), 30),
				taxes_and_charges=self.template, additional_discount_percentage=10)
			quotation = save("quotation", q["doc"], submit=True)
			q_doc = frappe.get_doc("Quotation", quotation)
			self.assertEqual(sum(t.rate for t in q_doc.taxes if t.charge_type == "On Net Total"), 5)
			_key, site = create(form("quotation", quotation), "Create Rental Site")
			site["doc"]["site_name"] = f"Vat Site {frappe.generate_hash(length=8)}"
			site_name = save("rental-site", site["doc"])
			_key, ho = create(form("rental-site", site_name), "Create Hire Order")
			ho["doc"]["order_date"] = nowdate()
			ho_name = save("hire-order", ho["doc"], submit=True)
		finally:
			frappe.set_user("Administrator")
		ho = frappe.get_doc("Hire Order", ho_name)
		self.assertEqual((ho.quotation, ho.taxes_and_charges, flt(ho.disc_percentage)), (quotation, self.template, 10))
		self.assertEqual([d.vat_percent for d in ho.items], [5])
		want = expected(self.amounts(ho), pct=10)
		for got, exp in zip(self.figures(ho), want):
			self.assertAlmostEqual(got, flt(exp, 3), places=3)
		# the existing flow carries on: contract with the same template
		rc = make_contract(ho.name)
		self.assertEqual(rc.taxes_and_charges, self.template)

	# ------------------------------------------------------------------ existing customer -> quotation -> hire order
	def test_existing_customer_quotation_to_hire_order(self):
		who = self.customer_and_site()
		customer = frappe.get_doc("Customer", who.customer)
		item = self.item({self.kochi: 10})
		frappe.set_user(STAFF)
		try:
			q = form("quotation")
			q["doc"].update(party_name=customer.name, quotation_to="Customer", deal_type="Material Hire", company=self.company,
				items=[{"item_code": item, "qty": 2, "rate": 7, "uom": "Nos", "nxg_rate_basis": "Daily", "nxg_hire_days": 5}],
				valid_till=add_days(nowdate(), 30), nxg_required_from=nowdate(), nxg_expected_return_date=add_days(nowdate(), 30))
			quotation = save("quotation", q["doc"], submit=True)
			_key, ho = create(form("quotation", quotation), "Create Hire Order")
			ho["doc"].update(rental_site=who.rental_site, order_date=nowdate())
			ho_name = save("hire-order", ho["doc"], submit=True)
		finally:
			frappe.set_user("Administrator")
		ho = frappe.get_doc("Hire Order", ho_name)
		self.assertEqual((ho.customer, ho.quotation, ho.docstatus), (customer.name, quotation, 1))


for _name in [n for n in dir(tmw.TestMultiWarehouse) if n.startswith("test_")]:
	setattr(TestHireOrderVat, _name, None)

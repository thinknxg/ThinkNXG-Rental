"""The Hire Order discount in the Rental Invoices of its contract (services/contract_discount.py).

    bench --site <site> run-tests --module thinknxg_rental.tests.test_contract_discount

Regression cases: 1 direct Hire Order, 2 Quotation-based Hire Order, 3 several invoices, 4 VAT against a standard ERPNext
invoice. The expected figures are worked out here, independently of the code under test.
"""
import frappe
from frappe.utils import add_days, flt, nowdate

from thinknxg_rental.services import billing
from thinknxg_rental.services import contract_discount as cd
from thinknxg_rental.tests import test_hire_order_vat as tv
from thinknxg_rental.tests import test_multi_warehouse as tmw
from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.doctype.hire_order.hire_order import make_contract


class TestContractDiscount(tv.TestHireOrderVat):
	# ------------------------------------------------------------------ fixtures
	def hired(self, apply_on="Net Total", cycle="Weekly", days=10, hire_days=10, **header):
		"""A direct Hire Order (two items) -> contract -> delivered `days` ago. Returns (hire order, contract name, items)."""
		who = self.customer_and_site()
		a, b = self.item({self.kochi: 30}), self.item({self.kochi: 30})
		ho = self.direct_order(who, [{"item_code": a, "qty": 4, "rate": 12, "expected_hire_days": hire_days},
			{"item_code": b, "qty": 2, "rate": 9, "expected_hire_days": hire_days}],
			taxes_and_charges=self.template, apply_discount_on=apply_on, **header)
		rc = make_contract(ho.name)
		rc.contract_date = nowdate()
		rc.billing_cycle = cycle
		rc.insert()
		rc.submit()
		res = self.reserve(rc.name, default=self.kochi)
		self.deliver(rc.name, get_dispatch_items(rc.name, res), res, days_ago=days)
		return ho, rc.name, (a, b)

	def invoices(self, rc):
		billing.generate_billing(rc, upto_date=add_days(nowdate(), -1))
		return [frappe.get_doc("Sales Invoice", n) for n in frappe.get_all("Sales Invoice",
			filters={"nxg_rental_contract": rc, "docstatus": ["<", 2]}, pluck="name", order_by="creation")]

	def reference(self, si):
		"""The same invoice made as a standard ERPNext one: same items, discount and Sales Taxes Template."""
		from erpnext.controllers.accounts_controller import get_taxes_and_charges

		ref = frappe.new_doc("Sales Invoice")
		ref.update({"company": si.company, "customer": si.customer, "posting_date": si.posting_date, "apply_discount_on": si.apply_discount_on,
			"additional_discount_percentage": si.additional_discount_percentage, "discount_amount": si.discount_amount if not si.additional_discount_percentage else 0,
			"taxes_and_charges": si.taxes_and_charges})
		for d in si.items:
			ref.append("items", {"item_code": d.item_code, "qty": d.qty, "rate": d.rate, "uom": d.uom, "conversion_factor": d.conversion_factor})
		for t in get_taxes_and_charges("Sales Taxes and Charges Template", si.taxes_and_charges) or []:
			ref.append("taxes", t)
		ref.set_missing_values()
		ref.calculate_taxes_and_totals()
		return ref

	def assert_matches_erpnext(self, si):
		ref = self.reference(si)
		for f in ("total", "discount_amount", "net_total", "total_taxes_and_charges", "grand_total"):
			self.assertAlmostEqual(flt(si.get(f), 3), flt(ref.get(f), 3), places=2, msg=f)

	# ------------------------------------------------------------------ case 1: direct Hire Order, fixed amount, several invoices
	def test_case1_fixed_discount_is_shared_over_invoices_and_never_exceeds_the_order(self):
		ho, rc, _items = self.hired(disc_amount=66)
		contract = frappe.get_doc("Rental Contract", rc)
		self.assertEqual((flt(contract.contract_discount_amount), flt(contract.contract_estimated_net_total), contract.contract_discount_on),
			(66, flt(ho.net_total_before_disc), "Net Total"))
		sis = self.invoices(rc)
		self.assertGreaterEqual(len(sis), 2)
		given = 0
		for si in sis:
			gross = flt(si.total)
			share = min(66 * gross / flt(ho.net_total_before_disc), 66 - given)
			self.assertAlmostEqual(flt(si.discount_amount), share, places=2)
			self.assertAlmostEqual(flt(si.nxg_contract_discount), share, places=2)
			self.assertEqual(si.apply_discount_on, "Net Total")
			# gross - discount = net taxable; VAT on the net; grand total = net + VAT
			self.assertAlmostEqual(flt(si.net_total), gross - share, places=2)
			self.assertAlmostEqual(flt(si.total_taxes_and_charges), flt(si.net_total) * 5 / 100, places=2)
			self.assertAlmostEqual(flt(si.grand_total), flt(si.net_total) * 1.05, places=2)
			given += share
		self.assertLessEqual(given, 66 + 0.001)

	def test_case1_a_partial_last_period_takes_a_proportional_share(self):
		ho, rc, _i = self.hired(disc_amount=66)
		first, second = self.invoices(rc)[:2]
		# a week and then three days: the discount follows what is billed
		self.assertAlmostEqual(flt(first.nxg_contract_discount) / flt(second.nxg_contract_discount), flt(first.total) / flt(second.total), places=2)
		self.assertAlmostEqual(flt(first.nxg_contract_discount) + flt(second.nxg_contract_discount), 66, places=2)

	def test_case1_later_invoices_get_nothing_once_the_discount_is_used(self):
		# the order estimates 3 days of hire; it ran for 10, so the discount is used up by the first invoice
		ho, rc, _i = self.hired(disc_amount=30, hire_days=3)
		sis = self.invoices(rc)
		self.assertGreaterEqual(len(sis), 2)
		self.assertAlmostEqual(sum(flt(s.nxg_contract_discount) for s in sis), 30, places=2)
		self.assertEqual(flt(sis[-1].discount_amount), 0)
		self.assertLessEqual(sum(flt(s.discount_amount) for s in sis), 30 + 0.001)

	def test_case3_a_cancelled_invoice_gives_its_share_back(self):
		ho, rc, _i = self.hired(disc_amount=66)
		first, second = self.invoices(rc)[:2]
		self.assertAlmostEqual(cd.given(rc), 66, places=2)
		frappe.db.set_value("Sales Invoice", first.name, "docstatus", 2)  # cancelled
		self.assertAlmostEqual(cd.given(rc), flt(second.nxg_contract_discount), places=2)
		contract = frappe.get_doc("Rental Contract", rc)
		again = cd.share(contract, flt(first.total))
		self.assertAlmostEqual(again[2], flt(first.nxg_contract_discount), places=2)

	# ------------------------------------------------------------------ percentage
	def test_case3_a_percentage_applies_to_every_invoice(self):
		ho, rc, _i = self.hired(disc_percentage=10)
		sis = self.invoices(rc)
		self.assertGreaterEqual(len(sis), 2)
		for si in sis:
			self.assertEqual(flt(si.additional_discount_percentage), 10)
			self.assertAlmostEqual(flt(si.discount_amount), flt(si.total) * 0.10, places=2)
			self.assertAlmostEqual(flt(si.net_total), flt(si.total) * 0.90, places=2)
			self.assertAlmostEqual(flt(si.total_taxes_and_charges), flt(si.net_total) * 0.05, places=2)

	# ------------------------------------------------------------------ case 4: same VAT as a standard ERPNext invoice
	def test_case4_vat_and_totals_match_a_standard_erpnext_invoice(self):
		for kwargs in ({"disc_amount": 66}, {"disc_percentage": 10}, {"disc_amount": 40, "apply_on": "Grand Total"}):
			ho, rc, _i = self.hired(apply_on=kwargs.pop("apply_on", "Net Total"), **kwargs)
			for si in self.invoices(rc):
				self.assert_matches_erpnext(si)

	def test_case4_net_total_basis_takes_the_discount_before_vat_and_grand_total_after(self):
		_ho, rc_net, _i = self.hired(disc_amount=50)
		_ho, rc_grand, _i = self.hired(apply_on="Grand Total", disc_amount=50)
		net, grand = self.invoices(rc_net)[0], self.invoices(rc_grand)[0]
		self.assertEqual((net.apply_discount_on, grand.apply_discount_on), ("Net Total", "Grand Total"))
		self.assertAlmostEqual(flt(net.total_taxes_and_charges), (flt(net.total) - flt(net.discount_amount)) * 0.05, places=2)
		# ERPNext's Grand Total discount comes off the total including VAT and lowers the VAT in proportion
		self.assertAlmostEqual(flt(grand.grand_total), flt(grand.total) * 1.05 - flt(grand.discount_amount), places=2)
		self.assertAlmostEqual(flt(grand.net_total) + flt(grand.total_taxes_and_charges), flt(grand.grand_total), places=2)
		self.assertAlmostEqual(flt(grand.total_taxes_and_charges), flt(grand.net_total) * 0.05, places=2)

	# ------------------------------------------------------------------ case 2: Quotation-based
	def test_case2_the_quotation_discount_basis_reaches_the_hire_order_and_the_contract(self):
		from thinknxg_rental import hoc_vat

		q = frappe._dict(additional_discount_percentage=0, discount_amount=40, apply_discount_on="Grand Total", taxes=[])
		who = self.customer_and_site()
		a = self.item({self.kochi: 30})
		ho = self.direct_order(who, [{"item_code": a, "qty": 3, "rate": 10}], taxes_and_charges=self.template, submit=False)
		hoc_vat.set_from_quotation(ho, q)
		ho.save()
		ho.submit()
		self.assertEqual((ho.apply_discount_on, flt(ho.disc_amount)), ("Grand Total", 40))
		# the Hire Order's own figures follow the same rule: total incl. VAT less the discount, VAT lowered in proportion
		self.assertAlmostEqual(flt(ho.grand_total_incl_vat), flt(ho.net_total_before_disc) * 1.05 - 40, places=2)
		self.assertAlmostEqual(flt(ho.net_after_disc) + flt(ho.total_vat), flt(ho.grand_total_incl_vat), places=2)
		rc = make_contract(ho.name)
		rc.insert()
		self.assertEqual((rc.contract_discount_on, flt(rc.contract_discount_amount)), ("Grand Total", 40))
		# a Quotation that says nothing about the basis means Net Total
		ho2 = self.direct_order(who, [{"item_code": a}], submit=False)
		hoc_vat.set_from_quotation(ho2, frappe._dict(additional_discount_percentage=5, taxes=[]))
		self.assertEqual(ho2.apply_discount_on, "Net Total")

	# ------------------------------------------------------------------ no discount, other sources, prepaid credit
	def test_an_order_without_a_discount_bills_as_before(self):
		_ho, rc, _i = self.hired()
		for si in self.invoices(rc):
			self.assertEqual((flt(si.discount_amount), flt(si.nxg_contract_discount)), (0, 0))

	def test_the_discount_and_a_prepaid_credit_share_one_invoice_discount(self):
		contract = frappe._dict(name="X", source_type="Hire Order", contract_discount_on="Net Total", contract_discount_percentage=0,
			contract_discount_amount=60, contract_estimated_net_total=600)
		si = frappe.new_doc("Sales Invoice")
		original = cd.given
		cd.given = lambda _name: 0
		try:
			discount = cd.apply(si, contract, 300, credit=25)
		finally:
			cd.given = original
		self.assertEqual((discount, flt(si.discount_amount), flt(si.nxg_contract_discount)), (30, 55, 30))
		# never more than the invoice itself
		si2 = frappe.new_doc("Sales Invoice")
		cd.given = lambda _name: 0
		try:
			cd.apply(si2, contract, 40, credit=39)
		finally:
			cd.given = original
		self.assertLessEqual(flt(si2.discount_amount), 40)

	def test_a_contract_not_made_from_a_hire_order_carries_no_discount(self):
		contract = frappe._dict(name="Y", source_type="Hire Order Contract", contract_discount_percentage=10, contract_discount_amount=0)
		self.assertIsNone(cd.contract_terms(contract))


for _name in [n for n in dir(tv.TestHireOrderVat) if n.startswith("test_")]:
	setattr(TestContractDiscount, _name, None)
for _name in [n for n in dir(tmw.TestMultiWarehouse) if n.startswith("test_")]:
	setattr(TestContractDiscount, _name, None)

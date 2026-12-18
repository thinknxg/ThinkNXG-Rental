"""The Hire Order Contract's discount and VAT in its JCR (contract) invoices (services/contract_discount.apply_hoc).

    bench --site <site> run-tests --module thinknxg_rental.tests.test_hoc_discount

Percentage: the same % on every invoice. Fixed amount: shared by each invoice's gross against the contract's estimated net total,
capped at what is left. A cancelled invoice gives its share back. VAT and totals match a standard ERPNext invoice.
"""
import frappe
from frappe.utils import flt

from thinknxg_rental.services import contract_discount as cd
from thinknxg_rental.services import jcr_billing
from thinknxg_rental.tests import test_hoc_amendments as tha
from thinknxg_rental.tests.test_hoc_amendments import E0


class TestHOCDiscount(tha.TestHOCAmendments):
	def discounted(self, taxes=True, **header):
		name = f"HD Customer {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_group": self.customer_group, "territory": self.territory}).insert()
		site = frappe.get_doc({"doctype": "Rental Site", "site_name": f"HD Site {name[-6:]}", "customer": name, "company": self.company}).insert()
		doc = frappe.get_doc(dict({"doctype": "Hire Order Contract", "company": self.company, "customer": name, "rental_site": site.name, "order_date": E0,
			"required_from": E0, "contract_charge_billing": "On Erection", "taxes_and_charges": self.tax_template if taxes else None, "items": [
				{"job_type": self.job("HA-JOB-A"), "location": "Loc A", "qty": 100, "included_days": 15, "contract_rate": 10, "excess_rate_basis": "Daily", "excess_rate": 0.5, "nxg_duration": 1},
				{"job_type": self.job("HA-JOB-B"), "location": "Loc B", "qty": 40, "included_days": 21, "contract_rate": 25, "excess_rate_basis": "Daily", "excess_rate": 1, "nxg_duration": 1}]},
			**header))
		doc.insert()
		doc.submit()
		return doc

	def invoice(self, hoc, qty, upto):
		jcr = self.jcr(hoc, hoc.items[0].name, qty)
		name = jcr_billing.make_combined_invoice(frappe.as_json([jcr.name]), upto)
		return frappe.get_doc("Sales Invoice", name)

	def reference(self, si):
		from erpnext.controllers.accounts_controller import get_taxes_and_charges

		ref = frappe.new_doc("Sales Invoice")
		ref.update({"company": si.company, "customer": si.customer, "posting_date": si.posting_date, "apply_discount_on": si.apply_discount_on,
			"additional_discount_percentage": si.additional_discount_percentage,
			"discount_amount": 0 if si.additional_discount_percentage else si.discount_amount, "taxes_and_charges": si.taxes_and_charges})
		for d in si.items:
			if flt(d.rate):
				ref.append("items", {"item_code": d.item_code, "qty": d.qty, "rate": d.rate, "uom": d.uom, "conversion_factor": d.conversion_factor})
		for t in get_taxes_and_charges("Sales Taxes and Charges Template", si.taxes_and_charges) or []:
			ref.append("taxes", t)
		ref.set_missing_values()
		ref.calculate_taxes_and_totals()
		return ref

	def same_as_erpnext(self, si):
		ref = self.reference(si)
		for f in ("total", "discount_amount", "net_total", "total_taxes_and_charges", "grand_total"):
			self.assertAlmostEqual(flt(si.get(f), 3), flt(ref.get(f), 3), places=2, msg=f)

	def test_fixed_amount_is_shared_by_gross_against_the_estimated_net_total_and_capped(self):
		hoc = self.discounted(disc_amount=200)
		est = flt(hoc.net_total_before_disc)
		self.assertGreater(est, 0)
		first = self.invoice(hoc, 60, "2026-01-31")
		gross = flt(first.total)
		self.assertGreater(gross, 0)
		share = min(200 * gross / est, 200)
		self.assertAlmostEqual(flt(first.discount_amount), share, places=2)
		self.assertAlmostEqual(flt(first.nxg_contract_discount), share, places=2)
		self.assertAlmostEqual(flt(first.net_total), gross - share, places=2)
		self.assertAlmostEqual(flt(first.total_taxes_and_charges), flt(first.net_total) * 0.05, places=2)
		self.same_as_erpnext(first)
		self.assertAlmostEqual(cd.hoc_given(hoc.name), share, places=2)
		# a later invoice takes its share of what is left, and the total never passes the discount
		second = self.invoice(hoc, 100, "2026-03-31")
		left = 200 - share
		self.assertAlmostEqual(flt(second.discount_amount), min(200 * flt(second.total) / est, left), places=2)
		self.assertLessEqual(cd.hoc_given(hoc.name), 200 + 0.001)
		self.same_as_erpnext(second)

	def test_a_cancelled_invoice_gives_its_share_back(self):
		hoc = self.discounted(disc_amount=200)
		first = self.invoice(hoc, 60, "2026-01-31")
		given = cd.hoc_given(hoc.name)
		self.assertGreater(given, 0)
		frappe.db.set_value("Sales Invoice", first.name, "docstatus", 2)
		self.assertEqual(cd.hoc_given(hoc.name), 0)
		again = cd.share(None, flt(first.total), 3, terms=cd.hoc_terms(frappe.get_doc("Hire Order Contract", hoc.name)), already=cd.hoc_given(hoc.name))
		self.assertAlmostEqual(again[2], given, places=2)

	def test_a_percentage_applies_to_every_invoice(self):
		hoc = self.discounted(disc_percentage=10)
		for qty, upto in ((60, "2026-01-31"), (100, "2026-03-31")):
			si = self.invoice(hoc, qty, upto)
			self.assertEqual(flt(si.additional_discount_percentage), 10)
			self.assertAlmostEqual(flt(si.discount_amount), flt(si.total) * 0.10, places=2)
			self.assertAlmostEqual(flt(si.total_taxes_and_charges), flt(si.net_total) * 0.05, places=2)
			self.same_as_erpnext(si)

	def test_grand_total_basis_matches_erpnext(self):
		hoc = self.discounted(disc_amount=100, apply_discount_on="Grand Total")
		si = self.invoice(hoc, 60, "2026-01-31")
		self.assertEqual(si.apply_discount_on, "Grand Total")
		self.assertAlmostEqual(flt(si.grand_total), flt(si.total) * 1.05 - flt(si.discount_amount), places=2)
		self.same_as_erpnext(si)

	def test_the_period_vat_and_total_add_up_to_the_invoice(self):
		hoc = self.discounted(disc_percentage=10)
		si = self.invoice(hoc, 60, "2026-01-31")
		rows = frappe.get_all("JCR Billing Schedule", filters={"sales_invoice": si.name}, fields=["tax_amount", "total_amount"])
		self.assertAlmostEqual(sum(flt(r.tax_amount) for r in rows), flt(si.total_taxes_and_charges), places=1)
		self.assertAlmostEqual(sum(flt(r.total_amount) for r in rows), flt(si.grand_total), places=1)

	def test_no_discount_bills_as_before(self):
		hoc = self.discounted()
		si = self.invoice(hoc, 60, "2026-01-31")
		self.assertEqual((flt(si.discount_amount), flt(si.nxg_contract_discount)), (0, 0))
		self.assertAlmostEqual(flt(si.total_taxes_and_charges), flt(si.total) * 0.05, places=2)


for _name in [n for n in dir(tha.TestHOCAmendments) if n.startswith("test_") and n not in TestHOCDiscount.__dict__]:
	setattr(TestHOCDiscount, _name, None)

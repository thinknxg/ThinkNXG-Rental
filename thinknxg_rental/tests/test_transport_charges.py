"""Transport charges on the Hire Delivery Order: the Purchase Invoice it posts, duplicate prevention, cancel and amend,
permissions, and the Rental Transport Charges Summary report.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_transport_charges
"""
import frappe
from frappe.utils import add_days, flt, nowdate

from thinknxg_rental.services import transport
from thinknxg_rental.tests import test_multi_warehouse as tmw
from thinknxg_rental.tests.test_admin_portal import ensure_user
from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.report.rental_transport_charges_summary import rental_transport_charges_summary as report

RENTAL_ONLY = "transport.rental.only@example.com"


class TestTransportCharges(tmw.TestMultiWarehouse):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_user(RENTAL_ONLY, ["Rental User", "Stock User"])
		cls.expense = frappe.db.get_value("Account", {"company": cls.company, "root_type": "Expense", "is_group": 0, "disabled": 0}, "name")
		cls.asset = frappe.db.get_value("Account", {"company": cls.company, "root_type": "Asset", "is_group": 0, "disabled": 0}, "name")
		cls.cost_center = frappe.get_cached_value("Company", cls.company, "cost_center")
		frappe.db.commit()

	# ------------------------------------------------------------------ fixtures
	def ready(self, qty=6):
		item = self.item({self.kochi: qty})
		rc, _site = self.contract([(item, qty)])
		res = self.reserve(rc, default=self.kochi)
		return rc, get_dispatch_items(rc, res), res

	def delivery(self, ready, submit=True, **extra):
		rc, items, res = ready
		doc = frappe.get_doc(dict({"doctype": "Hire Delivery Order", "company": self.company, "rental_contract": rc,
			"rental_material_reservation": res, "posting_date": add_days(nowdate(), -10), "items": items}, **extra))
		doc.insert()
		if submit:
			doc.submit()
		return doc

	def charged(self, charges=250, **extra):
		return self.delivery(self.ready(), transporter=self.supplier, transport_charges=charges,
			transport_expense_account=self.expense, **extra)

	def invoices(self, name):
		return frappe.get_all("Purchase Invoice", filters={"nxg_hire_delivery_order": name}, fields=["name", "docstatus"])

	def gl(self, invoice):
		return frappe.get_all("GL Entry", filters={"voucher_type": "Purchase Invoice", "voucher_no": invoice, "is_cancelled": 0},
			fields=["account", "debit", "credit", "party", "project", "cost_center"])

	# ------------------------------------------------------------------ posting
	def test_charges_post_a_balanced_purchase_invoice(self):
		doc = self.charged(250)
		self.assertTrue(doc.transport_purchase_invoice)
		pi = frappe.get_doc("Purchase Invoice", doc.transport_purchase_invoice)
		contract = frappe.get_doc("Rental Contract", doc.rental_contract)
		self.assertEqual((pi.docstatus, pi.supplier, pi.company, flt(pi.grand_total), pi.nxg_hire_delivery_order, pi.nxg_rental_contract),
			(1, self.supplier, self.company, 250, doc.name, doc.rental_contract))
		self.assertEqual((pi.items[0].expense_account, pi.items[0].project, flt(pi.items[0].amount)), (self.expense, contract.project, 250))
		entries = self.gl(pi.name)
		self.assertAlmostEqual(sum(e.debit for e in entries), sum(e.credit for e in entries), places=2)
		debit = [e for e in entries if e.debit]
		credit = [e for e in entries if e.credit]
		self.assertEqual(([e.account for e in debit], [flt(e.debit) for e in debit]), ([self.expense], [250]))
		self.assertEqual(([e.account for e in credit], [flt(e.credit) for e in credit], [e.party for e in credit]), ([pi.credit_to], [250], [self.supplier]))
		self.assertEqual(debit[0].cost_center, doc.cost_center or self.cost_center)
		self.assertEqual(frappe.db.get_value("Hire Delivery Order", doc.name, "transport_purchase_invoice"), pi.name)

	def test_no_charge_posts_nothing(self):
		doc = self.delivery(self.ready())
		self.assertEqual((doc.transport_purchase_invoice, self.invoices(doc.name)), (None, []))

	# ------------------------------------------------------------------ duplicates
	def test_saving_and_reprocessing_never_makes_a_second_invoice(self):
		doc = self.charged(100)
		for i in range(3):
			doc.reload()
			doc.remarks = f"edited {i}"
			doc.dispatch_reference = f"LR-{i}"
			doc.save()
		transport.post(doc)
		transport.post(frappe.get_doc("Hire Delivery Order", doc.name))
		self.assertEqual(len(self.invoices(doc.name)), 1)
		# a lost link is found again through the invoice, not made twice
		frappe.db.set_value("Hire Delivery Order", doc.name, "transport_purchase_invoice", None)
		transport.post(frappe.get_doc("Hire Delivery Order", doc.name))
		self.assertEqual(len(self.invoices(doc.name)), 1)
		self.assertEqual(frappe.db.get_value("Hire Delivery Order", doc.name, "transport_purchase_invoice"), self.invoices(doc.name)[0].name)

	def test_posted_charges_cannot_be_edited_or_moved_to_another_transporter(self):
		doc = self.charged(100)
		doc.reload()
		doc.transport_charges = 999
		self.assertRaises(frappe.ValidationError, doc.save)
		doc.reload()
		doc.transporter = frappe.db.get_value("Supplier", {"name": ["!=", self.supplier]}, "name")
		self.assertRaises(frappe.ValidationError, doc.save)
		self.assertEqual(len(self.invoices(doc.name)), 1)

	# ------------------------------------------------------------------ validation
	def test_validation(self):
		ready = self.ready()
		with self.assertRaises(frappe.ValidationError):  # charges need a transporter
			self.delivery(ready, submit=False, transport_charges=50, transport_expense_account=self.expense)
		with self.assertRaises(frappe.ValidationError):  # negative
			self.delivery(ready, submit=False, transporter=self.supplier, transport_charges=-5, transport_expense_account=self.expense)
		with self.assertRaises(frappe.ValidationError):  # not an expense account
			self.delivery(ready, submit=False, transporter=self.supplier, transport_charges=50, transport_expense_account=self.asset)
		profile = frappe.db.get_value("Rental Company Profile", {"company": self.company, "disabled": 0}, "name")
		if profile:
			old = frappe.db.get_value("Rental Company Profile", profile, "default_transport_expense_account")
			frappe.db.set_value("Rental Company Profile", profile, "default_transport_expense_account", None)
			frappe.clear_document_cache("Rental Company Profile", profile)
			with self.assertRaises(frappe.ValidationError):  # no account anywhere
				self.delivery(ready, submit=False, transporter=self.supplier, transport_charges=50)
			# the company default is used when the delivery names none
			frappe.db.set_value("Rental Company Profile", profile, "default_transport_expense_account", self.expense)
			frappe.clear_document_cache("Rental Company Profile", profile)
			doc = self.delivery(ready, submit=False, transporter=self.supplier, transport_charges=50)
			self.assertEqual(doc.transport_expense_account, self.expense)
			frappe.db.set_value("Rental Company Profile", profile, "default_transport_expense_account", old)
			frappe.clear_document_cache("Rental Company Profile", profile)

	def test_a_user_without_purchase_invoice_rights_cannot_enter_charges(self):
		ready = self.ready()
		frappe.set_user(RENTAL_ONLY)
		try:
			with self.assertRaises(frappe.PermissionError):
				self.delivery(ready, submit=False, transporter=self.supplier, transport_charges=50, transport_expense_account=self.expense)
		finally:
			frappe.set_user("Administrator")

	# ------------------------------------------------------------------ cancel and amend
	def test_cancel_cancels_the_invoice_and_amend_posts_a_new_one(self):
		doc = self.charged(250)
		first = doc.transport_purchase_invoice
		# the invoice cannot be cancelled on its own
		pi = frappe.get_doc("Purchase Invoice", first)
		self.assertRaises(frappe.ValidationError, pi.cancel)
		doc.cancel()
		self.assertEqual(frappe.db.get_value("Purchase Invoice", first, "docstatus"), 2)
		self.assertEqual(self.gl(first), [])  # reversed, not left in the books
		# the amend button copies without the no-copy fields (the old invoice link, stock entry ...)
		amended = frappe.copy_doc(frappe.get_doc("Hire Delivery Order", doc.name), ignore_no_copy=False)
		amended.amended_from = doc.name
		amended.docstatus = 0
		amended.transport_charges = 300
		amended.insert()
		amended.submit()
		self.assertNotEqual(amended.transport_purchase_invoice, first)
		self.assertEqual(flt(frappe.db.get_value("Purchase Invoice", amended.transport_purchase_invoice, "grand_total")), 300)
		active = [i for i in frappe.get_all("Purchase Invoice", filters={"nxg_rental_contract": doc.rental_contract, "docstatus": 1}, pluck="name")]
		self.assertEqual(active, [amended.transport_purchase_invoice])

	def test_a_paid_invoice_blocks_the_cancel(self):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		doc = self.charged(80)
		pe = get_payment_entry("Purchase Invoice", doc.transport_purchase_invoice)
		pe.reference_no, pe.reference_date = "TRN-1", nowdate()
		pe.insert()
		pe.submit()
		frappe.db.savepoint("paid")
		try:
			with self.assertRaises(frappe.ValidationError):
				doc.cancel()
		finally:
			frappe.db.rollback(save_point="paid")
		self.assertEqual(frappe.db.get_value("Hire Delivery Order", doc.name, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Purchase Invoice", doc.transport_purchase_invoice, "docstatus"), 1)

	# ------------------------------------------------------------------ VAT, date, service item
	def vat_template(self):
		name = f"NXG Transport VAT 5 - {self.company}"[:140]
		if frappe.db.exists("Purchase Taxes and Charges Template", name):
			return name
		account = frappe.db.get_value("Account", {"company": self.company, "account_type": "Tax", "is_group": 0, "disabled": 0}, "name")
		if not account:
			self.skipTest("the test company has no tax account")
		frappe.get_doc({"doctype": "Purchase Taxes and Charges Template", "title": "NXG Transport VAT 5", "company": self.company,
			"taxes": [{"category": "Total", "add_deduct_tax": "Add", "charge_type": "On Net Total", "account_head": account,
				"description": "VAT 5%", "rate": 5}]}).insert()
		return name if frappe.db.exists("Purchase Taxes and Charges Template", name) else frappe.db.get_value(
			"Purchase Taxes and Charges Template", {"company": self.company, "title": "NXG Transport VAT 5"})

	def test_vat_template_gives_a_tax_breakdown_and_none_means_no_tax(self):
		template = self.vat_template()
		doc = self.charged(200, transport_vat_template=template)
		pi = frappe.get_doc("Purchase Invoice", doc.transport_purchase_invoice)
		self.assertEqual((flt(pi.net_total), flt(pi.total_taxes_and_charges), flt(pi.grand_total)), (200, 10, 210))
		self.assertEqual(pi.taxes_and_charges, template)
		entries = self.gl(pi.name)
		self.assertAlmostEqual(sum(e.debit for e in entries), sum(e.credit for e in entries), places=2)
		self.assertEqual(sum(flt(e.credit) for e in entries if e.party == self.supplier), 210)
		# no template: no tax rows, even when the company has a default purchase tax template
		plain = self.charged(200)
		pi = frappe.get_doc("Purchase Invoice", plain.transport_purchase_invoice)
		self.assertEqual((len(pi.taxes), flt(pi.grand_total), pi.taxes_and_charges), (0, 200, None))

	def test_a_template_of_another_company_is_refused(self):
		other = frappe.db.get_value("Purchase Taxes and Charges Template", {"company": ["!=", self.company]}, "name")
		if not other:
			self.skipTest("no template of another company")
		with self.assertRaises(frappe.ValidationError):
			self.charged(50, transport_vat_template=other)

	def test_posting_date_defaults_to_the_delivery_date_and_an_entered_date_is_kept(self):
		doc = self.charged(90)
		self.assertEqual(str(doc.transport_posting_date), str(doc.posting_date))
		self.assertEqual(str(frappe.db.get_value("Purchase Invoice", doc.transport_purchase_invoice, "posting_date")), str(doc.posting_date))
		later = add_days(nowdate(), -3)
		doc2 = self.charged(90, transport_posting_date=later)
		self.assertEqual(str(doc2.transport_posting_date), str(later))
		self.assertEqual(str(frappe.db.get_value("Purchase Invoice", doc2.transport_purchase_invoice, "posting_date")), str(later))
		self.assertNotEqual(str(doc2.transport_posting_date), str(doc2.posting_date))

	def test_a_frozen_posting_date_is_refused(self):
		frappe.db.set_value("Company", self.company, "accounts_frozen_till_date", add_days(nowdate(), -5))
		self.addCleanup(frappe.db.set_value, "Company", self.company, "accounts_frozen_till_date", None)
		with self.assertRaises(frappe.ValidationError):
			self.charged(70, transport_posting_date=add_days(nowdate(), -8))

	def test_service_item_is_used_when_set_and_must_be_non_stock(self):
		item = frappe.db.get_value("Item", {"is_stock_item": 0, "is_fixed_asset": 0, "disabled": 0}, "name")
		if not item:
			self.skipTest("no non-stock item")
		old = frappe.db.get_single_value("Rental Settings", "transport_service_item")
		self.addCleanup(frappe.db.set_single_value, "Rental Settings", "transport_service_item", old)
		frappe.db.set_single_value("Rental Settings", "transport_service_item", item)
		doc = self.charged(55)
		self.assertEqual(frappe.get_doc("Purchase Invoice", doc.transport_purchase_invoice).items[0].item_code, item)
		stock_item = self.item({self.kochi: 1})
		frappe.db.set_single_value("Rental Settings", "transport_service_item", stock_item)
		with self.assertRaises(frappe.ValidationError):
			self.charged(55)

	# ------------------------------------------------------------------ report
	def test_the_summary_is_read_from_purchase_invoices(self):
		template = self.vat_template()
		a = self.charged(100, transport_vat_template=template, customer_reference="LPO-T-1")
		b = self.charged(40)
		c = self.charged(60)
		self.delivery(self.ready())  # no charge: not in the report
		contracts = {a.rental_contract, b.rental_contract, c.rental_contract}
		cols, rows = report.execute({"company": self.company, "from_date": add_days(nowdate(), -30), "to_date": nowdate()})
		mine = [r for r in rows if r["rental_contract"] in contracts]
		self.assertEqual(sorted(r["hire_delivery_order"] for r in mine), sorted([a.name, b.name, c.name]))
		self.assertEqual(sum(r["transport_charges"] for r in mine), 200)
		self.assertEqual(sum(r["vat_amount"] for r in mine), 5)
		self.assertEqual(sum(r["grand_total"] for r in mine), 205)
		self.assertEqual(sum(r["outstanding_amount"] + r["paid_amount"] for r in mine), 205)
		self.assertTrue({r["invoice_status"] for r in mine} <= {"Unpaid", "Overdue"})
		self.assertEqual([r["fieldname"] for r in cols], ["hire_delivery_order", "customer", "customer_reference", "transporter", "rental_contract",
			"project", "posting_date", "purchase_invoice", "invoice_status", "transport_charges", "vat_amount", "grand_total",
			"outstanding_amount", "paid_amount"])
		# filters
		_c, only = report.execute({"rental_contract": a.rental_contract})
		self.assertEqual([(r["hire_delivery_order"], r["transport_charges"], r["customer_reference"]) for r in only], [(a.name, 100, "LPO-T-1")])
		_c, only = report.execute({"customer_reference": "LPO-T-1"})
		self.assertEqual([r["hire_delivery_order"] for r in only], [a.name])
		_c, only = report.execute({"hire_delivery_order": b.name})
		self.assertEqual([r["transport_charges"] for r in only], [40])
		_c, only = report.execute({"customer": a.customer, "invoice_status": only[0]["invoice_status"], "transporter": self.supplier})
		self.assertIn(a.name, [r["hire_delivery_order"] for r in only])
		_c, none = report.execute({"transporter": "No Such Supplier"})
		self.assertEqual(none, [])
		# cancelling the delivery cancels its invoice, which leaves the report: nothing is counted twice
		b.cancel()
		_c, rows = report.execute({"company": self.company})
		self.assertNotIn(b.name, [r["hire_delivery_order"] for r in rows])
		self.assertEqual(sum(r["transport_charges"] for r in rows if r["rental_contract"] in contracts), 160)
		# a draft or cancelled invoice never shows, whatever the delivery says
		frappe.db.set_value("Purchase Invoice", c.transport_purchase_invoice, "docstatus", 2)
		_c, rows = report.execute({"hire_delivery_order": c.name})
		self.assertEqual(rows, [])


for _name in [n for n in dir(tmw.TestMultiWarehouse) if n.startswith("test_")]:
	setattr(TestTransportCharges, _name, None)

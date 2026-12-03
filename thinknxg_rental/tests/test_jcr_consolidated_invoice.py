"""JCR-wise consolidated Sales Invoices: one invoice per JCR and billing period (all its job lines), the
customer-wise combination of several JCRs preserved, no duplicates, rollback and re-billing.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_jcr_consolidated_invoice

Contract used: three job lines of 15 included days, erected 2026-01-01 (so one billing period 01-15 Jan);
a fourth line erected 2026-01-10 has its own period.
"""
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, getdate

from thinknxg_rental.services import jcr_billing
from thinknxg_rental.tests.test_admin_portal import prepare

E0, CYCLE = "2026-01-01", "2026-01-15"


class TestJCRConsolidatedInvoice(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		prepare(cls)

	def setUp(self):
		frappe.set_user("Administrator")
		self.customer, self.site = self.new_customer()

	def new_customer(self):
		name = f"CI Customer {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_group": self.customer_group, "territory": self.territory}).insert()
		site = frappe.get_doc({"doctype": "Rental Site", "site_name": f"CI Site {name[-6:]}", "customer": name, "company": self.company}).insert()
		return name, site.name

	def job(self, code):
		if not frappe.db.exists("Item", code):
			frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code.replace("-", " "), "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos", "is_stock_item": 0}).insert()
		if not frappe.db.exists("Job Type", code):
			frappe.get_doc({"doctype": "Job Type", "item_code": code, "rental_items": []}).insert()
		return code

	def jcr(self, codes, customer=None, site=None, erection=E0, qty=10):
		"""A submitted JCR with one job line per job type code (15 included days, rate 10)."""
		customer, site = (customer, site) if customer else (self.customer, self.site)
		hoc = frappe.get_doc({"doctype": "Hire Order Contract", "company": self.company, "customer": customer, "rental_site": site, "order_date": E0, "required_from": E0,
			"contract_charge_billing": "On Erection", "items": [{"job_type": self.job(c), "location": "Loc", "qty": 100, "included_days": 15, "contract_rate": 10,
				"excess_rate_basis": "Daily", "excess_rate": 1, "nxg_duration": 1} for c in codes]})
		hoc.insert()
		hoc.submit()
		doc = frappe.get_doc({"doctype": "Job Completion Report", "company": self.company, "hire_order_contract": hoc.name, "customer": customer, "rental_site": site,
			"job_lines": [{"contract_item": it.name, "job_type": it.job_type, "job_qty": qty, "erection_date": erection} for it in hoc.items]})
		doc.insert()
		doc.submit()
		return frappe.get_doc("Job Completion Report", doc.name)

	def schedules(self, *jcrs, **filters):
		"""Contract periods by default (submitting a JCR also plans the excess months up to today; those stay Pending unless asked for)."""
		return frappe.get_all("JCR Billing Schedule", filters={"jcr": ["in", list(jcrs)], "period_to": ["<=", "2026-01-31"], "billing_type": "Contract", **filters}, fields=["*"], order_by="jcr, job_type")

	def invoices(self, *jcrs):
		return sorted({s.sales_invoice for s in self.schedules(*jcrs) if s.sales_invoice})

	def item_jcrs(self, invoice):
		return [(r.nxg_jcr, r.nxg_row_type) for r in frappe.get_doc("Sales Invoice", invoice).items]

	# ------------------------------------------------------------------ one JCR
	def test_one_jobline_one_invoice(self):
		j = self.jcr(["CI-A"])
		made = jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		self.assertEqual(len(made), 1)
		self.assertEqual(len(self.invoices(j.name)), 1)

	def test_multiple_joblines_one_invoice(self):
		j = self.jcr(["CI-A", "CI-B", "CI-C"])
		jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		(inv,) = self.invoices(j.name)
		rows = self.schedules(j.name)
		self.assertEqual((len(rows), {r.sales_invoice for r in rows}, {r.status for r in rows}), (3, {inv}, {"Invoiced"}))
		si = frappe.get_doc("Sales Invoice", inv)
		self.assertEqual([r.nxg_row_type for r in si.items], ["Title", "Contract"] * 3)  # a title and a period row per job line
		self.assertEqual({r.nxg_jcr_billing_schedule for r in si.items if r.nxg_row_type == "Contract"}, {r.name for r in rows})
		self.assertEqual((si.nxg_jcr, si.nxg_hoc, flt(si.net_total), getdate(si.posting_date)), (j.name, j.hire_order_contract, 300, getdate(CYCLE)))  # 3 x (10 x 10); billing-cycle date

	def test_billed_and_unbilled_joblines(self):
		j = self.jcr(["CI-A", "CI-B", "CI-C"])
		jcr_billing.generate_jcr_billing(j.name, invoice=0, as_on=CYCLE)
		first = self.schedules(j.name)[0]
		one = jcr_billing._create_invoice([first.name])  # one job line already invoiced on its own
		made = jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		self.assertEqual(sorted(made), sorted(r.name for r in self.schedules(j.name) if r.name != first.name))
		rest = {r.sales_invoice for r in self.schedules(j.name) if r.name != first.name}
		self.assertEqual((len(rest), one in rest), (1, False))  # the other two share one new invoice; the billed one is untouched
		self.assertEqual(frappe.db.get_value("JCR Billing Schedule", first.name, "sales_invoice"), one)

	def test_contract_and_excess_of_a_month_share_one_invoice(self):
		both = ["in", ["Contract", "Excess"]]
		j = self.jcr(["CI-A", "CI-B"])
		jcr_billing.generate_jcr_billing(j.name, as_on="2026-01-31")  # contract 1-15 Jan and excess 16-31 Jan, two job lines
		rows = self.schedules(j.name, billing_type=both)
		self.assertEqual((len(rows), len({r.sales_invoice for r in rows}), {r.billing_type for r in rows}), (4, 1, {"Contract", "Excess"}))
		(inv,) = {r.sales_invoice for r in rows}
		self.assertEqual([r.nxg_row_type for r in frappe.get_doc("Sales Invoice", inv).items], ["Title", "Contract", "Excess", "Title", "Contract", "Excess"])

	def test_job_lines_erected_on_different_dates_share_the_month(self):
		a = self.jcr(["CI-A", "CI-B"])
		frappe.db.set_value("Job Completion Report Line", {"parent": a.name, "idx": 2}, "erection_date", "2026-01-10")
		a.reload()
		jcr_billing.generate_jcr_billing(a.name, invoice=0, as_on="2026-01-31")
		jcr_billing.invoice_schedules([r.name for r in self.schedules(a.name)])
		self.assertEqual(len(self.invoices(a.name)), 1)

	def test_each_billing_month_is_its_own_invoice(self):
		both = ["in", ["Contract", "Excess"]]
		j = self.jcr(["CI-A", "CI-B"])
		jcr_billing.generate_jcr_billing(j.name, as_on="2026-02-28")  # January and February in one run
		rows = frappe.get_all("JCR Billing Schedule", filters={"jcr": j.name, "period_to": ["<=", "2026-02-28"], "billing_type": both}, fields=["sales_invoice", "period_from"])
		months = {}
		for r in rows:
			months.setdefault(str(r.period_from)[:7], set()).add(r.sales_invoice)
		self.assertEqual({m: len(v) for m, v in months.items()}, {"2026-01": 1, "2026-02": 1})
		self.assertEqual(len(set().union(*months.values())), 2)
		# another JCR in January: its own invoice
		other = self.jcr(["CI-C"])
		jcr_billing.generate_jcr_billing(other.name, as_on="2026-01-31")
		self.assertTrue(set(self.invoices(other.name)).isdisjoint(set().union(*months.values())))

	def test_repeated_run_makes_nothing_new(self):
		j = self.jcr(["CI-A", "CI-B"])
		jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		before = (self.invoices(j.name), frappe.db.count("Sales Invoice", {"nxg_jcr": j.name}))
		self.assertEqual(jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE), [])
		self.assertEqual((self.invoices(j.name), frappe.db.count("Sales Invoice", {"nxg_jcr": j.name})), before)

	# ------------------------------------------------------------------ several JCRs of a customer
	def test_different_jcrs_separate_by_default_and_combined_on_request(self):
		a, b = self.jcr(["CI-A", "CI-B", "CI-C"]), self.jcr(["CI-D", "CI-E"])
		jcr_billing.generate_jcr_billing(a.name, invoice=0, as_on=CYCLE)
		jcr_billing.generate_jcr_billing(b.name, invoice=0, as_on=CYCLE)
		names = [r.name for r in self.schedules(a.name, b.name)]
		self.assertEqual(len(jcr_billing.invoice_groups(names)), 2)  # one per JCR
		(combined,) = jcr_billing.invoice_schedules(names, by_customer=True)
		rows = self.schedules(a.name, b.name)
		self.assertEqual(({r.sales_invoice for r in rows}, len(rows)), ({combined}, 5))
		si = frappe.get_doc("Sales Invoice", combined)
		by_jcr = {}
		for r in si.items:
			if r.nxg_row_type == "Contract":
				by_jcr[r.nxg_jcr] = by_jcr.get(r.nxg_jcr, 0) + 1
		self.assertEqual(by_jcr, {a.name: 3, b.name: 2})  # every period row keeps its JCR and schedule
		self.assertEqual((si.nxg_jcr, flt(si.net_total)), (None, 500))

	def test_existing_combined_invoice_still_works(self):
		a, b = self.jcr(["CI-A", "CI-B"]), self.jcr(["CI-C"])
		inv = jcr_billing.make_combined_invoice(frappe.as_json([a.name, b.name]), CYCLE)
		self.assertEqual(self.invoices(a.name, b.name), [inv])
		self.assertEqual({j for j, t in self.item_jcrs(inv) if t == "Contract"}, {a.name, b.name})

	def test_customers_never_share(self):
		other, other_site = self.new_customer()
		a, b = self.jcr(["CI-A"]), self.jcr(["CI-A"], other, other_site)
		jcr_billing.generate_jcr_billing(a.name, invoice=0, as_on=CYCLE)
		jcr_billing.generate_jcr_billing(b.name, invoice=0, as_on=CYCLE)
		names = [r.name for r in self.schedules(a.name, b.name)]
		self.assertEqual(len(jcr_billing.invoice_groups(names, by_customer=True)), 2)

	def test_scheduler_per_jcr_and_per_customer(self):
		frappe.db.set_single_value("Rental Settings", {"auto_generate_jcr_billing": 1, "consolidate_auto_invoices_by_customer": 0})
		a, b = self.jcr(["CI-A", "CI-B"]), self.jcr(["CI-C"])
		with mock.patch.object(jcr_billing, "nowdate", return_value=CYCLE):
			jcr_billing.run_daily_jcr_billing(only=[a.name, b.name])
			per_jcr = (len(self.invoices(a.name)), len(self.invoices(b.name)), len(self.invoices(a.name, b.name)))
			jcr_billing.run_daily_jcr_billing(only=[a.name, b.name])  # a second run changes nothing
			self.assertEqual(len(self.invoices(a.name, b.name)), 2)
		self.assertEqual(per_jcr, (1, 1, 2))
		c, d = self.jcr(["CI-A"]), self.jcr(["CI-B", "CI-C"])
		frappe.db.set_single_value("Rental Settings", "consolidate_auto_invoices_by_customer", 1)
		try:
			with mock.patch.object(jcr_billing, "nowdate", return_value=CYCLE):
				jcr_billing.run_daily_jcr_billing(only=[c.name, d.name])
			(inv,) = self.invoices(c.name, d.name)
			self.assertEqual({j for j, t in self.item_jcrs(inv) if t == "Contract"}, {c.name, d.name})
		finally:
			frappe.db.set_single_value("Rental Settings", "consolidate_auto_invoices_by_customer", 0)

	# ------------------------------------------------------------------ manual entry
	def test_manual_schedule_invoice_takes_the_same_period_rows(self):
		j = self.jcr(["CI-A", "CI-B", "CI-C"])
		jcr_billing.generate_jcr_billing(j.name, invoice=0, as_on=CYCLE)
		first = self.schedules(j.name)[0].name
		inv = jcr_billing.make_sales_invoice(first, CYCLE)
		self.assertEqual({r.sales_invoice for r in self.schedules(j.name)}, {inv})
		self.assertEqual(getdate(frappe.db.get_value("Sales Invoice", inv, "posting_date")), getdate(CYCLE))
		with self.assertRaises(frappe.ValidationError):
			jcr_billing.make_sales_invoice(first)

	# ------------------------------------------------------------------ safety
	def test_duplicate_is_refused(self):
		j = self.jcr(["CI-A", "CI-B"])
		jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		names = [r.name for r in self.schedules(j.name)]
		with self.assertRaises(frappe.ValidationError):
			jcr_billing._create_invoice(names)
		with self.assertRaises(frappe.ValidationError):
			jcr_billing._create_invoice(names[:1])
		self.assertEqual(len(self.invoices(j.name)), 1)

	def test_failed_creation_rolls_back(self):
		j = self.jcr(["CI-A", "CI-B"])
		jcr_billing.generate_jcr_billing(j.name, invoice=0, as_on=CYCLE)
		invoices_before = frappe.db.count("Sales Invoice")
		with mock.patch.object(jcr_billing, "update_jcr_progress", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
			jcr_billing.invoice_schedules([r.name for r in self.schedules(j.name)])
		rows = self.schedules(j.name)
		self.assertEqual(({r.status for r in rows}, {r.sales_invoice for r in rows}, {r.billed for r in rows}), ({"Pending"}, {None}, {0}))
		self.assertEqual(frappe.db.count("Sales Invoice"), invoices_before)
		self.assertEqual(len(jcr_billing.invoice_schedules([r.name for r in rows])), 1)  # and it can be done afterwards

	def test_cancellation_releases_and_regenerates(self):
		j = self.jcr(["CI-A", "CI-B"])
		jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		(inv,) = self.invoices(j.name)
		frappe.delete_doc("Sales Invoice", inv, force=1)  # draft: deleted
		self.assertEqual({(r.status, r.sales_invoice, r.billed) for r in self.schedules(j.name)}, {("Pending", None, 0)})
		again = jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		self.assertEqual(len(again), 2)
		(new,) = self.invoices(j.name)
		self.assertEqual(len([r for r in frappe.get_doc("Sales Invoice", new).items if r.nxg_row_type == "Contract"]), 2)

	def test_amounts_match_the_per_line_calculation(self):
		j = self.jcr(["CI-A", "CI-B"], qty=7)
		jcr_billing.generate_jcr_billing(j.name, as_on=CYCLE)
		(inv,) = self.invoices(j.name)
		si = frappe.get_doc("Sales Invoice", inv)
		self.assertEqual([flt(r.amount) for r in si.items if r.nxg_row_type == "Contract"], [70, 70])
		self.assertEqual(flt(si.net_total), sum(flt(r.amount) for r in self.schedules(j.name)))

"""HOC amendments (revisions), Job Completion Reports and billing from approved revisions.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_hoc_amendments

Amounts are worked by hand from fixed dates. Contract used throughout (erection 2026-01-01):
    line A: 100 jobs, 15 contract days, rate 10, excess 0.5 per job-day      line B: 40 jobs, 21 days, rate 25, excess 1
    JCR 1: 60 jobs of A from 2026-01-01  -> contract 600 (1-15 Jan);  excess 16-31 Jan = 16 days x 60 x 0.5 = 480
    amendment 1 (effective 2026-02-01): A -> 150 jobs, 20 days, rate 12, excess 0.8;  adds line C: 30 jobs, 10 days, rate 50, one-time charge 100
"""
import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from thinknxg_rental.services import hoc_revisions as rev
from thinknxg_rental.services import jcr_billing
from thinknxg_rental.tests.test_admin_portal import prepare
from thinknxg_rental.thinknxg_rental.doctype.hire_order_contract.hire_order_contract import get_open_job_lines, make_jcr
from thinknxg_rental.thinknxg_rental.doctype.hire_order_contract_amendment import hire_order_contract_amendment as amd

E0 = "2026-01-01"
EFFECTIVE = "2026-02-01"


class TestHOCAmendments(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		prepare(cls)
		cls.tax_template = cls.make_tax_template()

	@classmethod
	def make_tax_template(cls):
		"""5% on net total, for the invoice tax checks."""
		name = f"HOC Test VAT 5% - {frappe.db.get_value('Company', cls.company, 'abbr')}"
		if frappe.db.exists("Sales Taxes and Charges Template", name):
			return name
		parent = frappe.db.get_value("Account", {"company": cls.company, "is_group": 1, "root_type": "Liability"}, "name")
		account = frappe.db.get_value("Account", {"company": cls.company, "account_type": "Tax", "is_group": 0}, "name")
		if not account and parent:
			account = frappe.get_doc({"doctype": "Account", "account_name": "HOC Test VAT", "parent_account": parent, "company": cls.company, "account_type": "Tax"}).insert().name
		if not account:
			return None
		frappe.get_doc({"doctype": "Sales Taxes and Charges Template", "title": "HOC Test VAT 5%", "company": cls.company, "taxes": [
			{"charge_type": "On Net Total", "account_head": account, "description": "VAT 5%", "rate": 5}]}).insert()
		return name

	def setUp(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------ helpers
	def job(self, code):
		if not frappe.db.exists("Item", code):
			frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code.replace("-", " "), "item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos", "is_stock_item": 0}).insert()
		if not frappe.db.exists("Job Type", code):
			frappe.get_doc({"doctype": "Job Type", "item_code": code, "rental_items": []}).insert()
		return code

	def hoc(self, taxes=False):
		name = f"HA Customer {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_group": self.customer_group, "territory": self.territory}).insert()
		site = frappe.get_doc({"doctype": "Rental Site", "site_name": f"HA Site {name[-6:]}", "customer": name, "company": self.company}).insert()
		doc = frappe.get_doc({"doctype": "Hire Order Contract", "company": self.company, "customer": name, "rental_site": site.name, "order_date": E0, "required_from": E0,
			"contract_charge_billing": "On Erection", "taxes_and_charges": self.tax_template if taxes else None, "items": [
				{"job_type": self.job("HA-JOB-A"), "location": "Loc A", "qty": 100, "included_days": 15, "contract_rate": 10, "excess_rate_basis": "Daily", "excess_rate": 0.5, "nxg_duration": 1},
				{"job_type": self.job("HA-JOB-B"), "location": "Loc B", "qty": 40, "included_days": 21, "contract_rate": 25, "excess_rate_basis": "Daily", "excess_rate": 1, "nxg_duration": 1}]})
		doc.insert()
		doc.submit()
		return doc

	def amendment(self, hoc, lines, effective=EFFECTIVE, approve=True, type_="Multiple Changes"):
		doc = frappe.get_doc({"doctype": "Hire Order Contract Amendment", "hire_order_contract": hoc.name, "amendment_date": frappe.utils.nowdate(), "effective_date": effective,
			"amendment_type": type_, "amendment_reason": "Customer request", "job_lines": lines})
		doc.insert()
		if approve:
			amd.submit_for_approval(doc.name)
			amd.approve(doc.name)
		return frappe.get_doc("Hire Order Contract Amendment", doc.name)

	def modify_a(self, hoc, **values):
		return {"action": "MODIFY", "contract_line": hoc.items[0].name, "qty": 150, "included_days": 20, "contract_rate": 12, "excess_rate_basis": "Daily", "excess_rate": 0.8, **values}

	def add_c(self, **values):
		return {"action": "ADD", "job_type": self.job("HA-JOB-C"), "location": "Loc C", "qty": 30, "included_days": 10, "contract_rate": 50, "excess_rate_basis": "Daily",
			"excess_rate": 2, "additional_charges": 100, "rotations": 1, **values}

	def jcr(self, hoc, key, qty, erection=E0, dismantle=None, submit=True):
		line = rev.resolve(hoc, "2099-01-01")[key]
		doc = frappe.get_doc({"doctype": "Job Completion Report", "company": hoc.company, "hire_order_contract": hoc.name, "customer": hoc.customer, "rental_site": hoc.rental_site,
			"job_lines": [{"contract_item": key, "job_type": line.job_type, "job_qty": qty, "erection_date": erection, "dismantle_date": dismantle}]})
		doc.insert()
		if submit:
			doc.submit()
		return frappe.get_doc("Job Completion Report", doc.name)

	def schedules(self, jcr, **filters):
		return frappe.get_all("JCR Billing Schedule", filters={"jcr": jcr, **filters}, fields=["*"], order_by="period_from asc, billing_type asc")

	# ------------------------------------------------------------------ amendments
	def test_amendment_keeps_the_original_lines_and_needs_approval(self):
		hoc = self.hoc()
		draft = self.amendment(hoc, [self.modify_a(hoc), self.add_c()], approve=False)
		self.assertEqual((draft.docstatus, draft.status), (0, "Draft"))
		# a draft changes nothing: the contract and the terms in force are the original ones
		self.assertEqual(rev.resolve(hoc, "2026-03-01")[hoc.items[0].name].qty, 100)
		self.assertEqual(len(rev.resolve(hoc, "2026-03-01")), 2)
		with self.assertRaises(frappe.ValidationError):
			amd.approve(draft.name)  # not sent for approval yet
		self.assertEqual(amd.submit_for_approval(draft.name), "Pending Approval")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Hire Order Contract Amendment", draft.name).save()  # frozen while waiting
		amd.approve(draft.name)
		done = frappe.get_doc("Hire Order Contract Amendment", draft.name)
		self.assertEqual((done.docstatus, done.status, done.revision_no, done.approved_by), (1, "Effective", 1, "Administrator"))
		# original lines untouched; the revision carries the traceability
		fresh = frappe.get_doc("Hire Order Contract", hoc.name)
		self.assertEqual([(d.qty, d.contract_rate, d.included_days, d.excess_rate) for d in fresh.items], [(100, 10, 15, 0.5), (40, 25, 21, 1)])
		self.assertEqual(fresh.total_contract_amount, hoc.total_contract_amount)
		m, a = done.job_lines
		self.assertEqual((m.hoc_item, m.contract_line, m.previous_line, m.revision_no, m.qty_before, m.qty, m.rate_before, m.contract_rate, m.included_days_before, m.included_days),
			(hoc.items[0].name, hoc.items[0].name, hoc.items[0].name, 1, 100, 150, 10, 12, 15, 20))
		self.assertEqual((a.contract_line, a.hoc_item, a.revision_no, a.line_status), (a.name, None, 1, "Effective"))
		# before / after contract value: A 1000 -> 150 x 12 = 1800; line C adds 30 x 50 = 1500
		self.assertEqual((done.original_amount, done.revised_amount, done.difference), (2000, 4300, 2300))
		now = rev.resolve(hoc, "2026-03-01")
		self.assertEqual((now[hoc.items[0].name].qty, now[hoc.items[0].name].contract_rate, now[hoc.items[0].name].revision_no, now[a.name].qty), (150, 12, 1, 30))
		self.assertEqual(rev.resolve(hoc, "2026-01-15")[hoc.items[0].name].qty, 100)  # before the effective date: original terms
		self.assertNotIn(a.name, rev.resolve(hoc, "2026-01-15"))

	def test_site_project_and_lpo_fields(self):
		hoc = self.hoc()
		doc = self.amendment(hoc, [self.modify_a(hoc)], approve=False)
		self.assertEqual((doc.rental_site, doc.customer_reference), (hoc.rental_site, hoc.customer_reference))
		doc.update({"customer_reference": "LPO-77", "amended_lpo_date": "2026-01-20"})
		doc.save()
		doc.reload()
		self.assertEqual((doc.customer_reference, str(doc.amended_lpo_date)), ("LPO-77", "2026-01-20"))

	def test_reject_and_cancel(self):
		hoc = self.hoc()
		doc = self.amendment(hoc, [self.modify_a(hoc)], approve=False)
		amd.submit_for_approval(doc.name)
		with self.assertRaises(frappe.ValidationError):
			amd.reject(doc.name, " ")
		self.assertEqual(amd.reject(doc.name, "Not agreed"), "Rejected")
		rejected = frappe.get_doc("Hire Order Contract Amendment", doc.name)
		self.assertEqual((rejected.docstatus, rejected.status, rejected.rejection_reason), (0, "Rejected", "Not agreed"))
		self.assertEqual(rev.resolve(hoc, "2026-03-01")[hoc.items[0].name].qty, 100)
		# an approved amendment is cancelled with a reason and then no longer applies
		ok = self.amendment(hoc, [self.modify_a(hoc)])
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc("Hire Order Contract Amendment", ok.name).cancel()  # reason through Cancel Amendment
		amd.cancel_amendment(ok.name, "Raised in error")
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", ok.name, ["docstatus", "status"]), (2, "Cancelled"))
		self.assertEqual(rev.resolve(hoc, "2026-03-01")[hoc.items[0].name].qty, 100)

	def test_validations(self):
		hoc = self.hoc()
		with self.assertRaises(frappe.ValidationError):  # cannot reduce below the work already reported
			self.jcr(hoc, hoc.items[0].name, 60)
			self.amendment(hoc, [self.modify_a(hoc, qty=50)], approve=False)
		with self.assertRaises(frappe.ValidationError):  # effective before the contract date
			self.amendment(hoc, [self.modify_a(hoc)], effective="2025-12-01", approve=False)
		with self.assertRaises(frappe.ValidationError):  # a line twice
			self.amendment(hoc, [self.modify_a(hoc), self.modify_a(hoc)], approve=False)
		with self.assertRaises(frappe.ValidationError):  # zero quantity: use Cancel
			self.amendment(hoc, [self.modify_a(hoc, qty=0)], approve=False)
		with self.assertRaises(frappe.ValidationError):  # draft contract
			frappe.get_doc({"doctype": "Hire Order Contract Amendment", "hire_order_contract": hoc.name, "amendment_date": frappe.utils.nowdate(), "effective_date": EFFECTIVE,
				"amendment_type": "Rate Revision", "amendment_reason": "x", "job_lines": []}).insert()

	def test_successive_revisions_and_conflicts(self):
		hoc = self.hoc()
		first = self.amendment(hoc, [self.modify_a(hoc), self.add_c()])
		with self.assertRaises(frappe.ValidationError):  # same line, same date as an approved revision
			self.amendment(hoc, [self.modify_a(hoc, qty=160)], effective=EFFECTIVE, approve=False)
		with self.assertRaises(frappe.ValidationError):  # and earlier
			self.amendment(hoc, [self.modify_a(hoc, qty=160)], effective="2026-01-15", approve=False)
		second = self.amendment(hoc, [self.modify_a(hoc, qty=200, contract_rate=13)], effective="2026-03-01")
		l2 = second.job_lines[0]
		self.assertEqual((second.revision_no, second.previous_revision, l2.revision_no, l2.previous_line, l2.qty_before, l2.rate_before),
			(2, first.name, 2, first.job_lines[0].name, 150, 12))
		a = hoc.items[0].name
		self.assertEqual([(r[0], r[1]) for r in rev.history_of(hoc.name, a)], [(1, first.name), (2, second.name)])
		self.assertEqual((rev.resolve(hoc, "2026-02-15")[a].qty, rev.resolve(hoc, "2026-03-15")[a].qty, rev.resolve(hoc, "2026-03-15")[a].revision_no), (150, 200, 2))
		# two amendments waiting for approval cannot revise the same line
		p1 = self.amendment(hoc, [self.modify_a(hoc, qty=210)], effective="2026-04-01", approve=False)
		p2 = self.amendment(hoc, [self.modify_a(hoc, qty=220)], effective="2026-05-01", approve=False)
		amd.submit_for_approval(p1.name)
		with self.assertRaises(frappe.ValidationError):
			amd.submit_for_approval(p2.name)
		# the first amendment's lines are not all replaced (line C stays): it is still Effective; replacing both makes it Superseded
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", first.name, "status"), "Effective")
		c_key = first.job_lines[1].name
		self.amendment(hoc, [{"action": "CANCEL", "contract_line": c_key}], effective="2026-06-01")
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", first.name, "status"), "Superseded")

	def test_future_dated_amendment_is_approved_then_effective(self):
		hoc = self.hoc()
		future = frappe.utils.add_days(frappe.utils.nowdate(), 40)
		doc = self.amendment(hoc, [self.modify_a(hoc)], effective=future)
		self.assertEqual(doc.status, "Approved")
		self.assertEqual(rev.resolve(hoc)[hoc.items[0].name].qty, 100)  # not yet in force today
		frappe.db.set_value("Hire Order Contract Amendment", doc.name, "effective_date", frappe.utils.add_days(frappe.utils.nowdate(), -1))
		rev.run_daily()
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", doc.name, "status"), "Effective")

	# ------------------------------------------------------------------ JCR
	def test_jcr_uses_the_revision_in_force_and_keeps_history(self):
		hoc = self.hoc()
		a = hoc.items[0].name
		old = self.jcr(hoc, a, 60)  # original terms
		l = old.job_lines[0]
		self.assertEqual((l.hoc_amendment, l.revision_no, l.contract_rate, l.included_days, l.nxg_contract_qty, l.original_qty, l.previously_completed_qty, l.total_completed_qty),
			(None, 0, 10, 15, 100, 100, 0, 60))
		amendment = self.amendment(hoc, [self.modify_a(hoc), self.add_c()])
		c_key = amendment.job_lines[1].name
		# the open lines now carry the revised quantity and the added line
		open_lines = {x.name: x for x in get_open_job_lines(frappe.get_doc("Hire Order Contract", hoc.name))}
		self.assertEqual((open_lines[a].qty, open_lines[a].remaining, open_lines[a].revision_no, open_lines[a].contract_rate), (150, 90, 1, 12))
		self.assertEqual((open_lines[c_key].qty, open_lines[c_key].revision_no, open_lines[c_key].hoc_amendment), (30, 1, amendment.name))
		# JCR on the amended revision: 90 jobs left, revised rate and days, references and balances
		new = self.jcr(hoc, a, 90, erection="2026-02-10")
		n = new.job_lines[0]
		self.assertEqual((n.hoc_amendment, n.amendment_line, n.revision_no, n.contract_rate, n.included_days, n.excess_rate, n.nxg_contract_qty, n.original_qty,
			n.previously_completed_qty, n.total_completed_qty, n.contract_end_date.isoformat()),
			(amendment.name, amendment.job_lines[0].name, 1, 12, 20, 0.8, 150, 100, 60, 150, "2026-03-01"))
		# nothing left: the revised quantity is used up. Work cannot stop while an amendment is pending, so the JCR is still
		# allowed, with a warning that it is above the contract quantity (changed deliberately in "JCR: allow quantity above contract")
		frappe.clear_messages()
		over = self.jcr(hoc, a, 1, erection="2026-02-12", submit=False)
		self.assertEqual(over.job_lines[0].total_completed_qty, 151)
		self.assertTrue(any("Above contract quantity" in str(m) for m in frappe.get_message_log()))
		frappe.delete_doc("Job Completion Report", over.name, force=1)
		# the earlier JCR is exactly as it was
		old.reload()
		o = old.job_lines[0]
		self.assertEqual((o.hoc_amendment, o.revision_no, o.contract_rate, o.included_days, o.nxg_contract_qty), (None, 0, 10, 15, 100))
		# the added line: not before its effective date, then JCR with its own references
		with self.assertRaises(frappe.ValidationError):
			self.jcr(hoc, c_key, 10, erection="2026-01-20", submit=False)
		added = self.jcr(hoc, c_key, 10, erection="2026-02-10")  # staged: 10 of 30
		again = self.jcr(hoc, c_key, 20, erection="2026-02-20")
		self.assertEqual([(x.job_lines[0].previously_completed_qty, x.job_lines[0].total_completed_qty, x.job_lines[0].revision_no) for x in (added, again)], [(0, 10, 1), (10, 30, 1)])
		frappe.clear_messages()
		over = self.jcr(hoc, c_key, 1, erection="2026-02-25", submit=False)  # above the contract: allowed with a warning
		self.assertTrue(any("Above contract quantity" in str(m) for m in frappe.get_message_log()))
		frappe.delete_doc("Job Completion Report", over.name, force=1)
		# the HOC counters follow the revised quantities
		fresh = frappe.get_doc("Hire Order Contract", hoc.name)
		self.assertEqual((fresh.items[0].jcr_qty, fresh.items[0].balance_qty), (150, 0))

	def test_cancelled_line_takes_no_new_jobs(self):
		hoc = self.hoc()
		b = hoc.items[1].name
		erected = self.jcr(hoc, b, 10)  # already on site
		self.amendment(hoc, [{"action": "CANCEL", "contract_line": b}], effective=EFFECTIVE, type_="Cancellation of Job Lines")
		with self.assertRaises(frappe.ValidationError):
			self.jcr(hoc, b, 5, erection="2026-02-10", submit=False)
		self.assertNotIn(b, [x.name for x in get_open_job_lines(frappe.get_doc("Hire Order Contract", hoc.name))])
		before = self.jcr(hoc, b, 5, erection="2026-01-10")  # an erection before the cancellation date is still on the original terms
		self.assertEqual(before.job_lines[0].revision_no, 0)
		self.assertEqual(self.schedules(erected.name, billing_type="Contract")[0].amount, 250)  # the erected jobs keep billing

	def test_amendment_with_a_jcr_cannot_be_cancelled(self):
		hoc = self.hoc()
		amendment = self.amendment(hoc, [self.modify_a(hoc)])
		self.jcr(hoc, hoc.items[0].name, 50, erection="2026-02-10")
		with self.assertRaises(frappe.ValidationError):
			amd.cancel_amendment(amendment.name, "Mistake")

	def test_make_jcr_for_an_added_line(self):
		hoc = self.hoc()
		amendment = self.amendment(hoc, [self.add_c()])
		c_key = amendment.job_lines[0].name
		doc = make_jcr(hoc.name, args={"contract_item": c_key})
		self.assertEqual([(r.contract_item, r.hoc_amendment, r.revision_no, r.nxg_contract_qty) for r in doc.job_lines], [(c_key, amendment.name, 1, 30)])
		with self.assertRaises(frappe.ValidationError):
			make_jcr(hoc.name, args={"contract_item": "no-such-line"})

	# ------------------------------------------------------------------ billing
	def test_billing_original_amended_and_preserved(self):
		hoc = self.hoc()
		a = hoc.items[0].name
		old = self.jcr(hoc, a, 60)
		inv = jcr_billing.make_combined_invoice(frappe.as_json([old.name]), "2026-01-31")
		rows = self.schedules(old.name)[:2]  # Jan periods; later months stay pending
		self.assertEqual([(r.billing_type, flt(r.amount), flt(r.billing_rate), r.revision_no, r.contract_item, r.sales_invoice) for r in rows],
			[("Contract", 600, 10, 0, a, inv), ("Excess", 480, 0.5, 0, a, inv)])  # 60 x 10; 16 days x 60 x 0.5
		before = [(r.name, flt(r.amount), r.sales_invoice, r.status) for r in rows]
		# amend: A is repriced for later erections; the invoiced periods and their amounts do not move
		amendment = self.amendment(hoc, [self.modify_a(hoc), self.add_c()])
		jcr_billing.generate_jcr_billing(old.name, invoice=0, as_on="2026-01-31")
		self.assertEqual([(r.name, flt(r.amount), r.sales_invoice, r.status) for r in self.schedules(old.name)[:2]], before)
		# amended billing: 90 jobs x 12 = 1080; excess 0.8 after 20 contract days (21 Feb - end of Feb... starts 2 Mar)
		new = self.jcr(hoc, a, 90, erection="2026-02-10")
		contract = self.schedules(new.name, billing_type="Contract")[0]
		self.assertEqual((flt(contract.amount), flt(contract.billing_rate), contract.revision_no, contract.hoc_amendment, str(contract.period_to)), (1080, 12, 1, amendment.name, "2026-03-01"))
		inv2 = jcr_billing.make_combined_invoice(frappe.as_json([new.name]), "2026-03-31")
		excess = self.schedules(new.name, billing_type="Excess")[:1]
		# 2 Mar - 31 Mar = 30 days x 90 jobs x 0.8 (the revised excess rate)
		self.assertEqual([(str(r.period_from), str(r.period_to), flt(r.amount), flt(r.billing_rate)) for r in excess], [("2026-03-02", "2026-03-31", 2160, 0.8)])
		self.assertNotEqual(inv, inv2)
		self.assertTrue(all(r.sales_invoice == inv2 for r in self.schedules(new.name)[:2]))

	def test_extension_of_contract_period_and_additional_charge(self):
		hoc = self.hoc()
		a = hoc.items[0].name
		self.amendment(hoc, [self.modify_a(hoc, qty=100, contract_rate=10, excess_rate=0.5, included_days=45)], effective=EFFECTIVE, type_="Extension of Contract Period")
		extended = self.jcr(hoc, a, 40, erection="2026-02-01")
		c = self.schedules(extended.name, billing_type="Contract")[0]
		self.assertEqual((str(c.period_to), c.days, flt(c.amount)), ("2026-03-17", 45, 400))  # 45 contract days instead of 15
		# one-time charge on the first JCR of an added line only
		amendment = self.amendment(hoc, [self.add_c()], effective="2026-03-01")
		key = amendment.job_lines[0].name
		first = self.jcr(hoc, key, 10, erection="2026-03-05")
		second = self.jcr(hoc, key, 10, erection="2026-03-06")
		s1, s2 = self.schedules(first.name, billing_type="Contract")[0], self.schedules(second.name, billing_type="Contract")[0]
		self.assertEqual((flt(s1.contract_charge), flt(s1.additional_charges), flt(s1.amount)), (500, 100, 600))
		self.assertEqual((flt(s2.contract_charge), flt(s2.additional_charges), flt(s2.amount)), (500, 0, 500))

	def test_final_billing_on_dismantle_uses_the_terms_of_the_jcr(self):
		hoc = self.hoc()
		a = hoc.items[0].name
		jcr = self.jcr(hoc, a, 60)
		jcr_billing.make_combined_invoice(frappe.as_json([jcr.name]), "2026-01-31")
		self.amendment(hoc, [self.modify_a(hoc)])  # a later rate revision must not reprice this JCR
		jcr.record_dismantle("2026-02-10")
		final = self.schedules(jcr.name, billing_type="Final Excess")
		self.assertEqual([(str(r.period_from), str(r.period_to), flt(r.amount), r.revision_no) for r in final], [("2026-02-01", "2026-02-10", 300, 0)])  # 10 x 60 x 0.5

	# ------------------------------------------------------------------ Sales Invoice
	def test_sales_invoice_traceability_duplicates_and_rebilling(self):
		hoc = self.hoc(taxes=True)
		amendment = self.amendment(hoc, [self.add_c()])
		key = amendment.job_lines[0].name
		jcr = self.jcr(hoc, key, 30, erection="2026-02-10")
		contract = self.schedules(jcr.name, billing_type="Contract")[0]
		self.assertEqual(flt(contract.amount), 1600)  # 30 x 50 + 100 one-time
		si_name = jcr_billing.make_sales_invoice(contract.name)
		si = frappe.get_doc("Sales Invoice", si_name)
		self.assertEqual((si.docstatus, si.customer, si.company, si.nxg_hoc, si.nxg_hoc_amendment, si.nxg_hoc_job_line, si.nxg_revision_no, si.nxg_jcr, si.nxg_jcr_billing_schedule),
			(0, hoc.customer, hoc.company, hoc.name, amendment.name, key, 1, jcr.name, contract.name))
		money = [r for r in si.items if r.nxg_row_type == "Contract"]
		self.assertEqual([(flt(r.qty), flt(r.rate), flt(r.amount), r.nxg_hoc_amendment, r.nxg_hoc_job_line, r.nxg_revision_no) for r in money],
			[(30, 50, 1500, amendment.name, key, 1), (1, 100, 100, amendment.name, key, 1)])
		self.assertEqual((si.cost_center or None, si.project), (hoc.cost_center or None, hoc.project))
		self.assertEqual(flt(si.net_total), 1600)
		if self.tax_template:
			self.assertEqual(flt(si.total_taxes_and_charges), 80)
			paid = frappe.db.get_value("JCR Billing Schedule", contract.name, ["tax_amount", "total_amount", "status", "sales_invoice"], as_dict=True)
			self.assertEqual((flt(paid.tax_amount), flt(paid.total_amount), paid.status, paid.sales_invoice), (80, 1680, "Invoiced", si_name))
		# the period cannot be invoiced twice, alone or with others
		with self.assertRaises(frappe.ValidationError):
			jcr_billing.make_sales_invoice(contract.name)
		with self.assertRaises(frappe.ValidationError):
			jcr_billing._create_invoice([contract.name])
		# deleting the draft releases the period for controlled re-billing
		frappe.delete_doc("Sales Invoice", si_name, force=1)
		released = frappe.db.get_value("JCR Billing Schedule", contract.name, ["status", "sales_invoice", "billed"], as_dict=True)
		self.assertEqual((released.status, released.sales_invoice, released.billed), ("Pending", None, 0))
		again = jcr_billing.make_sales_invoice(contract.name)
		self.assertEqual(frappe.db.get_value("JCR Billing Schedule", contract.name, "sales_invoice"), again)

	# ------------------------------------------------------------------ comparison and history
	def test_history_and_comparison(self):
		hoc = self.hoc()
		first = self.amendment(hoc, [self.modify_a(hoc), self.add_c()])
		second = self.amendment(hoc, [self.modify_a(hoc, qty=200)], effective="2026-03-01")
		history = rev.get_history(hoc.name)
		self.assertEqual([(h.name, h.revision_no, h.status) for h in history], [(first.name, 1, "Effective"), (second.name, 2, "Effective")])
		cmp = rev.compare_revisions(hoc.name, 0, 1)
		a = next(r for r in cmp["rows"] if r["key"] == hoc.items[0].name)
		self.assertEqual((sorted(a["changed"]), a["amount_a"], a["amount_b"]), (["contract_rate", "excess_rate", "included_days", "qty"], 1000, 1800))
		self.assertEqual([r["changed"] for r in cmp["rows"] if r["key"] == first.job_lines[1].name], [["added"]])
		self.assertEqual(next(r for r in rev.compare_revisions(hoc.name, 1, 2)["rows"] if r["key"] == hoc.items[0].name)["changed"], ["qty"])
		current = {r["key"]: r for r in rev.get_current_lines(hoc.name, "2026-03-15")}
		self.assertEqual((current[hoc.items[0].name]["qty"], current[hoc.items[0].name]["revision_no"]), (200, 2))

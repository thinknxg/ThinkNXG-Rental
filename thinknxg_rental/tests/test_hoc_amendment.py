"""Hire Order Contract Amendment: revision-based changes to a submitted contract.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_hoc_amendment

Original -> amendment -> approval -> revision in force -> Job Completion Report -> JCR Billing Schedule -> pro forma / Sales Invoice.
Dates are fixed so every amount is worked by hand.
"""
import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, getdate, nowdate

from thinknxg_rental.services import hoc_revisions as rev
from thinknxg_rental.services import jcr_billing
from thinknxg_rental.tests.test_admin_portal import ensure_user, prepare
from thinknxg_rental.thinknxg_rental.doctype.hire_order_contract.hire_order_contract import get_open_job_lines, make_jcr
from thinknxg_rental.thinknxg_rental.doctype.hire_order_contract_amendment import hire_order_contract_amendment as hoca
from thinknxg_rental.thinknxg_rental.doctype.rental_pro_forma_invoice import rental_pro_forma_invoice as pf

E0 = "2026-01-01"
PAST = "2026-02-01"  # effective dates in the past, so an approved amendment is Effective at once
FUTURE = add_days(nowdate(), 40)


class TestHOCAmendment(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		prepare(cls)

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

	def hoc(self, lines=(("AM-JOB-A", 10, 30, 100, "Daily", 5),)):
		name = f"AM Customer {frappe.generate_hash(length=5)}"
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_group": self.customer_group, "territory": self.territory}).insert()
		site = frappe.get_doc({"doctype": "Rental Site", "site_name": f"AM Site {name[-5:]}", "customer": name, "company": self.company}).insert()
		doc = frappe.get_doc({"doctype": "Hire Order Contract", "company": self.company, "customer": name, "rental_site": site.name, "order_date": E0, "required_from": E0,
			"contract_charge_billing": "On Erection", "items": [{"job_type": self.job(j), "location": f"Loc {j[-1]}", "qty": q, "included_days": d, "contract_rate": r,
				"excess_rate_basis": b, "excess_rate": e, "nxg_duration": 1} for j, q, d, r, b, e in lines]})
		doc.insert()
		doc.submit()
		return doc

	def jcr(self, hoc, item, qty, erection, amendment=None, revision=None, dismantle=None):
		row = {"contract_item": item.name, "job_type": item.job_type, "job_qty": qty, "erection_date": erection, "dismantle_date": dismantle}
		if revision:
			row["hoc_amendment_line"] = revision
		doc = frappe.get_doc({"doctype": "Job Completion Report", "company": hoc.company, "hire_order_contract": hoc.name, "customer": hoc.customer,
			"rental_site": hoc.rental_site, "amendment": amendment, "job_lines": [row]})
		doc.insert()
		doc.submit()
		return frappe.get_doc("Job Completion Report", doc.name)

	def amendment(self, hoc, rows, kind="Modification of Existing Job Lines", effective=PAST, reason="Client change"):
		doc = frappe.get_doc({"doctype": "Hire Order Contract Amendment", "hire_order_contract": hoc.name, "amendment_type": kind, "effective_date": effective,
			"amendment_reason": reason, "lines": rows})
		doc.insert()
		return doc

	def approved(self, *args, **kw):
		doc = self.amendment(*args, **kw)
		hoca.submit_for_approval(doc.name)
		hoca.approve(doc.name)
		return frappe.get_doc("Hire Order Contract Amendment", doc.name)

	def modify(self, item, **revised):
		return {"amendment_action": "MODIFY", "hoc_line": item.name, **revised}

	# ------------------------------------------------------------------ rules
	def test_only_a_submitted_contract_can_be_amended(self):
		draft = frappe.get_doc({"doctype": "Hire Order Contract", "company": self.company, "customer": "x", "items": []})
		with self.assertRaises(frappe.ValidationError):
			hoca.make_amendment(draft.name or "none")
		h = self.hoc()
		frappe.get_doc("Hire Order Contract", h.name).cancel()
		with self.assertRaises(frappe.ValidationError):
			self.amendment(frappe.get_doc("Hire Order Contract", h.name), [self.modify(h.items[0], revised_rate=120)])

	def test_draft_amendment_changes_nothing(self):
		h = self.hoc()
		self.amendment(h, [self.modify(h.items[0], revised_rate=120)])
		self.assertEqual(rev.terms(h.items[0]).contract_rate, 100)
		self.assertEqual(get_open_job_lines(h)[0].contract_rate, 100)

	def test_workflow_and_original_line_is_never_overwritten(self):
		h = self.hoc()
		doc = self.amendment(h, [self.modify(h.items[0], revised_rate=120)])
		self.assertEqual((doc.status, doc.docstatus, doc.lines[0].revision_no), ("Draft", 0, 1))
		self.assertEqual((doc.lines[0].original_rate, doc.lines[0].revised_rate, doc.original_value, doc.revised_value), (100, 120, 1000, 1200))
		hoca.submit_for_approval(doc.name)
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", doc.name, "status"), "Pending Approval")
		hoca.approve(doc.name)
		doc.reload()
		self.assertEqual((doc.status, doc.docstatus, doc.approved_by), ("Effective", 1, "Administrator"))  # effective date already passed
		self.assertEqual(doc.lines[0].new_revision, doc.lines[0].name)
		# the contract itself still shows the original terms
		self.assertEqual(frappe.db.get_value("Hire Order Contract Item", h.items[0].name, "contract_rate"), 100)
		self.assertEqual(rev.terms(h.items[0]).contract_rate, 120)
		self.assertEqual(rev.terms(h.items[0], "2026-01-15").contract_rate, 100)  # before the effective date

	def test_future_amendment_is_approved_then_becomes_effective(self):
		h = self.hoc()
		doc = self.approved(h, [self.modify(h.items[0], revised_rate=130)], effective=FUTURE)
		self.assertEqual(doc.status, "Approved")
		self.assertEqual(rev.terms(h.items[0]).contract_rate, 100)  # not in force yet
		frappe.db.set_value("Hire Order Contract Amendment", doc.name, "effective_date", nowdate())
		frappe.db.set_value("HOC Amendment Job Line", doc.lines[0].name, "effective_date", nowdate())
		hoca.promote_effective()
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", doc.name, "status"), "Effective")
		self.assertEqual(rev.terms(h.items[0]).contract_rate, 130)

	def test_only_a_rental_manager_approves(self):
		h = self.hoc()
		doc = self.amendment(h, [self.modify(h.items[0], revised_rate=120)])
		hoca.submit_for_approval(doc.name)
		ensure_user("am.user@example.com", ["Rental User"])
		frappe.set_user("am.user@example.com")
		with self.assertRaises(frappe.PermissionError):
			hoca.approve(doc.name)
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			hoca.reject(doc.name, "")
		hoca.reject(doc.name, "Not agreed")
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", doc.name, "status"), "Rejected")
		with self.assertRaises(frappe.ValidationError):
			hoca.approve(doc.name)

	def test_revision_chain_and_superseding(self):
		h = self.hoc()
		first = self.approved(h, [self.modify(h.items[0], revised_rate=120)], effective="2026-02-01")
		second = self.approved(h, [self.modify(h.items[0], revised_rate=150, revised_excess_rate=8)], effective="2026-03-01")
		l1, l2 = first.lines[0], second.lines[0]
		self.assertEqual((first.revision_no, second.revision_no), (1, 2))
		self.assertEqual((l2.revision_no, l2.previous_revision, l2.original_rate), (2, l1.name, 120))
		self.assertEqual(frappe.db.get_value("HOC Amendment Job Line", l1.name, "status"), "Superseded")
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", first.name, "status"), "Superseded")
		self.assertEqual((rev.terms(h.items[0], "2026-02-15").contract_rate, rev.terms(h.items[0], "2026-03-15").contract_rate), (120, 150))
		self.assertEqual(rev.terms(h.items[0], "2026-03-15").excess_rate, 8)

	def test_effective_date_must_follow_the_previous_revision(self):
		h = self.hoc()
		self.approved(h, [self.modify(h.items[0], revised_rate=120)], effective="2026-03-01")
		with self.assertRaises(frappe.ValidationError):
			self.amendment(h, [self.modify(h.items[0], revised_rate=150)], effective="2026-02-01")
		with self.assertRaises(frappe.ValidationError):
			self.amendment(h, [self.modify(h.items[0], revised_rate=150)], effective="2026-03-01")

	def test_conflicting_pending_amendment_blocked(self):
		h = self.hoc()
		a = self.amendment(h, [self.modify(h.items[0], revised_rate=120)], effective=FUTURE)
		b = self.amendment(h, [self.modify(h.items[0], revised_rate=140)], effective=add_days(FUTURE, 5))
		hoca.submit_for_approval(a.name)
		with self.assertRaises(frappe.ValidationError):
			hoca.submit_for_approval(b.name)

	def test_amendment_types_are_enforced(self):
		h = self.hoc()
		with self.assertRaises(frappe.ValidationError):  # a rate revision cannot change the quantity
			self.amendment(h, [self.modify(h.items[0], revised_rate=120, revised_qty=12)], kind="Rate Revision")
		with self.assertRaises(frappe.ValidationError):  # a reduction must reduce
			self.amendment(h, [self.modify(h.items[0], revised_qty=12)], kind="Reduction of Job Quantity")
		with self.assertRaises(frappe.ValidationError):  # nothing changed
			self.amendment(h, [self.modify(h.items[0])])
		with self.assertRaises(frappe.ValidationError):  # an addition has only ADD rows
			self.amendment(h, [self.modify(h.items[0], revised_rate=120)], kind="Addition of Job Lines")

	# ------------------------------------------------------------------ JCR and billing
	def test_jcr_uses_the_revision_in_force_and_keeps_it(self):
		h = self.hoc()
		old = self.jcr(h, h.items[0], 4, "2026-01-05")  # before the amendment
		am = self.approved(h, [self.modify(h.items[0], revised_rate=120, revised_duration=20, revised_excess_rate=8)], effective="2026-02-01")
		new = self.jcr(h, h.items[0], 3, "2026-02-10")
		ol, nl = old.job_lines[0], new.job_lines[0]
		self.assertEqual((ol.contract_rate, ol.included_days, ol.revision_no, ol.hoc_amendment_line), (100, 30, 0, None))
		self.assertEqual((nl.contract_rate, nl.included_days, nl.excess_rate, nl.revision_no, nl.hoc_amendment_line, nl.amendment),
			(120, 20, 8, 1, am.lines[0].name, am.name))
		# the earlier report still reads as made: its row is not re-priced when it is saved again
		old.reload()
		old.save()
		self.assertEqual(old.job_lines[0].contract_rate, 100)
		self.assertEqual(frappe.db.get_value("Job Completion Report Line", ol.name, "revision_no"), 0)
		# billing follows each report's own revision: 4 x 100 and 3 x 120
		amounts = {j.name: sum(flt(s.amount) for s in jcr_billing.get_schedules(j.name) if s.billing_type == "Contract") for j in (old, new)}
		self.assertEqual((amounts[old.name], amounts[new.name]), (400, 360))

	def test_excess_billing_uses_the_revised_excess_rate(self):
		h = self.hoc()
		self.approved(h, [self.modify(h.items[0], revised_duration=10, revised_excess_rate=8)], effective="2026-02-01")
		j = self.jcr(h, h.items[0], 2, "2026-02-10", dismantle="2026-02-24")  # 15 days: 10 contract + 5 excess
		sched = jcr_billing.get_schedules(j.name)
		excess = sum(flt(s.amount) for s in sched if s.billing_type != "Contract")
		self.assertEqual(excess, 2 * 5 * 8)

	def test_explicit_revision_must_be_the_one_in_force(self):
		h = self.hoc()
		first = self.approved(h, [self.modify(h.items[0], revised_rate=120)], effective="2026-02-01")
		self.approved(h, [self.modify(h.items[0], revised_rate=150)], effective="2026-03-01")
		with self.assertRaises(frappe.ValidationError):
			self.jcr(h, h.items[0], 1, "2026-03-10", revision=first.lines[0].name)  # superseded on that date
		ok = self.jcr(h, h.items[0], 1, "2026-02-10", revision=first.lines[0].name)
		self.assertEqual(ok.job_lines[0].contract_rate, 120)

	def test_jcr_header_amendment_filters_the_lines(self):
		h = self.hoc((("AM-JOB-A", 10, 30, 100, "Daily", 5), ("AM-JOB-B", 5, 30, 200, "Daily", 5)))
		am = self.approved(h, [self.modify(h.items[1], revised_rate=210)])
		self.assertEqual([l.name for l in get_open_job_lines(h, amendment=am.name)], [h.items[1].name])
		doc = make_jcr(h.name, args={"amendment": am.name})
		self.assertEqual([r.contract_item for r in doc.job_lines], [h.items[1].name])
		self.assertEqual((doc.job_lines[0].contract_rate, doc.job_lines[0].amendment), (210, am.name))

	def test_added_job_line_is_billable_only_once_effective(self):
		h = self.hoc()
		row = {"amendment_action": "ADD", "job_type": self.job("AM-JOB-N"), "location": "New", "revised_qty": 3, "revised_duration": 15, "revised_rate": 90, "revised_excess_rate": 4}
		future = self.approved(h, [row], kind="Addition of Job Lines", effective=FUTURE)
		self.assertEqual(len(frappe.get_doc("Hire Order Contract", h.name).items), 1)  # not part of the contract yet
		frappe.db.set_value("Hire Order Contract Amendment", future.name, "effective_date", nowdate())
		frappe.db.set_value("HOC Amendment Job Line", future.lines[0].name, "effective_date", nowdate())
		hoca.promote_effective()
		h = frappe.get_doc("Hire Order Contract", h.name)
		self.assertEqual(len(h.items), 2)
		added = h.items[1]
		self.assertEqual((added.job_type, added.qty, added.contract_rate, added.added_by_amendment, h.items[0].contract_rate), ("AM-JOB-N", 3, 90, future.name, 100))
		self.assertEqual(frappe.db.get_value("HOC Amendment Job Line", future.lines[0].name, "hoc_line"), added.name)
		self.assertIn(added.name, [l.name for l in get_open_job_lines(h)])
		j = self.jcr(h, added, 2, nowdate())
		self.assertEqual((j.job_lines[0].contract_rate, j.job_lines[0].revision_no), (90, 1))

	def test_added_line_cannot_be_reported_before_it_is_effective(self):
		h = self.hoc()
		row = {"amendment_action": "ADD", "job_type": self.job("AM-JOB-M"), "revised_qty": 2, "revised_duration": 10, "revised_rate": 50}
		self.approved(h, [row], kind="Addition of Job Lines", effective="2026-03-01")
		h = frappe.get_doc("Hire Order Contract", h.name)
		added = h.items[1]
		with self.assertRaises(frappe.ValidationError):
			self.jcr(h, added, 1, "2026-02-01")  # before the effective date

	def test_cancelled_line_takes_no_new_jobs_but_keeps_its_reports(self):
		h = self.hoc((("AM-JOB-A", 10, 30, 100, "Daily", 5), ("AM-JOB-B", 5, 30, 200, "Daily", 5)))
		kept = self.jcr(h, h.items[0], 4, "2026-01-05")
		self.approved(h, [{"amendment_action": "CANCEL", "hoc_line": h.items[0].name}], kind="Cancellation of Job Lines")
		self.assertEqual([l.name for l in get_open_job_lines(h)], [h.items[1].name])
		with self.assertRaises(frappe.ValidationError):
			self.jcr(h, h.items[0], 1, "2026-03-01")
		self.assertEqual(frappe.db.get_value("Job Completion Report", kept.name, "docstatus"), 1)

	def test_reduction_cannot_go_below_the_jobs_already_reported(self):
		h = self.hoc()
		self.jcr(h, h.items[0], 6, "2026-01-05")
		with self.assertRaises(frappe.ValidationError):
			self.amendment(h, [self.modify(h.items[0], revised_qty=5)], kind="Reduction of Job Quantity")
		self.amendment(h, [self.modify(h.items[0], revised_qty=8)], kind="Reduction of Job Quantity")

	def test_quantity_increase_opens_more_jobs(self):
		h = self.hoc()
		self.jcr(h, h.items[0], 10, "2026-01-05")
		self.assertEqual(get_open_job_lines(h), [])
		self.approved(h, [self.modify(h.items[0], revised_qty=15)], kind="Modification of Existing Job Lines")
		self.assertEqual(get_open_job_lines(h)[0].remaining, 5)

	# ------------------------------------------------------------------ cancel and pro forma
	def test_cancel_rules(self):
		h = self.hoc()
		unused = self.approved(h, [self.modify(h.items[0], revised_rate=120)])
		hoca.cancel_amendment(unused.name, "Mistake")
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", unused.name, "status"), "Cancelled")
		self.assertEqual(rev.terms(h.items[0]).contract_rate, 100)
		used = self.approved(h, [self.modify(h.items[0], revised_rate=130)])
		self.jcr(h, h.items[0], 2, "2026-02-10")
		with self.assertRaises(frappe.ValidationError):
			hoca.cancel_amendment(used.name, "Too late")
		with self.assertRaises(frappe.ValidationError):
			hoca.cancel_amendment(self.approved(h, [self.modify(h.items[0], revised_rate=140)], effective="2026-04-01").name, "")

	def test_cancelling_a_later_revision_restores_the_earlier_one(self):
		h = self.hoc()
		first = self.approved(h, [self.modify(h.items[0], revised_rate=120)], effective="2026-02-01")
		second = self.approved(h, [self.modify(h.items[0], revised_rate=150)], effective="2026-03-01")
		with self.assertRaises(frappe.ValidationError):
			hoca.cancel_amendment(first.name, "Out of order")
		hoca.cancel_amendment(second.name, "Withdrawn")
		self.assertEqual(frappe.db.get_value("Hire Order Contract Amendment", first.name, "status"), "Effective")
		self.assertEqual(rev.terms(h.items[0], "2026-03-15").contract_rate, 120)

	def test_unreported_jobs_on_the_pro_forma_carry_the_revised_charge(self):
		h = self.hoc()
		self.approved(h, [self.modify(h.items[0], revised_rate=120, revised_duration=20)])
		rows, _notes = pf.contract_lines(h, getdate("2026-01-10"))
		contract = [r for r in rows if r.get("charge_type") == "Contract Charge"]
		self.assertEqual((flt(contract[0]["rate"]), flt(contract[0]["qty"])), (120, 10))

	def test_contract_value_follows_the_revisions(self):
		h = self.hoc()
		self.assertEqual(rev.contract_value(h), 1000)
		self.approved(h, [self.modify(h.items[0], revised_qty=12, revised_rate=110)])
		self.assertEqual(rev.contract_value(h), 1320)
		self.assertEqual(frappe.db.get_value("Hire Order Contract", h.name, "total_contract_amount"), 1000)

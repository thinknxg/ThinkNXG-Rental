"""Revision-based Hire Order amendments (services/ho_revisions.py, doctype Hire Order Amendment).

    bench --site <site> run-tests --module thinknxg_rental.tests.test_ho_amendment

Tests 1-10 follow the requirement: basic, quantity up, quantity down, add item, remove item, several revisions, billed-invoice protection,
discount and VAT, reject/cancel safeguards, and the ordinary Rental Contract edit still working. Figures are computed here independently.
"""
from unittest.mock import patch

import frappe
from frappe.utils import add_days, flt, nowdate

from thinknxg_rental.services import billing
from thinknxg_rental.services import ho_revisions as rev
from thinknxg_rental.tests import test_contract_discount as tcd
from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.doctype.hire_order_amendment import hire_order_amendment as workflow
from thinknxg_rental.thinknxg_rental.doctype.rental_material_reservation.rental_material_reservation import get_source_items


class TestHireOrderAmendment(tcd.TestContractDiscount):
	def day(self, n):
		return add_days(nowdate(), n)

	def draft(self, ho, effective=None, changes=None, adds=None, header=None, reason="Customer request"):
		doc = rev.make_amendment(ho.name)
		doc.effective_date = effective or doc.effective_date
		doc.amendment_reason = reason
		for code, values in (changes or {}).items():
			next(d for d in doc.items if d.item_code == code).update(values)
		for row in adds or []:
			doc.append("items", row)
		for key, value in (header or {}).items():
			doc.set(key, value)
		doc.insert()
		return doc

	def amend(self, ho, approve=True, **kw):
		doc = self.draft(ho, **kw)
		if approve:
			workflow.submit_for_approval(doc.name)
			workflow.approve(doc.name)
		return frappe.get_doc("Hire Order Amendment", doc.name)

	def row(self, rc, item):
		return next(d for d in frappe.get_doc("Rental Contract", rc).items if d.item_code == item)

	def schedules(self, rc):
		return frappe.get_all("Rental Billing Schedule", filters={"rental_contract": rc, "docstatus": 1}, fields=["name", "from_date", "to_date", "revision_no", "hire_order_amendment", "sales_invoice"],
			order_by="from_date asc")

	def schedule_rate(self, schedule, item):
		return flt(frappe.db.get_value("Rental Billing Schedule Item", {"parent": schedule, "item_code": item}, "rate"))

	# ------------------------------------------------------------------ 1 basic: the original is kept, the revision is numbered
	def test_1_basic_revision_keeps_the_original_and_numbers_the_revision(self):
		ho, rc, (a, b) = self.hired()
		original = [(d.item_code, flt(d.qty), flt(d.rate)) for d in frappe.get_doc("Hire Order", ho.name).items]
		am = self.amend(ho, effective=self.day(-3), changes={a: {"rate": 15}})
		self.assertEqual((am.revision_no, am.previous_revision, am.base_revision, am.docstatus, am.affects_billing), (1, None, 0, 1, 1))
		self.assertEqual(am.status, "Approved")  # its rate takes effect when billing reaches the period start
		# the submitted Hire Order is untouched: revision 0 stays as it was
		self.assertEqual([(d.item_code, flt(d.qty), flt(d.rate)) for d in frappe.get_doc("Hire Order", ho.name).items], original)
		line = next(d for d in am.items if d.item_code == a)
		self.assertEqual((line.action, line.previous_rate, line.rate), ("MODIFY", 12, 15))
		self.assertEqual(next(d for d in am.items if d.item_code == b).action, "UNCHANGED")
		history = rev.get_history(ho.name)
		self.assertEqual([r["revision_no"] for r in history["revisions"]], [1])
		self.assertEqual(history["revisions"][0]["changes"][0]["item_code"], a)

	def test_1_a_rate_change_bills_from_its_period_start_and_never_before(self):
		ho, rc, (a, _b) = self.hired()
		self.amend(ho, effective=self.day(-3), changes={a: {"rate": 15}})
		billing.generate_billing(rc, upto_date=self.day(-1))
		first, second = self.schedules(rc)[:2]
		self.assertEqual((self.schedule_rate(first.name, a), self.schedule_rate(second.name, a)), (12, 15))
		self.assertEqual((first.revision_no, second.revision_no), (0, 1))
		self.assertTrue(second.hire_order_amendment)
		self.assertEqual(frappe.db.get_value("Hire Order", ho.name, "current_revision_no"), 1)

	def test_1_a_rate_change_must_start_with_a_billing_period(self):
		ho, rc, (a, _b) = self.hired()
		with self.assertRaises(frappe.ValidationError):
			self.draft(ho, effective=self.day(-5), changes={a: {"rate": 15}})  # mid-period

	# ------------------------------------------------------------------ 2 quantity increase
	def test_2_quantity_increase_is_reserved_delivered_and_billed_from_delivery(self):
		ho, rc, (a, _b) = self.hired()
		self.amend(ho, effective=nowdate(), changes={a: {"qty": 6}})
		self.assertEqual((self.row(rc, a).qty, self.row(rc, a).pending_qty), (6, 2))
		self.assertEqual({d["item_code"]: d["required_qty"] for d in get_source_items("Hire Order", ho.name)["items"]}, {a: 2})
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res, days_ago=2)
		self.assertEqual(self.row(rc, a).at_site_qty, 6)
		billing.generate_billing(rc, upto_date=self.day(-1))
		last = self.schedules(rc)[-1]
		qty = frappe.db.get_value("Rental Billing Schedule Item", {"parent": last.name, "item_code": a, "qty": 6}, "name")
		self.assertTrue(qty, "the extra material is billed once it is at site")

	# ------------------------------------------------------------------ 3 quantity decrease, never below site + reservations
	def test_3_quantity_decrease_stops_at_what_is_at_site(self):
		ho, rc, (a, _b) = self.hired()
		self.off_hire(rc, [{"item_code": a, "ownership": "Own", "returned_qty": 2}], days_ago=5)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.draft(ho, effective=nowdate(), changes={a: {"qty": 1}})
		self.assertIn("at site 2", str(ctx.exception))
		self.amend(ho, effective=nowdate(), changes={a: {"qty": 2}})
		row = self.row(rc, a)
		# the contract cap keeps the 2 already returned; nothing more can be delivered, at site stays 2
		self.assertEqual((row.qty, row.at_site_qty, row.pending_qty), (4, 2, 0))
		self.assertEqual(frappe.get_doc("Hire Order Amendment", frappe.db.get_value("Hire Order", ho.name, "current_amendment")).items[0].qty, 2)

	def test_3_a_decrease_below_the_open_reservation_is_refused(self):
		ho, rc, (a, _b) = self.hired()
		self.amend(ho, effective=nowdate(), changes={a: {"qty": 7}})
		self.reserve(rc, default=self.kochi)  # reserves the 3 more
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.draft(ho, effective=nowdate(), changes={a: {"qty": 5}})  # 4 at site + 3 reserved
		self.assertIn("reserved 3", str(ctx.exception))

	# ------------------------------------------------------------------ 4 add item (with its own LPO)
	def test_4_added_item_carries_its_lpo_to_delivery_and_invoice(self):
		ho, rc, (a, b) = self.hired()
		c = self.item({self.kochi: 30})
		self.amend(ho, effective=nowdate(), adds=[{"item_code": c, "qty": 3, "rate": 7, "rate_basis": "Daily", "customer_reference": "LPO-77", "required_from": nowdate()}])
		row = self.row(rc, c)
		self.assertEqual((row.qty, row.rate, row.customer_reference, row.is_additional or 0), (3, 7, "LPO-77", 0))
		res = self.reserve(rc, default=self.kochi)
		items = get_dispatch_items(rc, res)
		self.assertEqual({d["item_code"]: d.get("customer_reference") for d in items}, {c: "LPO-77"})
		self.deliver(rc, items, res, days_ago=2)
		sis = self.invoices(rc)
		rows = [d for si in sis for d in si.items if d.nxg_hire_item == c]
		self.assertTrue(rows and all(d.nxg_customer_reference == "LPO-77" for d in rows))
		self.assertIn("LPO-77", sis[-1].po_no)

	# ------------------------------------------------------------------ 5 remove item = close line, only when nothing is left out
	def test_5_a_line_with_material_at_site_cannot_be_closed(self):
		ho, rc, (a, b) = self.hired()
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.draft(ho, effective=nowdate(), changes={b: {"close_line": 1}})
		self.assertIn("still at the customer's site", str(ctx.exception))

	def test_5_a_returned_line_is_closed_and_kept_with_its_history(self):
		ho, rc, (a, b) = self.hired()
		self.off_hire(rc, [{"item_code": b, "ownership": "Own", "returned_qty": 2}], days_ago=5)
		am = self.amend(ho, effective=nowdate(), changes={b: {"close_line": 1, "qty": 0}})
		self.assertEqual(next(d for d in am.items if d.item_code == b).action, "REMOVE")
		row = self.row(rc, b)  # kept, closed, history intact
		self.assertEqual((row.line_closed, row.qty, row.dispatched_qty, row.returned_qty), (1, 2, 2, 2))
		self.assertNotIn(b, [d["item_code"] for d in get_source_items("Hire Order", ho.name)["items"]])
		with self.assertRaises(frappe.ValidationError):
			self.deliver(rc, [{"item_code": b, "qty": 1, "ownership": "Own", "source_warehouse": self.kochi}], None, days_ago=1)
		# the closed item stays on the order's history and cannot be dropped from a later revision
		with self.assertRaises(frappe.ValidationError):
			doc = rev.make_amendment(ho.name)
			doc.items = [d for d in doc.items if d.item_code != b]
			doc.amendment_reason = "x"
			doc.insert()

	# ------------------------------------------------------------------ 6 several revisions
	def test_6_multiple_revisions_chain_and_the_latest_snapshot_governs(self):
		ho, rc, (a, b) = self.hired()
		r1 = self.amend(ho, effective=nowdate(), changes={a: {"qty": 6}})
		r2 = self.amend(ho, effective=self.day(4), changes={a: {"rate": 20}})  # a future period start (weekly from the first delivery)
		self.assertEqual((r1.revision_no, r2.revision_no, r2.previous_revision, r2.base_revision), (1, 2, r1.name, 1))
		self.assertEqual(next(d for d in r2.items if d.item_code == a).previous_qty, 6)
		header, lines, revision = rev.projected(ho.name)
		self.assertEqual((revision, lines[a]["qty"], lines[a]["rate"]), (2, 6, 20))
		self.assertEqual(frappe.db.get_value("Hire Order", ho.name, "current_revision_no"), 1)  # revision 2 is not yet in force
		self.assertEqual(frappe.db.get_value("Hire Order Amendment", r1.name, "status"), "Effective")
		with self.assertRaises(frappe.ValidationError):
			self.draft(ho, effective=self.day(1), changes={b: {"qty": 3}})  # earlier than revision 2

	# ------------------------------------------------------------------ 7 billed periods are never rewritten
	def test_7_billed_periods_and_invoices_are_protected(self):
		ho, rc, (a, _b) = self.hired()
		billing.generate_billing(rc, upto_date=self.day(-4))
		before = [(s.name, s.sales_invoice, flt(frappe.db.get_value("Sales Invoice", s.sales_invoice, "grand_total"))) for s in self.schedules(rc)]
		self.assertTrue(before)
		billed = frappe.db.get_value("Rental Contract", rc, "last_billed_upto")
		with self.assertRaises(frappe.ValidationError):
			self.draft(ho, effective=billed, changes={a: {"rate": 99}})  # a billed day
		with self.assertRaises(frappe.ValidationError):
			self.draft(ho, effective=self.day(-8), changes={a: {"qty": 6}})
		self.amend(ho, effective=add_days(billed, 1), changes={a: {"rate": 15}})
		billing.generate_billing(rc, upto_date=self.day(-1))
		after = [(s.name, s.sales_invoice, flt(frappe.db.get_value("Sales Invoice", s.sales_invoice, "grand_total"))) for s in self.schedules(rc)]
		self.assertEqual(after[:len(before)], before)
		self.assertEqual(self.schedule_rate(after[0][0], a), 12)

	# ------------------------------------------------------------------ 8 discount and VAT keep working through a revision
	def test_8_a_revised_discount_affects_only_later_invoices_and_stays_within_its_cap(self):
		ho, rc, (a, b) = self.hired(disc_amount=66)
		billing.generate_billing(rc, upto_date=self.day(-4))
		first = frappe.get_doc("Sales Invoice", self.schedules(rc)[0].sales_invoice)
		given_first = flt(first.nxg_contract_discount)
		self.assertGreater(given_first, 0)
		self.amend(ho, effective=self.day(-3), header={"disc_amount": 100})
		sis = self.invoices(rc)
		self.assertEqual(flt(sis[0].nxg_contract_discount), given_first)  # the first invoice is untouched
		total = sum(flt(s.nxg_contract_discount) for s in sis)
		self.assertGreater(total, given_first)
		self.assertLessEqual(total, 100 + 0.001)
		for si in sis:
			self.assert_matches_erpnext(si)
		self.assertEqual(flt(frappe.db.get_value("Rental Contract", rc, "contract_discount_amount")), 100)

	def test_8_a_percentage_revision_applies_to_every_later_invoice(self):
		ho, rc, _i = self.hired(disc_percentage=10)
		billing.generate_billing(rc, upto_date=self.day(-4))
		self.amend(ho, effective=self.day(-3), header={"disc_percentage": 20})
		sis = self.invoices(rc)
		self.assertEqual([flt(s.additional_discount_percentage) for s in sis[:2]], [10, 20])
		for si in sis:
			self.assert_matches_erpnext(si)

	# ------------------------------------------------------------------ 9 approval safeguards
	def test_9_reject_cancel_and_no_double_application(self):
		ho, rc, (a, _b) = self.hired()
		before = self.row(rc, a).qty
		rejected = self.draft(ho, effective=nowdate(), changes={a: {"qty": 9}})
		workflow.submit_for_approval(rejected.name)
		with patch("frappe.get_roles", return_value=["Rental User"]), self.assertRaises(frappe.PermissionError):
			workflow.approve(rejected.name)
		workflow.reject(rejected.name, "Not agreed with the customer")
		self.assertEqual(frappe.db.get_value("Hire Order Amendment", rejected.name, ["status", "docstatus"]), ("Rejected", 0))
		self.assertEqual(self.row(rc, a).qty, before)
		# only one revision waits for approval at a time
		one = self.draft(ho, effective=nowdate(), changes={a: {"qty": 5}})
		workflow.submit_for_approval(one.name)
		two = self.draft(ho, effective=nowdate(), changes={a: {"qty": 6}})
		with self.assertRaises(frappe.ValidationError):
			workflow.submit_for_approval(two.name)
		workflow.recall(one.name)
		# an approved revision that has not started can be cancelled; an applied one cannot
		future = self.amend(ho, effective=self.day(4), changes={a: {"rate": 21}})
		workflow.cancel_amendment(future.name, "Customer withdrew")
		self.assertEqual(frappe.db.get_value("Hire Order Amendment", future.name, "status"), "Cancelled")
		self.assertEqual(rev.latest_live(ho.name), None)
		applied = self.amend(ho, effective=nowdate(), changes={a: {"qty": 5}})
		with self.assertRaises(frappe.ValidationError):
			workflow.cancel_amendment(applied.name, "oops")
		# applying twice changes nothing and billing makes no duplicate schedule
		rev.apply(applied.name)
		self.assertEqual(self.row(rc, a).qty, 5)
		billing.generate_billing(rc, upto_date=self.day(-1))
		n = len(self.schedules(rc))
		billing.generate_billing(rc, upto_date=self.day(-1))
		self.assertEqual(len(self.schedules(rc)), n)
		self.assertEqual(len({(s.from_date, s.to_date) for s in self.schedules(rc)}), n)

	def test_9_nothing_changed_and_unsubmitted_orders_are_refused(self):
		ho, rc, _i = self.hired()
		with self.assertRaises(frappe.ValidationError):
			self.draft(ho)
		draft_order = self.direct_order(self.customer_and_site(), [{"item_code": self.item({self.kochi: 5}), "qty": 1}], submit=False)
		with self.assertRaises(frappe.ValidationError):
			rev.make_amendment(draft_order.name)

	# ------------------------------------------------------------------ 10 ordinary Rental Contract edits are unchanged
	def test_10_the_existing_contract_edit_rules_still_hold(self):
		ho, rc, (a, _b) = self.hired()
		contract = frappe.get_doc("Rental Contract", rc)
		next(d for d in contract.items if d.item_code == a).qty = 3  # below the 4 dispatched
		with self.assertRaises(frappe.ValidationError):
			contract.save()
		contract = frappe.get_doc("Rental Contract", rc)
		next(d for d in contract.items if d.item_code == a).qty = 8
		contract.save()
		self.assertEqual(self.row(rc, a).qty, 8)
		self.assertFalse(frappe.db.get_value("Hire Order", ho.name, "current_revision_no"))

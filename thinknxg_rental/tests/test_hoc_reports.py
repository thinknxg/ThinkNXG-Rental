"""The nine HOC amendment / JCR / billing reports and the 2.11 upgrade patch."""
import frappe
from frappe.utils import flt

from thinknxg_rental.patches.v2_11 import hoc_amendment_traceability as patch
from thinknxg_rental.services import hoc_reports, jcr_billing
from thinknxg_rental.tests.test_hoc_amendments import TestHOCAmendments as Base


class TestHOCReports(Base):
	def scenario(self):
		hoc = self.hoc()
		a = hoc.items[0].name
		old = self.jcr(hoc, a, 60)
		inv = jcr_billing.make_combined_invoice(frappe.as_json([old.name]), "2026-01-31")
		amendment = self.amendment(hoc, [self.modify_a(hoc), self.add_c()])
		new = self.jcr(hoc, a, 90, erection="2026-02-10")
		return hoc, a, old, inv, amendment, new

	def test_all_reports_run_and_filter(self):
		hoc, a, old, inv, amendment, new = self.scenario()
		f = {"hire_order_contract": hoc.name}
		for name in hoc_reports.REPORT_FUNCTIONS:
			cols, rows = hoc_reports.run(name, {**f, "hoc_amendment": None} if name != "HOC Revision Comparison" else f)
			self.assertTrue(cols, name)
			self.assertTrue(rows, name)
		_, reg = hoc_reports.run("HOC Amendment Register", f)
		self.assertEqual([(r.amendment, r.revision_no, r.difference) for r in reg], [(amendment.name, 1, 2300)])
		for name in hoc_reports.REPORT_FUNCTIONS:
			if name != "HOC Revision Comparison":
				self.assertIn("lpo", [c["fieldname"] for c in hoc_reports.run(name, f)[0]], name)
		_, lines = hoc_reports.run("Amended Job Line Register", f)
		self.assertEqual(sorted((r.action, r.qty) for r in lines), [("ADD", 30), ("MODIFY", 150)])
		_, comp = hoc_reports.run("HOC Revision Comparison", {**f, "revision_a": 0, "revision_b": 1})
		self.assertIn("qty", next(r for r in comp if r["qty_b"] == 150)["changed"])
		_, jobs = hoc_reports.run("Job-wise Completion Report", f)
		self.assertEqual(sorted((r.revision_no, r.previous_qty, r.current_qty, r.total_qty, r.outstanding_qty) for r in jobs), [(0, 0, 60, 60, 40), (1, 60, 90, 150, 0)])
		_, by_amd = hoc_reports.run("Amendment-wise Billing Summary", f)
		self.assertEqual(sorted((r.revision_no, bool(r.hoc_amendment)) for r in by_amd), [(0, False), (1, True)])
		_, by_hoc = hoc_reports.run("HOC-wise Billing Summary", f)
		self.assertEqual(flt(by_hoc[0].billed), 1080)  # 600 + 480 invoiced
		_, trace = hoc_reports.run("Sales Invoice Traceability Report", f)
		self.assertEqual([r.sales_invoice for r in trace], [inv])
		_, pending = hoc_reports.run("JCR Pending Billing Report", {**f, "billing_status": "Pending"})
		self.assertTrue(all(r.billing_type for r in pending))
		_, due = hoc_reports.run("Unbilled Hire Charges Report", {**f, "to_date": "2026-02-28"})
		self.assertEqual(sum(r.periods for r in due) > 0, True)

	def test_lpo_on_reports_and_sales_invoice(self):
		hoc = self.hoc()
		frappe.db.set_value("Hire Order Contract", hoc.name, {"customer_reference": "LPO-1", "customer_reference_date": "2025-12-20"})
		hoc.reload()
		a = hoc.items[0].name
		old = self.jcr(hoc, a, 60)
		inv = jcr_billing.make_combined_invoice(frappe.as_json([old.name]), "2026-01-31")
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv, ["po_no", "po_date"]), ("LPO-1", frappe.utils.getdate("2025-12-20")))
		amd = self.amendment(hoc, [self.modify_a(hoc)], approve=False)
		amd.update({"customer_reference": "LPO-2", "amended_lpo_date": "2026-01-25"})
		amd.save()
		from thinknxg_rental.thinknxg_rental.doctype.hire_order_contract_amendment import hire_order_contract_amendment as amd_mod
		amd_mod.submit_for_approval(amd.name)
		amd_mod.approve(amd.name)
		new = self.jcr(hoc, a, 90, erection="2026-02-10")
		inv2 = jcr_billing.make_combined_invoice(frappe.as_json([new.name]), "2026-03-31")
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv2, ["po_no", "po_date"]), ("LPO-2", frappe.utils.getdate("2026-01-25")))
		_, trace = hoc_reports.run("Sales Invoice Traceability Report", {"hire_order_contract": hoc.name})
		self.assertEqual({r.sales_invoice: r.lpo for r in trace}, {inv: "LPO-1", inv2: "LPO-2"})
		_, reg = hoc_reports.run("HOC Amendment Register", {"hire_order_contract": hoc.name})
		self.assertEqual((reg[0].lpo, str(reg[0].lpo_date)), ("LPO-2", "2026-01-25"))
		_, jobs = hoc_reports.run("Job-wise Completion Report", {"hire_order_contract": hoc.name})
		self.assertEqual(sorted(r.lpo for r in jobs), ["LPO-1", "LPO-2"])

	def test_patch_is_idempotent_and_keeps_values(self):
		hoc, a, old, inv, amendment, new = self.scenario()
		snap = lambda: frappe.get_all("JCR Billing Schedule", filters={"hire_order_contract": hoc.name}, fields=["name", "amount", "status", "sales_invoice", "contract_item", "revision_no", "total_amount"], order_by="name")
		frappe.db.sql("update `tabJCR Billing Schedule` set contract_item = null where hire_order_contract = %s and hoc_amendment is null", hoc.name)  # as before the upgrade
		patch.execute()
		once = snap()
		patch.execute()
		self.assertEqual(snap(), once)
		self.assertTrue(all(r.contract_item for r in once))
		self.assertEqual([r.amount for r in once if r.sales_invoice == inv][:2], [600, 480])
		self.assertEqual(frappe.db.count("Hire Order Contract Amendment", {"hire_order_contract": hoc.name}), 1)  # none created

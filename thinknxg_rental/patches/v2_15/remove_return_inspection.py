"""v2.15: returns are inspected on the Hire Off-Hire Note itself, so the separate Rental Return Inspection
DocType (and the note's Inspection Pending status) is removed. No data is converted."""
import frappe


def execute():
	for name in ("Rental Return Inspection Item", "Rental Return Inspection"):
		if frappe.db.exists("DocType", name):
			frappe.delete_doc("DocType", name, force=True, ignore_missing=True, delete_permanently=True)
	if frappe.db.table_exists("Hire Off-Hire Note"):
		frappe.db.sql("update `tabHire Off-Hire Note` set status = 'Completed' where status = 'Inspection Pending'")

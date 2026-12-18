"""Hire Delivery Order: the transport invoice link `purchase_invoice` is now `transport_purchase_invoice`.

The column is renamed in place (values kept) so a site that already posted transport invoices keeps their links.
Runs before the model sync; idempotent."""
import frappe
from frappe.model.utils.rename_field import rename_field


def execute():
	if not frappe.db.has_column("Hire Delivery Order", "purchase_invoice") or frappe.db.has_column("Hire Delivery Order", "transport_purchase_invoice"):
		return
	frappe.reload_doc("thinknxg_rental", "doctype", "hire_delivery_order")
	rename_field("Hire Delivery Order", "purchase_invoice", "transport_purchase_invoice")

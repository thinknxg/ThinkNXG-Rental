"""Transport charges of Hire Delivery Orders, read from the Purchase Invoices they posted (services/transport.py).

The source is the Purchase Invoice, so the amounts, VAT, payment status and outstanding are ERPNext's own figures. Only
submitted invoices of submitted Hire Delivery Orders are counted: a cancelled invoice (cancelling the delivery cancels it)
or the invoice of a cancelled / amended-away delivery never adds to a total, and an amended delivery counts once, by its
own invoice. Read through Frappe's permission-aware lists, so a user sees only what they may read.
"""
import frappe
from frappe import _
from frappe.utils import flt

PI = "Purchase Invoice"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns():
	def col(fieldname, label, fieldtype="Data", width=120, options=None):
		return {"fieldname": fieldname, "label": _(label), "fieldtype": fieldtype, "width": width, "options": options}

	return [
		col("hire_delivery_order", "Hire Delivery Order", "Link", 160, "Hire Delivery Order"),
		col("customer", "Customer", "Link", 150, "Customer"),
		col("customer_reference", "Customer Reference / LPO", "Data", 150),
		col("transporter", "Transporter", "Link", 150, "Supplier"),
		col("rental_contract", "Rental Contract", "Link", 150, "Rental Contract"),
		col("project", "Project", "Link", 130, "Project"),
		col("posting_date", "Transport Posting Date", "Date", 120),
		col("purchase_invoice", "Purchase Invoice", "Link", 150, PI),
		col("invoice_status", "PI Status", "Data", 100),
		col("transport_charges", "Transport Charges", "Currency", 120),
		col("vat_amount", "VAT Amount", "Currency", 110),
		col("grand_total", "Grand Total", "Currency", 120),
		col("outstanding_amount", "Outstanding", "Currency", 120),
		col("paid_amount", "Paid", "Currency", 110),
	]


def get_data(filters):
	orders = {}
	hdo_filters = {"docstatus": 1}
	for field in ("customer", "customer_reference", "rental_contract", "project", "company"):
		if filters.get(field):
			hdo_filters[field] = filters[field]
	if filters.get("hire_delivery_order"):
		hdo_filters["name"] = filters.hire_delivery_order
	for o in frappe.get_list("Hire Delivery Order", filters=hdo_filters, limit_page_length=0,
			fields=["name", "customer", "customer_reference", "rental_contract", "project", "transport_purchase_invoice"]):
		orders[o.name] = o
	if not orders:
		return []
	conditions = {"docstatus": 1, "nxg_hire_delivery_order": ["in", list(orders)]}
	if filters.get("company"):
		conditions["company"] = filters.company
	if filters.get("transporter"):
		conditions["supplier"] = filters.transporter
	if filters.get("invoice_status"):
		conditions["status"] = filters.invoice_status
	if filters.get("from_date") and filters.get("to_date"):
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]
	elif filters.get("from_date"):
		conditions["posting_date"] = [">=", filters.from_date]
	elif filters.get("to_date"):
		conditions["posting_date"] = ["<=", filters.to_date]
	rows = []
	for i in frappe.get_list(PI, filters=conditions, order_by="posting_date, name", limit_page_length=0,
			fields=["name", "posting_date", "supplier", "nxg_hire_delivery_order", "status", "net_total", "total_taxes_and_charges",
				"grand_total", "outstanding_amount"]):
		o = orders[i.nxg_hire_delivery_order]
		rows.append({
			"hire_delivery_order": o.name, "customer": o.customer, "customer_reference": o.customer_reference, "transporter": i.supplier,
			"rental_contract": o.rental_contract, "project": o.project, "posting_date": i.posting_date, "purchase_invoice": i.name,
			"invoice_status": i.status, "transport_charges": flt(i.net_total), "vat_amount": flt(i.total_taxes_and_charges),
			"grand_total": flt(i.grand_total), "outstanding_amount": flt(i.outstanding_amount),
			"paid_amount": flt(i.grand_total) - flt(i.outstanding_amount),
		})
	return rows

"""Transport charges of Hire Delivery Orders, by Rental Contract, Project, Customer or Transporter.

Each charge is the Purchase Invoice the Hire Delivery Order posted (services/transport.py). Only submitted Hire Delivery
Orders with a submitted invoice are counted, so a cancelled or amended-away delivery never adds to the total. Read through
Frappe's permission-aware list, so a user sees only the companies, projects and documents they may read.
"""
import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
	filters = frappe._dict(filters or {})
	rows, unposted = get_data(filters)
	message = None
	if unposted:
		message = _("{0} submitted Hire Delivery Order(s) with transport charges have no submitted Purchase Invoice and are not counted: {1}").format(
			len(unposted), ", ".join(unposted[:10]))
	return get_columns(), rows, message


def get_columns():
	def col(fieldname, label, fieldtype="Data", width=120, options=None):
		return {"fieldname": fieldname, "label": _(label), "fieldtype": fieldtype, "width": width, "options": options}

	return [
		col("posting_date", "Posting Date", "Date", 100),
		col("hire_delivery_order", "Hire Delivery Order", "Link", 160, "Hire Delivery Order"),
		col("rental_contract", "Rental Contract", "Link", 150, "Rental Contract"),
		col("project", "Project", "Link", 130, "Project"),
		col("customer", "Customer", "Link", 150, "Customer"),
		col("transporter", "Transporter", "Link", 150, "Supplier"),
		col("transport_charges", "Transport Charges", "Currency", 130),
		col("expense_account", "Expense Account", "Link", 200, "Account"),
		col("purchase_invoice", "Purchase Invoice", "Link", 150, "Purchase Invoice"),
		col("invoice_status", "Invoice Status", "Data", 110),
		col("outstanding_amount", "Outstanding", "Currency", 120),
	]


def get_data(filters):
	conditions = {"docstatus": 1, "transport_charges": [">", 0]}
	for field in ("company", "rental_contract", "project", "customer", "transporter"):
		if filters.get(field):
			conditions[field] = filters[field]
	if filters.get("hire_delivery_order"):
		conditions["name"] = filters.hire_delivery_order
	if filters.get("from_date") and filters.get("to_date"):
		conditions["posting_date"] = ["between", [filters.from_date, filters.to_date]]
	elif filters.get("from_date"):
		conditions["posting_date"] = [">=", filters.from_date]
	elif filters.get("to_date"):
		conditions["posting_date"] = ["<=", filters.to_date]
	orders = frappe.get_list("Hire Delivery Order", filters=conditions, order_by="posting_date, name",
		fields=["name", "posting_date", "rental_contract", "project", "customer", "transporter", "transport_charges",
			"transport_expense_account", "purchase_invoice"], limit_page_length=0)
	invoices = {}
	names = [o.purchase_invoice for o in orders if o.purchase_invoice]
	if names:
		invoices = {i.name: i for i in frappe.get_all("Purchase Invoice", filters={"name": ["in", names]},
			fields=["name", "docstatus", "status", "outstanding_amount"])}
	rows, unposted = [], []
	for o in orders:
		invoice = invoices.get(o.purchase_invoice)
		if not invoice or invoice.docstatus != 1:
			unposted.append(o.name)
			continue
		rows.append({
			"posting_date": o.posting_date, "hire_delivery_order": o.name, "rental_contract": o.rental_contract, "project": o.project,
			"customer": o.customer, "transporter": o.transporter, "transport_charges": flt(o.transport_charges),
			"expense_account": o.transport_expense_account, "purchase_invoice": invoice.name, "invoice_status": invoice.status,
			"outstanding_amount": flt(invoice.outstanding_amount),
		})
	return rows, unposted

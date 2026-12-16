"""Transport charges of a Hire Delivery Order, posted as a Purchase Invoice from the transporter (a Supplier).

Why a Purchase Invoice and not a Journal Entry: the charge is a payable to a supplier, so it belongs in the supplier's
ageing and is paid through the usual Payment Entry. The invoice debits the Transport Expense Account and credits the
transporter's payable account (the company's Payables account for that supplier, never a typed-in name).

Lifecycle
* Entering or changing the charge needs the right to create Purchase Invoices; submitting needs the right to submit them.
* The invoice is made once, when the Hire Delivery Order is submitted. The transport fields are then locked, so a later
  save cannot make another one; a second run finds the invoice by its link and does nothing.
* Cancelling the Hire Delivery Order cancels the invoice (refused once it has been paid: cancel the payment first). The
  invoice cannot be cancelled on its own. An amendment is a new document and posts its own invoice.
"""
import frappe
from frappe import _
from frappe.utils import flt

PI = "Purchase Invoice"


def default_account(company):
	"""The company's Transport Expense Account, set on its Rental Company Profile."""
	return frappe.db.get_value("Rental Company Profile", {"company": company, "disabled": 0}, "default_transport_expense_account")


def validate(doc):
	"""Called from Hire Delivery Order.validate."""
	charges = flt(doc.transport_charges)
	if charges < 0:
		frappe.throw(_("Transport Charges cannot be negative"))
	if not charges:
		return
	if not doc.transporter:
		frappe.throw(_("Select the Transporter the transport charges are payable to"), title=_("Transporter Required"))
	if (doc.is_new() or doc.has_value_changed("transport_charges")) and not frappe.has_permission(PI, "create"):
		frappe.throw(_("You need permission to create Purchase Invoices to enter transport charges"), frappe.PermissionError)
	doc.transport_expense_account = doc.transport_expense_account or default_account(doc.company)
	if not doc.transport_expense_account:
		frappe.throw(_("Select the Transport Expense Account, or set a default on the Rental Company Profile of {0}").format(doc.company),
			title=_("Transport Expense Account"))
	account = frappe.db.get_value("Account", doc.transport_expense_account, ["company", "root_type", "is_group", "disabled"], as_dict=True)
	if account.company != doc.company or account.root_type != "Expense" or account.is_group or account.disabled:
		frappe.throw(_("{0} must be an enabled Expense account of {1}").format(frappe.bold(doc.transport_expense_account), doc.company))
	if not doc.cost_center:
		doc.cost_center = frappe.db.get_value("Rental Contract", doc.rental_contract, "cost_center") or frappe.get_cached_value("Company", doc.company, "cost_center")
	if doc.cost_center and frappe.db.get_value("Cost Center", doc.cost_center, "company") != doc.company:
		frappe.throw(_("Cost Center {0} belongs to another company").format(doc.cost_center))


def before_update_after_submit(doc):
	"""Called from Hire Delivery Order.before_update_after_submit (validate does not run on a submitted document): once the
	invoice is posted, the transporter it was posted to cannot be changed by editing the delivery."""
	if doc.purchase_invoice and doc.has_value_changed("transporter"):
		frappe.throw(_("The transport invoice {0} is already posted to {1}. Cancel this Hire Delivery Order and amend it to change the transporter.").format(
			doc.purchase_invoice, frappe.bold(doc.get_db_value("transporter"))))


def post(doc):
	"""Called from Hire Delivery Order.on_submit: the Purchase Invoice of the transport charges, made once."""
	if flt(doc.transport_charges) <= 0 or doc.purchase_invoice:
		return
	existing = frappe.db.get_value(PI, {"nxg_hire_delivery_order": doc.name, "docstatus": ["<", 2]})
	if existing:
		doc.db_set("purchase_invoice", existing)
		return
	if not frappe.has_permission(PI, "submit"):
		frappe.throw(_("You need permission to submit Purchase Invoices to submit a Hire Delivery Order with transport charges"), frappe.PermissionError)
	from erpnext.accounts.party import get_party_account

	invoice = frappe.new_doc(PI)
	invoice.update({
		"company": doc.company,
		"supplier": doc.transporter,
		"posting_date": doc.posting_date,
		"set_posting_time": 1,
		"bill_no": doc.dispatch_reference,
		"bill_date": doc.posting_date,
		"project": doc.project,
		"cost_center": doc.cost_center,
		"credit_to": get_party_account("Supplier", doc.transporter, doc.company),
		"nxg_hire_delivery_order": doc.name,
		"nxg_rental_contract": doc.rental_contract,
		"remarks": _("Transport charges - Hire Delivery Order {0}, Rental Contract {1}, customer {2}").format(doc.name, doc.rental_contract, doc.customer_name),
	})
	invoice.append("items", {
		"item_name": _("Transport charges - {0}").format(doc.name),
		"description": _("Transport of rental material to {0}. Hire Delivery Order {1}, Rental Contract {2}. Vehicle {3}.").format(
			doc.rental_site, doc.name, doc.rental_contract, doc.vehicle_no or "-"),
		"uom": frappe.db.get_value("UOM", "Nos") or frappe.db.get_single_value("Stock Settings", "stock_uom"),
		"qty": 1,
		"rate": flt(doc.transport_charges),
		"expense_account": doc.transport_expense_account,
		"cost_center": doc.cost_center,
		"project": doc.project,
	})
	invoice.flags.ignore_permissions = True
	invoice.insert()
	invoice.submit()
	doc.db_set("purchase_invoice", invoice.name)


def cancel(doc):
	"""Called from Hire Delivery Order.on_cancel."""
	if not doc.purchase_invoice or frappe.db.get_value(PI, doc.purchase_invoice, "docstatus") != 1:
		return
	if not frappe.has_permission(PI, "cancel"):
		frappe.throw(_("You need permission to cancel Purchase Invoices to cancel a Hire Delivery Order with transport charges"), frappe.PermissionError)
	invoice = frappe.get_doc(PI, doc.purchase_invoice)
	if flt(invoice.outstanding_amount, 3) != flt(invoice.grand_total, 3):
		frappe.throw(_("Cannot cancel: the transport invoice {0} has been paid or adjusted. Cancel the payment first.").format(invoice.name))
	invoice.flags.ignore_permissions = True
	invoice.flags.from_hire_delivery_order = True
	invoice.cancel()


def purchase_invoice_before_cancel(doc, method=None):
	"""A transport invoice is cancelled only through its Hire Delivery Order."""
	name = doc.get("nxg_hire_delivery_order")
	if name and not doc.flags.from_hire_delivery_order and frappe.db.get_value("Hire Delivery Order", name, "docstatus") == 1:
		frappe.throw(_("This invoice posts the transport charges of Hire Delivery Order {0}. Cancel the Hire Delivery Order instead.").format(name))

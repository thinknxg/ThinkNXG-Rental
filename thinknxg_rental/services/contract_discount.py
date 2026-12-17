"""The discount agreed on a Hire Order, carried into the Rental Invoices of its contract.

The Hire Order's discount (Percentage or Fixed Amount, on Net Total or Grand Total) is copied to the Rental Contract when
the contract is made from it (set_source). Every Sales Invoice made from a billing schedule then takes its share, using
ERPNext's own discount fields so Net Total, VAT and Grand Total are worked out by ERPNext in its usual order:

* Percentage: the same percentage on every invoice (ERPNext's Additional Discount Percentage), so the discount follows
  the amount actually billed, whatever the period or the items.
* Fixed amount: shared over the invoices in proportion to what each bills against the Hire Order's estimated net total:
      share = discount x invoice gross / estimated net total, never more than what is left of the discount.
  The discount already given is the sum of `nxg_contract_discount` on the contract's invoices that are not cancelled, so
  a cancelled invoice (or a deleted draft) gives its share back, a partial period takes a proportional share, and the
  cumulative discount can never exceed the discount of the Hire Order. When hire runs longer than estimated, the later
  invoices get nothing once the whole discount has been given.

Only contracts made from a Hire Order carry a discount; the pro forma prepaid credit (billing.make_sales_invoice) is added
to the same invoice discount, so the two never apply twice.
"""
import frappe
from frappe.utils import flt

ON = ("Net Total", "Grand Total")


def contract_terms(contract):
	"""(apply_on, percentage, amount, estimated_net_total) of a contract, or None when it carries no discount."""
	if contract.get("source_type") != "Hire Order":
		return None
	pct, amount = flt(contract.get("contract_discount_percentage")), flt(contract.get("contract_discount_amount"))
	if pct <= 0 and amount <= 0:
		return None
	apply_on = contract.get("contract_discount_on") if contract.get("contract_discount_on") in ON else "Net Total"
	return apply_on, pct, amount, flt(contract.get("contract_estimated_net_total"))


def given(contract_name):
	"""Discount already given on the contract's invoices that are not cancelled."""
	return flt(frappe.db.sql(
		"""select sum(nxg_contract_discount) from `tabSales Invoice`
		where docstatus < 2 and nxg_rental_contract = %s and ifnull(nxg_rental_billing_schedule, '') != ''""", contract_name)[0][0])


def share(contract, gross, precision=3):
	"""(apply_on, percentage, amount) the invoice of `gross` takes: percentage and amount are 0 when not that kind of discount."""
	terms = contract_terms(contract)
	if not terms or flt(gross) <= 0:
		return None
	apply_on, pct, amount, estimate = terms
	if pct > 0:
		return apply_on, pct, flt(gross * pct / 100, precision)
	left = max(amount - given(contract.name), 0)
	part = amount * flt(gross) / estimate if estimate > 0 else left
	return apply_on, 0, flt(min(part, left, gross), precision)


def apply(invoice, contract, gross, credit=0):
	"""Put the contract's discount (and any prepaid credit) on the invoice before taxes are worked out."""
	got = share(contract, gross, invoice.precision("discount_amount") if hasattr(invoice, "precision") else 3)
	credit = flt(credit)
	if not got and credit <= 0:
		return 0
	apply_on, pct, discount = got or ("Net Total", 0, 0)
	invoice.apply_discount_on = apply_on if discount > 0 else "Net Total"
	if pct > 0 and credit <= 0:
		# ERPNext works the amount out itself from the percentage
		invoice.additional_discount_percentage = pct
	else:
		invoice.discount_amount = min(discount + credit, flt(gross)) if apply_on == "Net Total" else discount + credit
	invoice.nxg_contract_discount = discount
	return discount

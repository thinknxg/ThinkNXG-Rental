"""Rental Contracts, Hire Off-Hire Notes and Hire Delivery Orders made before the customer's LPO was carried to them get it from their source
(Hire Order or Hire Order Contract) and contract. Only empty values are filled; nothing is overwritten."""
import frappe


def execute():
	for source_type in ("Hire Order", "Hire Order Contract"):
		if not frappe.db.has_column(source_type, "customer_reference_date"):
			continue
		rows = frappe.db.sql(
			f"""select c.name, s.customer_reference, s.customer_reference_date from `tabRental Contract` c
			inner join `tab{source_type}` s on s.name = c.source_document
			where c.source_type = %s and ifnull(c.customer_reference, '') = ''
			and (ifnull(s.customer_reference, '') != '' or s.customer_reference_date is not null)""",
			source_type,
			as_dict=True,
		)
		for r in rows:
			frappe.db.set_value("Rental Contract", r.name, {"customer_reference": r.customer_reference,
				"customer_reference_date": r.customer_reference_date}, update_modified=False)
	frappe.db.sql(
		"""update `tabHire Off-Hire Note` n inner join `tabRental Contract` c on c.name = n.rental_contract
		set n.customer_reference = c.customer_reference, n.hire_order = c.hire_order, n.hire_order_contract = c.hire_order_contract
		where ifnull(n.customer_reference, '') = '' and ifnull(n.hire_order, '') = '' and ifnull(n.hire_order_contract, '') = ''"""
	)
	# delivery orders: only those with no reference of their own take the contract's (a typed value is never replaced)
	frappe.db.sql(
		"""update `tabHire Delivery Order` d inner join `tabRental Contract` c on c.name = d.rental_contract
		set d.customer_reference = c.customer_reference
		where ifnull(d.customer_reference, '') = '' and ifnull(c.customer_reference, '') != ''"""
	)

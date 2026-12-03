"""HOC amendments (2.11): give the existing Job Completion Report lines and billing schedules the revision fields.

Idempotent and value-preserving: every existing line is revision 0 (the original contract), its contract item stays
the Hire Order Contract Item it already points to, and the quantities, rates, invoices and amounts are not touched.
No amendment is created."""
import frappe


def execute():
	if not frappe.db.table_exists("JCR Billing Schedule") or not frappe.db.has_column("JCR Billing Schedule", "contract_item"):
		return
	line = "`tabJob Completion Report Line`"
	# original quantity and totals of the lines reported before revisions existed (rows already filled are left alone)
	frappe.db.sql(f"""update {line} set original_qty = nxg_contract_qty where ifnull(original_qty, 0) = 0 and ifnull(nxg_contract_qty, 0) > 0""")
	frappe.db.sql(f"""update {line} set total_completed_qty = job_qty where ifnull(total_completed_qty, 0) = 0 and ifnull(job_qty, 0) > 0
		and ifnull(hoc_amendment, '') = '' and ifnull(previously_completed_qty, 0) = 0""")
	# schedules: contract item, revision 0, rate and total from the JCR line / the amount they already carry
	frappe.db.sql(f"""update `tabJCR Billing Schedule` s inner join {line} l on l.name = s.jcr_line
		set s.contract_item = l.contract_item where ifnull(s.contract_item, '') = ''""")
	frappe.db.sql("""update `tabJCR Billing Schedule` set total_amount = amount where ifnull(total_amount, 0) = 0 and ifnull(amount, 0) != 0""")
	frappe.db.sql("""update `tabJCR Billing Schedule` s inner join `tabJob Completion Report Line` l on l.name = s.jcr_line
		set s.billing_rate = if(s.billing_type = 'Contract', l.contract_rate, l.excess_rate) where ifnull(s.billing_rate, 0) = 0""")
	# the Sales Invoices already made from schedules: HOC reference, so the traceability report finds them
	frappe.db.sql("""update `tabSales Invoice` si inner join (select sales_invoice, max(hire_order_contract) as hoc from `tabJCR Billing Schedule`
			where ifnull(sales_invoice, '') != '' and ifnull(hire_order_contract, '') != '' group by sales_invoice) x on x.sales_invoice = si.name
		set si.nxg_hoc = x.hoc where ifnull(si.nxg_hoc, '') = ''""")

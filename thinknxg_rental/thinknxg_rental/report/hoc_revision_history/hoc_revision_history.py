import frappe
from frappe import _


def execute(filters=None):
	"""Every revision of every contract job line: what it was, what it became, who approved it and from when."""
	filters = frappe._dict(filters or {})
	where, values = ["1 = 1"], {}
	for field, column in (("hire_order_contract", "a.hire_order_contract"), ("customer", "a.customer"), ("status", "a.status")):
		if filters.get(field):
			where.append(f"{column} = %({field})s")
			values[field] = filters[field]
	if filters.get("from_date"):
		where.append("a.effective_date >= %(from_date)s")
		values["from_date"] = filters.from_date
	if filters.get("to_date"):
		where.append("a.effective_date <= %(to_date)s")
		values["to_date"] = filters.to_date
	data = frappe.db.sql(
		f"""select a.hire_order_contract, a.customer_name, a.name as amendment, a.amendment_type, a.revision_no as amendment_revision,
			l.amendment_action, l.hoc_line, concat(ifnull(l.job_type_name, l.job_type), ifnull(concat(' @ ', l.location), '')) as job_line,
			l.revision_no, l.previous_revision, l.effective_date, a.status, l.contract_qty, l.revised_qty, l.original_duration, l.revised_duration,
			l.original_rate, l.revised_rate, l.original_excess_rate, l.revised_excess_rate, a.amendment_reason, a.prepared_by, a.approved_by, a.approval_date
		from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
		where a.docstatus < 2 and {' and '.join(where)}
		order by a.hire_order_contract, l.hoc_line, l.revision_no""", values, as_dict=True)
	link = lambda f, label, o, w=140: {"fieldname": f, "label": _(label), "fieldtype": "Link", "options": o, "width": w}
	num = lambda f, label, t="Float", w=90: {"fieldname": f, "label": _(label), "fieldtype": t, "width": w}
	text = lambda f, label, w=120: {"fieldname": f, "label": _(label), "fieldtype": "Data", "width": w}
	columns = [
		link("hire_order_contract", "Hire Order Contract", "Hire Order Contract"), text("customer_name", "Customer", 150),
		link("amendment", "Amendment", "Hire Order Contract Amendment"), text("amendment_type", "Type", 150), text("amendment_action", "Action", 70),
		text("job_line", "Job Line", 180), num("revision_no", "Revision", "Int", 70), {"fieldname": "effective_date", "label": _("Effective"), "fieldtype": "Date", "width": 95},
		text("status", "Status", 100), num("contract_qty", "Qty Before"), num("revised_qty", "Qty After"), num("original_duration", "Days Before", "Int"),
		num("revised_duration", "Days After", "Int"), num("original_rate", "Charge Before", "Currency"), num("revised_rate", "Charge After", "Currency"),
		num("original_excess_rate", "Excess Before", "Currency"), num("revised_excess_rate", "Excess After", "Currency"), text("amendment_reason", "Reason", 200),
		link("prepared_by", "Prepared By", "User"), link("approved_by", "Approved By", "User"), {"fieldname": "approval_date", "label": _("Approved On"), "fieldtype": "Date", "width": 95},
	]
	return columns, data

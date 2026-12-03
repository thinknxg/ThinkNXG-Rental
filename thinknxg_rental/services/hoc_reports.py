"""Data for the HOC amendment, Job Completion Report and billing reports.

Each function takes the report filters and returns (columns, rows). The Script Reports are thin wrappers, so the
Command Center and the desk reports show the same numbers. Filters used by every report where they apply:
company, customer, project, hire_order_contract, hoc_amendment, job_type, location, from_date, to_date, billing_status.
"""
import frappe
from frappe import _
from frappe.utils import flt, nowdate

from thinknxg_rental.services import hoc_revisions as rev


def _col(fieldname, label, fieldtype="Data", width=120, options=None):
	return {"fieldname": fieldname, "label": _(label), "fieldtype": fieldtype, "width": width, "options": options}


def _where(filters, spec, base=None):
	"""spec: filter name -> (sql column, operator). Returns (conditions, values)."""
	conditions, values = list(base or []), {}
	for key, (column, op) in spec.items():
		if filters.get(key):
			conditions.append(f"{column} {op} %({key})s")
			values[key] = filters[key]
	return " and ".join(conditions) or "1=1", values


HOC_SPEC = {"company": ("h.company", "="), "customer": ("h.customer", "="), "project": ("h.project", "="), "hire_order_contract": ("h.name", "=")}
CURRENCY, DATE, FLOAT, INT, LINK = "Currency", "Date", "Float", "Int", "Link"


def amendment_register(f):
	cond, v = _where(f, {**HOC_SPEC, "hoc_amendment": ("a.name", "="), "from_date": ("a.effective_date", ">="), "to_date": ("a.effective_date", "<=")})
	if f.get("billing_status"):  # for amendments the status is the workflow status
		cond += " and a.status = %(billing_status)s"
		v["billing_status"] = f.billing_status
	for key, column in (("job_type", "job_type"), ("location", "location")):
		if f.get(key):
			cond += f" and exists (select 1 from `tabHOC Amendment Job Line` l where l.parent = a.name and l.{column} = %({key})s)"
			v[key] = f[key]
	rows = frappe.db.sql(f"""select a.name as amendment, a.hire_order_contract, a.customer, h.project, a.revision_no, a.amendment_type, a.status, a.amendment_date,
			a.effective_date, ifnull(nullif(a.customer_reference, ''), h.customer_reference) as lpo, if(ifnull(a.customer_reference, '') != '', a.amended_lpo_date, h.customer_reference_date) as lpo_date, a.original_amount, a.revised_amount, a.difference, a.approved_by, a.approval_date, a.amendment_reason
		from `tabHire Order Contract Amendment` a inner join `tabHire Order Contract` h on h.name = a.hire_order_contract
		where a.docstatus < 2 and {cond} order by a.effective_date desc, a.name desc""", v, as_dict=True)
	cols = [_col("amendment", "Amendment", LINK, 150, "Hire Order Contract Amendment"), _col("hire_order_contract", "HOC", LINK, 130, "Hire Order Contract"),
		_col("customer", "Customer", LINK, 150, "Customer"), _col("project", "Project", LINK, 110, "Project"), _col("revision_no", "Revision", INT, 80),
		_col("amendment_type", "Type", width=150), _col("status", "Status", width=110), _col("amendment_date", "Amendment Date", DATE, 110),
		_col("effective_date", "Effective Date", DATE, 110), _col("lpo", "Customer Reference / LPO", width=140), _col("lpo_date", "LPO Date", DATE, 100), _col("original_amount", "Original Value", CURRENCY, 120), _col("revised_amount", "Revised Value", CURRENCY, 120),
		_col("difference", "Difference", CURRENCY, 110), _col("approved_by", "Approved By", LINK, 130, "User"), _col("approval_date", "Approval Date", DATE, 110),
		_col("amendment_reason", "Reason", width=200)]
	return cols, rows


def revision_comparison(f):
	if not f.get("hire_order_contract"):
		frappe.throw(_("Choose a Hire Order Contract to compare its revisions"))
	data = rev.compare_revisions(f.hire_order_contract, f.get("revision_a") or 0, f.get("revision_b"))
	rows = []
	for r in data["rows"]:
		a, b = r.get("a") or {}, r.get("b") or {}
		rows.append({"key": r["key"], "job_type": r.get("job_type_name"), "location": r.get("location"), "qty_a": flt(a.get("qty")), "qty_b": flt(b.get("qty")),
			"days_a": a.get("included_days"), "days_b": b.get("included_days"), "rate_a": flt(a.get("contract_rate")), "rate_b": flt(b.get("contract_rate")),
			"excess_a": flt(a.get("excess_rate")), "excess_b": flt(b.get("excess_rate")), "amount_a": flt(r.get("amount_a")), "amount_b": flt(r.get("amount_b")),
			"changed": ", ".join(r.get("changed") or [])})
	cols = [_col("job_type", "Job Type", width=170), _col("location", "Location", width=120), _col("qty_a", "Qty (From)", FLOAT, 90), _col("qty_b", "Qty (To)", FLOAT, 90),
		_col("days_a", "Days (From)", INT, 90), _col("days_b", "Days (To)", INT, 90), _col("rate_a", "Rate (From)", CURRENCY, 100), _col("rate_b", "Rate (To)", CURRENCY, 100),
		_col("excess_a", "Excess (From)", CURRENCY, 100), _col("excess_b", "Excess (To)", CURRENCY, 100), _col("amount_a", "Value (From)", CURRENCY, 110),
		_col("amount_b", "Value (To)", CURRENCY, 110), _col("changed", "Changed", width=220)]
	return cols, rows


def jobwise_completion(f):
	cond, v = _where(f, {**HOC_SPEC, "hoc_amendment": ("l.hoc_amendment", "="), "job_type": ("l.job_type", "="), "location": ("l.location", "="),
		"from_date": ("l.erection_date", ">="), "to_date": ("l.erection_date", "<=")}, ["j.docstatus = 1"])
	rows = frappe.db.sql(f"""select j.name as jcr, j.hire_order_contract, j.customer, h.project, l.job_type_name as job_type, l.location, l.revision_no, l.hoc_amendment,
			l.original_qty, l.nxg_contract_qty as contract_qty, l.previously_completed_qty as previous_qty, l.job_qty as current_qty, l.total_completed_qty as total_qty,
			l.nxg_balance_qty as outstanding_qty, l.erection_date, l.dismantle_date, l.contract_rate, l.status, l.total_billed_amount,
			ifnull(nullif(am.customer_reference, ''), h.customer_reference) as lpo, if(ifnull(am.customer_reference, '') != '', am.amended_lpo_date, h.customer_reference_date) as lpo_date
		from `tabJob Completion Report Line` l inner join `tabJob Completion Report` j on j.name = l.parent
		inner join `tabHire Order Contract` h on h.name = j.hire_order_contract
		left join `tabHire Order Contract Amendment` am on am.name = l.hoc_amendment where {cond} order by l.erection_date, j.name""", v, as_dict=True)
	cols = [_col("jcr", "JCR", LINK, 130, "Job Completion Report"), _col("hire_order_contract", "HOC", LINK, 130, "Hire Order Contract"), _col("customer", "Customer", LINK, 140, "Customer"),
		_col("job_type", "Job Type", width=150), _col("location", "Location", width=110), _col("revision_no", "Revision", INT, 80),
		_col("hoc_amendment", "Amendment", LINK, 140, "Hire Order Contract Amendment"), _col("original_qty", "Original Qty", FLOAT, 90), _col("contract_qty", "Revised Qty", FLOAT, 90),
		_col("previous_qty", "Previous", FLOAT, 80), _col("current_qty", "Current", FLOAT, 80), _col("total_qty", "Total", FLOAT, 80), _col("outstanding_qty", "Outstanding", FLOAT, 90),
		_col("erection_date", "Erection", DATE, 100), _col("dismantle_date", "Dismantle", DATE, 100), _col("contract_rate", "Rate", CURRENCY, 90),
		_col("status", "Status", width=100), _col("total_billed_amount", "Billed", CURRENCY, 100),
		_col("lpo", "Customer Reference / LPO", width=140), _col("lpo_date", "LPO Date", DATE, 100)]
	return cols, rows


def amended_job_lines(f):
	cond, v = _where(f, {**HOC_SPEC, "hoc_amendment": ("a.name", "="), "job_type": ("l.job_type", "="), "location": ("l.location", "="),
		"from_date": ("l.effective_date", ">="), "to_date": ("l.effective_date", "<=")}, ["a.docstatus < 2"])
	rows = frappe.db.sql(f"""select a.hire_order_contract, a.name as amendment, a.status as amendment_status, l.revision_no, l.action, l.job_type_name as job_type, l.location,
			l.qty_before, l.qty, l.reported_qty, l.rate_before, l.contract_rate, l.included_days_before, l.included_days, l.excess_rate_before, l.excess_rate,
			l.additional_charges, l.amount_before, l.amount, l.effective_date,
			ifnull(nullif(a.customer_reference, ''), h.customer_reference) as lpo, if(ifnull(a.customer_reference, '') != '', a.amended_lpo_date, h.customer_reference_date) as lpo_date
		from `tabHOC Amendment Job Line` l inner join `tabHire Order Contract Amendment` a on a.name = l.parent
		inner join `tabHire Order Contract` h on h.name = a.hire_order_contract where {cond} order by a.hire_order_contract, l.revision_no, l.idx""", v, as_dict=True)
	cols = [_col("hire_order_contract", "HOC", LINK, 130, "Hire Order Contract"), _col("amendment", "Amendment", LINK, 140, "Hire Order Contract Amendment"),
		_col("amendment_status", "Status", width=100), _col("revision_no", "Revision", INT, 80), _col("action", "Action", width=70), _col("job_type", "Job Type", width=150),
		_col("location", "Location", width=110), _col("qty_before", "Qty Before", FLOAT, 90), _col("qty", "Qty After", FLOAT, 90), _col("reported_qty", "Reported", FLOAT, 80),
		_col("rate_before", "Rate Before", CURRENCY, 100), _col("contract_rate", "Rate After", CURRENCY, 100), _col("included_days_before", "Days Before", INT, 90),
		_col("included_days", "Days After", INT, 90), _col("excess_rate_before", "Excess Before", CURRENCY, 100), _col("excess_rate", "Excess After", CURRENCY, 100),
		_col("additional_charges", "One-time Charge", CURRENCY, 110), _col("amount_before", "Value Before", CURRENCY, 110), _col("amount", "Value After", CURRENCY, 110),
		_col("effective_date", "Effective", DATE, 100),
		_col("lpo", "Customer Reference / LPO", width=140), _col("lpo_date", "LPO Date", DATE, 100)]
	return cols, rows


SCHEDULE_SPEC = {"company": ("s.company", "="), "customer": ("s.customer", "="), "project": ("h.project", "="), "hire_order_contract": ("s.hire_order_contract", "="),
	"hoc_amendment": ("s.hoc_amendment", "="), "job_type": ("s.job_type", "="), "billing_status": ("s.status", "="), "from_date": ("s.period_from", ">="), "to_date": ("s.period_to", "<=")}
SCHEDULE_FROM = """from `tabJCR Billing Schedule` s left join `tabHire Order Contract` h on h.name = s.hire_order_contract
	left join `tabJob Completion Report Line` l on l.name = s.jcr_line
	left join `tabHire Order Contract Amendment` am on am.name = s.hoc_amendment"""
LPO_SQL = """ifnull(nullif(am.customer_reference, ''), h.customer_reference) as lpo,
	if(ifnull(am.customer_reference, '') != '', am.amended_lpo_date, h.customer_reference_date) as lpo_date"""
LPO_COLS = [_col("lpo", "Customer Reference / LPO", width=140), _col("lpo_date", "LPO Date", DATE, 100)]


def _schedule_where(f, base=None):
	cond, v = _where(f, SCHEDULE_SPEC, base)
	if f.get("location"):
		cond += " and l.location = %(location)s"
		v["location"] = f.location
	return cond, v


def pending_billing(f):
	cond, v = _schedule_where(f, ["s.status = 'Pending'"])
	rows = frappe.db.sql(f"""select s.name as schedule, s.jcr, s.hire_order_contract, s.customer, h.project, s.job_type, l.location, s.hoc_amendment, s.revision_no, s.billing_type,
			s.period_from, s.period_to, s.days, s.job_qty, s.billing_rate, s.amount, s.additional_charges, {LPO_SQL}
		{SCHEDULE_FROM} where {cond} order by s.period_from, s.name""", v, as_dict=True)
	cols = [_col("schedule", "Billing Schedule", LINK, 130, "JCR Billing Schedule"), _col("jcr", "JCR", LINK, 130, "Job Completion Report"),
		_col("hire_order_contract", "HOC", LINK, 130, "Hire Order Contract"), _col("customer", "Customer", LINK, 140, "Customer"), _col("job_type", "Job Type", LINK, 140, "Job Type"),
		_col("location", "Location", width=100), _col("hoc_amendment", "Amendment", LINK, 140, "Hire Order Contract Amendment"), _col("revision_no", "Revision", INT, 80),
		_col("billing_type", "Type", width=90), _col("period_from", "From", DATE, 95), _col("period_to", "To", DATE, 95), _col("days", "Days", INT, 60),
		_col("job_qty", "Jobs", FLOAT, 70), _col("billing_rate", "Rate", CURRENCY, 90), _col("additional_charges", "One-time", CURRENCY, 90), _col("amount", "Amount", CURRENCY, 110)] + LPO_COLS
	return cols, rows


def _summary(f, group_sql, label_col):
	cond, v = _schedule_where(f)
	rows = frappe.db.sql(f"""select {group_sql} as grp, s.customer, count(*) as periods,
			sum(if(s.status = 'Invoiced', s.amount, 0)) as billed, sum(if(s.status = 'Pending', s.amount, 0)) as pending,
			sum(s.additional_charges) as additional, sum(s.tax_amount) as tax, sum(s.total_amount) as total, max(ifnull(nullif(am.customer_reference, ''), h.customer_reference)) as lpo,
			max(if(ifnull(am.customer_reference, '') != '', am.amended_lpo_date, h.customer_reference_date)) as lpo_date
		{SCHEDULE_FROM} where {cond} group by {group_sql}, s.customer order by {group_sql}""", v, as_dict=True)
	for r in rows:
		r.update({label_col: r.grp})
	return rows


def hoc_billing_summary(f):
	rows = _summary(f, "s.hire_order_contract", "hire_order_contract")
	cols = [_col("hire_order_contract", "HOC", LINK, 140, "Hire Order Contract"), _col("customer", "Customer", LINK, 160, "Customer"), _col("periods", "Periods", INT, 80),
		_col("billed", "Billed", CURRENCY, 120), _col("pending", "Pending", CURRENCY, 120), _col("additional", "One-time Charges", CURRENCY, 120),
		_col("tax", "Tax", CURRENCY, 100), _col("total", "Total", CURRENCY, 120)] + LPO_COLS
	return cols, rows


def amendment_billing_summary(f):
	rows = _summary(f, "concat(s.hire_order_contract, '|', ifnull(s.hoc_amendment, ''), '|', s.revision_no)", "grp_key")
	for r in rows:
		hoc, amd, revision = (r.grp.split("|") + ["", ""])[:3]
		r.update(hire_order_contract=hoc, hoc_amendment=amd or None, revision_no=int(revision or 0))
	cols = [_col("hire_order_contract", "HOC", LINK, 140, "Hire Order Contract"), _col("hoc_amendment", "Amendment (blank = original)", LINK, 170, "Hire Order Contract Amendment"),
		_col("revision_no", "Revision", INT, 80), _col("customer", "Customer", LINK, 150, "Customer"), _col("periods", "Periods", INT, 80), _col("billed", "Billed", CURRENCY, 120),
		_col("pending", "Pending", CURRENCY, 120), _col("additional", "One-time Charges", CURRENCY, 120), _col("tax", "Tax", CURRENCY, 100), _col("total", "Total", CURRENCY, 120)] + LPO_COLS
	return cols, rows


def unbilled_hire_charges(f):
	"""Charges already due (period ended on or before the date) and not invoiced."""
	f = frappe._dict(f)
	f["to_date"] = f.get("to_date") or nowdate()
	cond, v = _schedule_where(f, ["s.status = 'Pending'"])
	rows = frappe.db.sql(f"""select s.customer, s.hire_order_contract, h.project, count(*) as periods, min(s.period_from) as oldest, sum(s.amount) as amount,
			sum(s.additional_charges) as additional, max(datediff(%(today)s, s.period_to)) as days_overdue,
			max(ifnull(nullif(am.customer_reference, ''), h.customer_reference)) as lpo
		{SCHEDULE_FROM} where {cond} group by s.customer, s.hire_order_contract, h.project order by amount desc""", {**v, "today": nowdate()}, as_dict=True)
	cols = [_col("customer", "Customer", LINK, 160, "Customer"), _col("hire_order_contract", "HOC", LINK, 140, "Hire Order Contract"), _col("project", "Project", LINK, 110, "Project"),
		_col("periods", "Unbilled Periods", INT, 100), _col("oldest", "Oldest Period From", DATE, 120), _col("days_overdue", "Days Since Latest Due", INT, 130),
		_col("additional", "One-time Charges", CURRENCY, 120), _col("amount", "Unbilled Amount", CURRENCY, 130), _col("lpo", "Customer Reference / LPO", width=140)]
	return cols, rows


def invoice_traceability(f):
	cond, v = _where(f, {"company": ("si.company", "="), "customer": ("si.customer", "="), "project": ("si.project", "="), "hire_order_contract": ("si.nxg_hoc", "="),
		"hoc_amendment": ("si.nxg_hoc_amendment", "="), "from_date": ("si.posting_date", ">="), "to_date": ("si.posting_date", "<=")}, ["si.docstatus < 2", "ifnull(si.nxg_hoc, '') != ''"])
	if f.get("billing_status"):  # Draft / Submitted
		cond += " and si.docstatus = %(docstatus)s"
		v["docstatus"] = 0 if f.billing_status == "Draft" else 1
	rows = frappe.db.sql(f"""select si.name as sales_invoice, si.posting_date, si.customer, si.project, si.docstatus, si.nxg_hoc as hire_order_contract,
			si.nxg_hoc_amendment as hoc_amendment, si.nxg_revision_no as revision_no, si.nxg_hoc_job_line as job_line, si.nxg_jcr as jcr,
			(select group_concat(s.name) from `tabJCR Billing Schedule` s where s.sales_invoice = si.name) as schedules,
			si.po_no as lpo, si.po_date as lpo_date, si.net_total, si.total_taxes_and_charges as tax, si.grand_total, si.outstanding_amount
		from `tabSales Invoice` si where {cond} order by si.posting_date desc, si.name desc""", v, as_dict=True)
	for r in rows:
		r["state"] = "Draft" if r.docstatus == 0 else "Submitted"
	cols = [_col("sales_invoice", "Sales Invoice", LINK, 140, "Sales Invoice"), _col("posting_date", "Date", DATE, 95), _col("state", "State", width=80),
		_col("customer", "Customer", LINK, 150, "Customer"), _col("hire_order_contract", "HOC", LINK, 130, "Hire Order Contract"),
		_col("hoc_amendment", "Amendment", LINK, 140, "Hire Order Contract Amendment"), _col("revision_no", "Revision", INT, 80), _col("jcr", "JCR", LINK, 130, "Job Completion Report"),
		_col("schedules", "Billing Schedules", width=200), _col("lpo", "Customer Reference / LPO", width=140), _col("lpo_date", "LPO Date", DATE, 100), _col("net_total", "Net", CURRENCY, 110), _col("tax", "Tax", CURRENCY, 100), _col("grand_total", "Total", CURRENCY, 110),
		_col("outstanding_amount", "Outstanding", CURRENCY, 110)]
	return cols, rows


REPORT_FUNCTIONS = {
	"HOC Amendment Register": ("Hire Order Contract Amendment", amendment_register),
	"HOC Revision Comparison": ("Hire Order Contract", revision_comparison),
	"Job-wise Completion Report": ("Job Completion Report", jobwise_completion),
	"Amended Job Line Register": ("Hire Order Contract Amendment", amended_job_lines),
	"JCR Pending Billing Report": ("JCR Billing Schedule", pending_billing),
	"HOC-wise Billing Summary": ("JCR Billing Schedule", hoc_billing_summary),
	"Amendment-wise Billing Summary": ("JCR Billing Schedule", amendment_billing_summary),
	"Unbilled Hire Charges Report": ("JCR Billing Schedule", unbilled_hire_charges),
	"Sales Invoice Traceability Report": ("Sales Invoice", invoice_traceability),
}


def run(report_name, filters=None):
	return REPORT_FUNCTIONS[report_name][1](frappe._dict(filters or {}))

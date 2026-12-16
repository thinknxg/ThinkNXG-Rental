"""Revisions of a Hire Order Contract's job lines.

The submitted Hire Order Contract is never edited. Its job lines are revision 0. An approved Hire Order Contract Amendment
adds revisions: each line of the amendment is ADD (a new job line), MODIFY (new quantity, period, rates or billing basis for
an existing line) or CANCEL (no new jobs on the line). resolve() answers "what are the terms of each job line on this date":
the original values with every approved amendment whose effective date is on or before that date applied in order.

A job line is identified by its key: the Hire Order Contract Item name for the original lines, the name of the amendment line
that added it for the others. The key is what a Job Completion Report line keeps in contract_item, so quantities reported,
returned and balanced per line work the same for original and added lines. Nothing here touches a JCR, a billing schedule
or a Sales Invoice, and nothing creates stock or ledger entries."""
import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

LIVE = ("Approved", "Effective", "Superseded")  # a submitted amendment whose revisions can be used
EPS = 1e-6


def contract_amount(line):
	"""Contract value of a line as the contract itself works it: jobs x rotations x rate."""
	return flt(line.qty) * max(cint(line.get("nxg_duration")), 1) * flt(line.contract_rate)


def _original(hoc, d):
	return frappe._dict(
		name=d.name, key=d.name, hoc_item=d.name, description=d.get("description"), job_type=d.job_type, job_type_name=d.job_type_name, location=d.location, qty=flt(d.qty),
		nxg_duration=max(cint(d.nxg_duration), 1), included_days=cint(d.included_days), contract_rate=flt(d.contract_rate),
		excess_rate_basis=d.excess_rate_basis, excess_rate=flt(d.excess_rate), contract_charge_billing=hoc.contract_charge_billing,
		additional_charges=0, revision_no=0, amendment=None, amendment_line=None, cancelled=0, effective_date=None, original_qty=flt(d.qty),
	)


def amendment_lines(hire_order_contract, as_of=None, exclude=None, statuses=LIVE, upto_revision=None):
	"""Submitted amendment lines of a contract in the order they apply (effective date, then revision number)."""
	cond, vals = ["a.hire_order_contract = %(hoc)s", "a.docstatus = 1", "a.status in %(statuses)s"], {"hoc": hire_order_contract, "statuses": tuple(statuses)}
	if as_of:
		cond.append("a.effective_date <= %(as_of)s")
		vals["as_of"] = getdate(as_of)
	if exclude:
		cond.append("a.name != %(exclude)s")
		vals["exclude"] = exclude
	if upto_revision is not None:
		cond.append("a.revision_no <= %(rev)s")
		vals["rev"] = cint(upto_revision)
	return frappe.db.sql(
		f"""select l.name, l.parent, l.idx, l.action, l.contract_line, l.hoc_item, l.revision_no, l.job_type, l.job_type_name, l.location, l.qty,
			l.rotations, l.included_days, l.contract_rate, l.excess_rate_basis, l.excess_rate, l.contract_charge_billing, l.additional_charges,
			a.effective_date, a.revision_no as amendment_revision, a.status as amendment_status
		from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
		where {' and '.join(cond)} order by a.effective_date, a.revision_no, l.idx""", vals, as_dict=True)


def _apply(lines, r):
	key = r.contract_line
	if r.action == "ADD":
		lines[key] = frappe._dict(
			name=key, key=key, hoc_item=None, description=None, job_type=r.job_type, job_type_name=r.job_type_name, location=r.location, qty=flt(r.qty),
			nxg_duration=max(cint(r.rotations), 1), included_days=cint(r.included_days), contract_rate=flt(r.contract_rate),
			excess_rate_basis=r.excess_rate_basis, excess_rate=flt(r.excess_rate), contract_charge_billing=r.contract_charge_billing or lines.get("_default"),
			additional_charges=flt(r.additional_charges), revision_no=cint(r.revision_no), amendment=r.parent, amendment_line=r.name, cancelled=0,
			effective_date=r.effective_date, original_qty=flt(r.qty))
		return
	cur = lines.get(key)
	if not cur:
		return
	new = frappe._dict(cur)
	new.update(revision_no=cint(r.revision_no), amendment=r.parent, amendment_line=r.name, effective_date=r.effective_date, additional_charges=0)
	if r.action == "CANCEL":
		new.cancelled = 1
	else:
		new.update(qty=flt(r.qty), included_days=cint(r.included_days), contract_rate=flt(r.contract_rate), excess_rate_basis=r.excess_rate_basis,
			excess_rate=flt(r.excess_rate), additional_charges=flt(r.additional_charges))
		if cint(r.rotations):
			new.nxg_duration = max(cint(r.rotations), 1)
		if r.contract_charge_billing:
			new.contract_charge_billing = r.contract_charge_billing
	lines[key] = new


def resolve(hoc, as_of=None, exclude=None, upto_revision=None):
	"""{line key: terms} of a submitted Hire Order Contract on a date (today when none is given): original lines first, then
	added lines. Cancelled lines stay in the result with cancelled = 1."""
	if isinstance(hoc, str):
		hoc = frappe.get_doc("Hire Order Contract", hoc)
	lines = {d.name: _original(hoc, d) for d in hoc.items}
	lines["_default"] = hoc.contract_charge_billing
	for r in amendment_lines(hoc.name, as_of=as_of or nowdate(), exclude=exclude, upto_revision=upto_revision):
		_apply(lines, r)
	lines.pop("_default")
	return lines


def history_of(hoc_name, key):
	"""Every revision of a line, oldest first: [(revision no, amendment, amendment line)]."""
	return [(cint(r.revision_no), r.parent, r.name) for r in amendment_lines(hoc_name) if r.contract_line == key]


def amendments_of(hoc_name, statuses=LIVE):
	return frappe.get_all("Hire Order Contract Amendment", filters={"hire_order_contract": hoc_name, "docstatus": 1, "status": ["in", list(statuses)]},
		pluck="name", order_by="revision_no asc")


def refresh_status(hoc_name):
	"""Approved becomes Effective once its date is reached; an amendment whose every line has been replaced by a later effective
	revision is Superseded. Only the status moves; no document that was made from a revision is touched."""
	today = getdate(nowdate())
	rows = frappe.get_all("Hire Order Contract Amendment", filters={"hire_order_contract": hoc_name, "docstatus": 1, "status": ["in", list(LIVE)]},
		fields=["name", "effective_date", "status", "revision_no"], order_by="effective_date asc, revision_no asc")
	lines = amendment_lines(hoc_name)
	for a in rows:
		if getdate(a.effective_date) > today:
			status = "Approved"
		else:
			mine = [l for l in lines if l.parent == a.name]
			replaced = bool(mine) and all(
				any(o.contract_line == l.contract_line and o.parent != a.name and getdate(o.effective_date) <= today
					and (getdate(o.effective_date), cint(o.amendment_revision)) > (getdate(a.effective_date), cint(a.revision_no)) for o in lines)
				for l in mine)
			status = "Superseded" if replaced else "Effective"
		if status != a.status:
			frappe.db.set_value("Hire Order Contract Amendment", a.name, "status", status, update_modified=False)
			frappe.db.sql("update `tabHOC Amendment Job Line` set line_status = %s where parent = %s", (status, a.name))


def run_daily():
	"""Scheduler: bring every contract's amendment statuses up to date."""
	for hoc in frappe.get_all("Hire Order Contract Amendment", filters={"docstatus": 1, "status": ["in", list(LIVE)]}, pluck="hire_order_contract", distinct=True):
		try:
			refresh_status(hoc)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"HOC amendment status failed for {hoc}", message=frappe.get_traceback())


# ---------------------------------------------------------------------------------------------- for the forms
@frappe.whitelist()
def get_current_lines(hire_order_contract: str, as_of: str | None = None):
	"""The approved terms of every job line on a date, with the quantity reported so far."""
	frappe.has_permission("Hire Order Contract", "read", throw=True)
	from thinknxg_rental.thinknxg_rental.doctype.job_completion_report.job_completion_report import get_reported_qty_by_line

	hoc = frappe.get_doc("Hire Order Contract", hire_order_contract)
	if hoc.docstatus != 1:
		frappe.throw(_("Hire Order Contract {0} is not submitted").format(hoc.name))
	reported = get_reported_qty_by_line(hoc.name)
	out = []
	for line in resolve(hoc, as_of).values():
		out.append({**line, "reported_qty": flt(reported.get(line.key)), "amount": contract_amount(line)})
	return out


@frappe.whitelist()
def get_history(hire_order_contract: str):
	"""Original contract lines and every amendment of the contract, newest last."""
	frappe.has_permission("Hire Order Contract", "read", throw=True)
	rows = frappe.get_all("Hire Order Contract Amendment", filters={"hire_order_contract": hire_order_contract, "docstatus": ["<", 2]},
		fields=["name", "revision_no", "amendment_type", "amendment_date", "effective_date", "status", "amendment_reason", "approved_by", "approval_date",
			"original_amount", "revised_amount", "difference"], order_by="creation asc")
	for r in rows:
		r["lines"] = frappe.get_all("HOC Amendment Job Line", filters={"parent": r.name}, fields=["action", "contract_line", "job_type_name", "location", "qty_before", "qty", "rate_before",
			"contract_rate", "included_days_before", "included_days", "revision_no"], order_by="idx")
	return rows


COMPARED = ("qty", "included_days", "contract_rate", "excess_rate_basis", "excess_rate", "contract_charge_billing", "nxg_duration")


@frappe.whitelist()
def compare_revisions(hire_order_contract: str, revision_a: int = 0, revision_b: int | None = None):
	"""Line by line differences between two revisions of the contract (0 = the original contract; none = the latest)."""
	frappe.has_permission("Hire Order Contract", "read", throw=True)
	hoc = frappe.get_doc("Hire Order Contract", hire_order_contract)
	latest = max([cint(r.amendment_revision) for r in amendment_lines(hoc.name)] or [0])
	revision_b = latest if revision_b in (None, "") else cint(revision_b)
	a = _by_revision(hoc, cint(revision_a))
	b = _by_revision(hoc, revision_b)
	rows = []
	for key in dict.fromkeys(list(a) + list(b)):
		x, y = a.get(key), b.get(key)
		changed = [f for f in COMPARED if (x or {}).get(f) != (y or {}).get(f)] if x and y else ["added" if y else "removed"]
		if x and y and y.cancelled != x.cancelled:
			changed.append("cancelled")
		rows.append({"key": key, "job_type_name": (y or x).job_type_name, "location": (y or x).location, "a": x, "b": y, "changed": changed,
			"amount_a": contract_amount(x) if x else 0, "amount_b": contract_amount(y) if y and not y.cancelled else 0})
	return {"revision_a": cint(revision_a), "revision_b": revision_b, "rows": rows}


def _by_revision(hoc, revision):
	"""Lines after the amendments up to a revision number, whatever their dates."""
	lines = {d.name: _original(hoc, d) for d in hoc.items}
	lines["_default"] = hoc.contract_charge_billing
	for r in amendment_lines(hoc.name, upto_revision=revision):
		_apply(lines, r)
	lines.pop("_default")
	return lines

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate, nowdate

from thinknxg_rental.services import hoc_revisions as rev

EPS = 1e-6
MANAGERS = ("Rental Manager", "System Manager")


class HireOrderContractAmendment(Document):
	"""A commercial amendment of a submitted Hire Order Contract, kept as revisions. The contract and every Job Completion Report,
	billing schedule and Sales Invoice made so far stay exactly as they are; approved lines apply to erections from the effective date.

	Draft -> Pending Approval -> Approved (submit) -> Effective (from the effective date) -> Superseded (every line replaced later).
	Rejected and Cancelled end it. Physical material is never moved here: use the usual reservation, delivery and off-hire documents."""

	def validate(self):
		self.protect_status()
		hoc = self.load_contract()
		self.check_dates(hoc)
		self.prepare_lines(hoc)
		self.check_conflicts(hoc)

	# ------------------------------------------------------------------ rules
	def protect_status(self):
		if self.is_new():
			self.status = "Draft"
			self.prepared_by = self.prepared_by or frappe.session.user
		elif self.docstatus == 0 and not self.flags.workflow_move:
			self.status = frappe.db.get_value(self.doctype, self.name, "status") or "Draft"
			if self.status in ("Pending Approval", "Rejected"):
				frappe.throw(_("A {0} amendment cannot be changed. Recall it, or make a new amendment").format(_(self.status)))

	def load_contract(self):
		hoc = frappe.get_doc("Hire Order Contract", self.hire_order_contract)
		if hoc.docstatus != 1 or hoc.status == "Cancelled":
			frappe.throw(_("Only a submitted Hire Order Contract can be amended. {0} is not").format(hoc.name))
		self.customer, self.customer_name, self.company = hoc.customer, hoc.customer_name, hoc.company
		# site, project and LPO start from the contract; the amendment may carry changed ones
		self.project = self.project or hoc.project
		self.rental_site = self.rental_site or hoc.rental_site
		self.customer_reference = self.customer_reference or hoc.customer_reference
		return hoc

	def check_dates(self, hoc):
		floor = getdate(hoc.order_date) if hoc.order_date else None
		if floor and getdate(self.effective_date) < floor:
			frappe.throw(_("Effective Date cannot be before the contract date {0}").format(frappe.format(floor, {"fieldtype": "Date"})))
		if getdate(self.amendment_date) > getdate(nowdate()) and self.docstatus == 0:
			frappe.throw(_("Amendment Date cannot be in the future"))

	def prepare_lines(self, hoc):
		"""Fill what the amendment changes from the terms in force on its effective date, and check every line."""
		if not self.job_lines:
			frappe.throw(_("Add at least one job line to amend"))
		from thinknxg_rental.thinknxg_rental.doctype.job_completion_report.job_completion_report import get_reported_qty_by_line

		before = rev.resolve(hoc, self.effective_date, exclude=self.name)
		reported = get_reported_qty_by_line(hoc.name)
		after = {k: frappe._dict(v) for k, v in before.items()}
		seen = set()
		for r in self.job_lines:
			r.effective_date = self.effective_date
			r.line_status = self.status
			if r.action == "ADD":
				self.prepare_added(hoc, r)
				r.hoc_item = r.previous_line = None
				r.revision_no = 1
				r.qty_before = r.rate_before = r.excess_rate_before = r.amount_before = r.reported_qty = 0
				r.included_days_before = 0
				r.amount = flt(r.qty) * max(cint(r.rotations), 1) * flt(r.contract_rate)
				continue
			key = r.contract_line
			if not key:
				frappe.throw(_("Row {0}: choose the contract job line to {1}").format(r.idx, _(r.action).lower()))
			cur = before.get(key)
			if not cur:
				frappe.throw(_("Row {0}: that job line is not part of the contract on {1}").format(r.idx, frappe.format(self.effective_date, {"fieldtype": "Date"})))
			if cur.cancelled:
				frappe.throw(_("Row {0}: {1} was cancelled by an earlier amendment").format(r.idx, cur.job_type_name or cur.job_type))
			if key in seen:
				frappe.throw(_("Row {0}: {1} is amended twice in this amendment").format(r.idx, cur.job_type_name or cur.job_type))
			seen.add(key)
			r.hoc_item, r.previous_line, r.revision_no = cur.hoc_item, cur.amendment_line or cur.hoc_item, cur.revision_no + 1
			r.job_type, r.job_type_name = cur.job_type, cur.job_type_name
			r.qty_before, r.included_days_before, r.rate_before, r.excess_rate_before = cur.qty, cur.included_days, cur.contract_rate, cur.excess_rate
			r.amount_before = rev.contract_amount(cur)
			r.reported_qty = flt(reported.get(key))
			if r.action == "CANCEL":
				r.update({"location": cur.location, "qty": cur.qty, "rotations": cur.nxg_duration, "included_days": cur.included_days, "contract_rate": cur.contract_rate,
					"excess_rate_basis": cur.excess_rate_basis, "excess_rate": cur.excess_rate, "additional_charges": 0})
				r.amount = r.reported_qty * flt(cur.contract_rate)  # the jobs already on site stay committed
				after[key] = frappe._dict(cur, cancelled=1, qty=r.reported_qty, nxg_duration=1)
				continue
			for field, own in (("qty", cur.qty), ("included_days", cur.included_days), ("contract_rate", cur.contract_rate), ("excess_rate", cur.excess_rate),
					("excess_rate_basis", cur.excess_rate_basis), ("rotations", cur.nxg_duration), ("location", cur.location)):
				if r.get(field) is None:
					r.set(field, own)
			self.check_terms(r)
			total_cap = flt(r.qty) * max(cint(r.rotations), 1)
			if r.reported_qty > total_cap + EPS:
				frappe.throw(_("Row {0}: {1} jobs are already on Job Completion Reports; the quantity cannot be reduced below that").format(r.idx, f"{r.reported_qty:g}"),
					title=_("Quantity below the work reported"))
			r.amount = flt(r.qty) * max(cint(r.rotations), 1) * flt(r.contract_rate)
			after[key] = frappe._dict(cur, qty=flt(r.qty), nxg_duration=max(cint(r.rotations), 1), contract_rate=flt(r.contract_rate))
		self.original_amount = sum(rev.contract_amount(v) for v in before.values() if not v.cancelled)
		self.revised_amount = sum(rev.contract_amount(v) for v in after.values() if not v.get("cancelled"))
		self.revised_amount += sum(flt(r.amount) for r in self.job_lines if r.action in ("CANCEL", "ADD"))
		self.difference = flt(self.revised_amount) - flt(self.original_amount)

	def prepare_added(self, hoc, r):
		if not r.job_type or not frappe.db.exists("Job Type", {"name": r.job_type, "disabled": 0}):
			frappe.throw(_("Row {0}: {1} is not an active Job Type").format(r.idx, frappe.bold(r.job_type or "")))
		r.job_type_name = frappe.db.get_value("Item", r.job_type, "item_name") or r.job_type
		r.rotations = max(cint(r.rotations), 1)
		if flt(r.qty) <= 0:
			frappe.throw(_("Row {0}: Revised Qty must be greater than zero").format(r.idx))
		self.check_terms(r)

	def check_terms(self, r):
		if cint(r.included_days) < 1:
			frappe.throw(_("Row {0}: Contract Days must be at least 1").format(r.idx))
		if flt(r.qty) <= 0:
			frappe.throw(_("Row {0}: Revised Qty must be greater than zero. Use Cancel to stop a job line").format(r.idx))
		for field, label in (("contract_rate", "Revised Rate"), ("excess_rate", "Excess Rate"), ("additional_charges", "Additional Charges")):
			if flt(r.get(field)) < 0:
				frappe.throw(_("Row {0}: {1} cannot be negative").format(r.idx, _(label)))

	def check_conflicts(self, hoc):
		"""A line cannot be revised on or before the date of a revision that is already approved, nor by two amendments waiting for approval."""
		keys = [r.contract_line for r in self.job_lines if r.action != "ADD" and r.contract_line]
		if not keys:
			return
		for x in rev.amendment_lines(hoc.name, exclude=self.name):
			if x.contract_line in keys and getdate(x.effective_date) >= getdate(self.effective_date):
				frappe.throw(_("{0} already revises this job line from {1}. The Effective Date must be later than that").format(
					x.parent, frappe.format(x.effective_date, {"fieldtype": "Date"})), title=_("Conflicting revision"))
		if self.status == "Pending Approval" or self.flags.approving:
			for x in frappe.db.sql("""select l.parent, l.contract_line from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
				where a.hire_order_contract = %s and a.docstatus = 0 and a.status = 'Pending Approval' and a.name != %s and l.contract_line in %s""",
					(hoc.name, self.name or "", tuple(keys)), as_dict=True):
				frappe.throw(_("{0} is also waiting for approval and revises the same job line. Settle it first").format(x.parent), title=_("Conflicting revision"))

	# ------------------------------------------------------------------ lifecycle
	def before_submit(self):
		frappe.only_for(MANAGERS)
		if self.status != "Pending Approval":
			frappe.throw(_("Send the amendment for approval first"))
		self.flags.approving = True
		# numbered in the order approved: the revision sequence of this contract
		last = frappe.db.sql("select max(revision_no) from `tabHire Order Contract Amendment` where hire_order_contract = %s and docstatus > 0 and name != %s",
			(self.hire_order_contract, self.name))[0][0]
		self.revision_no = cint(last) + 1
		self.previous_revision = frappe.db.get_value("Hire Order Contract Amendment", {"hire_order_contract": self.hire_order_contract, "docstatus": 1},
			"name", order_by="revision_no desc")
		for r in self.job_lines:
			if r.action == "ADD":
				r.contract_line = r.name  # an added line is known from now on by its own name
		hoc = self.load_contract()
		self.check_conflicts(hoc)

	def on_submit(self):
		today = getdate(nowdate())
		status = "Effective" if getdate(self.effective_date) <= today else "Approved"
		self.db_set({"status": status, "approved_by": frappe.session.user, "approval_date": today})
		frappe.db.sql("update `tabHOC Amendment Job Line` set line_status = %s where parent = %s", (status, self.name))
		self.status = status
		rev.refresh_status(self.hire_order_contract)

	def before_cancel(self):
		frappe.only_for(MANAGERS)
		if not (self.cancellation_reason or "").strip():
			frappe.throw(_("Use Cancel Amendment on the form and give the reason"))
		used = frappe.db.sql("""select distinct l.parent from `tabJob Completion Report Line` l join `tabJob Completion Report` j on j.name = l.parent
			where l.hoc_amendment = %s and j.docstatus = 1""", self.name, pluck="parent")
		if used:
			frappe.throw(_("Job Completion Reports were made from this amendment ({0}). Cancel them first").format(", ".join(used)))
		later = frappe.db.sql("""select distinct l.parent from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
			where a.docstatus = 1 and a.name != %s and a.hire_order_contract = %s and l.previous_line in (select name from `tabHOC Amendment Job Line` where parent = %s)""",
			(self.name, self.hire_order_contract, self.name), pluck="parent")
		if later:
			frappe.throw(_("{0} revises lines of this amendment. Cancel it first").format(", ".join(later)))

	def on_cancel(self):
		self.db_set("status", "Cancelled")
		frappe.db.sql("update `tabHOC Amendment Job Line` set line_status = 'Cancelled' where parent = %s", self.name)
		rev.refresh_status(self.hire_order_contract)


def _get(name):
	doc = frappe.get_doc("Hire Order Contract Amendment", name)
	doc.check_permission("read")
	return doc


@frappe.whitelist()
def submit_for_approval(name: str):
	doc = _get(name)
	doc.check_permission("write")
	if doc.docstatus != 0 or doc.status != "Draft":
		frappe.throw(_("Only a draft amendment can be sent for approval"))
	doc.flags.workflow_move = True
	doc.status = "Pending Approval"
	doc.save()
	return doc.status


@frappe.whitelist()
def recall(name: str):
	doc = _get(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only an amendment waiting for approval can be recalled"))
	if frappe.session.user not in (doc.prepared_by, "Administrator") and not set(MANAGERS) & set(frappe.get_roles()):
		frappe.throw(_("Only the preparer or a Rental Manager can recall it"))
	doc.flags.workflow_move = True
	doc.status = "Draft"
	doc.save()
	return doc.status


@frappe.whitelist()
def approve(name: str):
	frappe.only_for(MANAGERS)
	doc = _get(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only an amendment waiting for approval can be approved"))
	doc.flags.workflow_move = True
	doc.submit()
	return doc.status


@frappe.whitelist()
def reject(name: str, reason: str):
	frappe.only_for(MANAGERS)
	doc = _get(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only an amendment waiting for approval can be rejected"))
	if not (reason or "").strip():
		frappe.throw(_("Give the reason for rejecting the amendment"))
	doc.db_set({"status": "Rejected", "rejection_reason": reason})
	frappe.db.sql("update `tabHOC Amendment Job Line` set line_status = 'Rejected' where parent = %s", name)
	return "Rejected"


@frappe.whitelist()
def cancel_amendment(name: str, reason: str):
	frappe.only_for(MANAGERS)
	doc = _get(name)
	if doc.docstatus != 1:
		frappe.throw(_("Only an approved amendment can be cancelled"))
	if not (reason or "").strip():
		frappe.throw(_("Give the reason for cancelling the amendment"))
	doc.db_set("cancellation_reason", reason)
	doc.reload()
	doc.cancel()
	return "Cancelled"

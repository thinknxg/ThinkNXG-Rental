import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, getdate, nowdate

from thinknxg_rental.services import hoc_revisions as rev

EPS = 1e-6
APPROVERS = ("Rental Manager", "System Manager")


def _require_approver():
	if not set(frappe.get_roles()) & set(APPROVERS):
		frappe.throw(_("Only a Rental Manager can approve, reject or cancel a contract amendment"), frappe.PermissionError)


def _amount(qty, rotations, rate):
	return flt(qty) * max(cint(rotations), 1) * flt(rate)


class HireOrderContractAmendment(Document):
	"""A controlled change to a submitted Hire Order Contract. The contract's own job lines are never overwritten: every
	amended job line is the next revision of one contract line (or a new line), with the terms before and after, who
	approved it and from which date it applies. Only an approved amendment that has reached its effective date feeds new
	Job Completion Reports and billing (services/hoc_revisions.py). Draft -> Pending Approval -> Approved -> Effective,
	plus Rejected, Cancelled and Superseded (a later revision of every line took over)."""

	# ------------------------------------------------------------------ validation
	def validate(self):
		self.protect_status()
		hoc = frappe.get_doc("Hire Order Contract", self.hire_order_contract)
		if hoc.docstatus != 1:
			frappe.throw(_("Only a submitted Hire Order Contract can be amended. {0} is not submitted").format(hoc.name))
		if hoc.status == "Cancelled":
			frappe.throw(_("Hire Order Contract {0} is cancelled").format(hoc.name))
		self.company, self.customer, self.project = hoc.company, hoc.customer, hoc.project
		self.customer_name = hoc.customer_name
		if self.is_new():
			self.prepared_by = frappe.session.user
		if hoc.order_date and getdate(self.effective_date) < getdate(hoc.order_date):
			frappe.throw(_("Effective Date cannot be before the contract date {0}").format(frappe.format(hoc.order_date, {"fieldtype": "Date"})))
		if not self.lines:
			frappe.throw(_("Add at least one amended job line"))
		if self.docstatus == 0 or self.flags.approving:
			self.revision_no, self.previous_revision = self.next_revision()
		self.validate_lines(hoc)
		self.validate_type()
		if self.status == "Pending Approval" or self.flags.approving:
			self.validate_no_conflict()

	def protect_status(self):
		if self.is_new():
			self.status = "Draft"
		elif not self.flags.workflow_move:
			self.status = frappe.db.get_value(self.doctype, self.name, "status") or "Draft"
		if self.docstatus == 0 and self.status == "Rejected" and not self.flags.workflow_move:
			frappe.throw(_("A rejected amendment cannot be changed. Prepare a new one"))

	def next_revision(self):
		"""Revision number follows the order of approval: one above the latest approved amendment of this contract."""
		last = frappe.db.sql(
			"""select name, revision_no from `tabHire Order Contract Amendment` where hire_order_contract = %s and docstatus = 1 and name != %s
			and status in ('Approved', 'Effective', 'Superseded') order by revision_no desc limit 1""", (self.hire_order_contract, self.name or ""))
		return (cint(last[0][1]) + 1, last[0][0]) if last else (1, None)

	def validate_lines(self, hoc):
		items = {d.name: d for d in hoc.items}
		from thinknxg_rental.thinknxg_rental.doctype.job_completion_report.job_completion_report import get_reported_qty_by_line

		reported = get_reported_qty_by_line(hoc.name)
		seen = set()
		for r in self.lines:
			r.hire_order_contract, r.project = hoc.name, hoc.project
			r.effective_date, r.amendment_reason = self.effective_date, self.amendment_reason
			if r.amendment_action == "ADD":
				self.validate_added(r)
				continue
			if not r.hoc_line or r.hoc_line not in items:
				frappe.throw(_("Row {0}: select a job line of {1}").format(r.idx, hoc.name))
			if r.hoc_line in seen:
				frappe.throw(_("Row {0}: this job line is already amended in this amendment").format(r.idx))
			seen.add(r.hoc_line)
			item = items[r.hoc_line]
			now, last = rev.latest(item)
			if not now.available:
				frappe.throw(_("Row {0}: this job line is not part of the contract yet").format(r.idx))
			if now.cancelled:
				frappe.throw(_("Row {0}: this job line is cancelled by revision {1}").format(r.idx, now.revision_no))
			before = rev.latest_effective_date(item)
			if before and getdate(self.effective_date) <= before:
				frappe.throw(_("Row {0}: Effective Date must be after {1}, when the previous revision of this job line starts").format(r.idx, frappe.format(before, {"fieldtype": "Date"})))
			r.job_type, r.job_type_name, r.location = item.job_type, item.job_type_name, item.location
			r.previous_revision = last.name if last else None
			r.revision_no = cint(now.revision_no) + 1
			r.contract_qty, r.original_rotations, r.original_duration = flt(now.qty), max(cint(now.nxg_duration), 1), cint(now.included_days)
			r.original_rate, r.original_excess_rate = flt(now.contract_rate), flt(now.excess_rate)
			r.original_billing_basis, r.original_billing_frequency = now.excess_rate_basis, now.contract_charge_billing
			r.original_amount = _amount(r.contract_qty, r.original_rotations, r.original_rate)
			done = flt(reported.get(item.name))
			if r.amendment_action == "CANCEL":
				r.revised_qty, r.revised_rotations, r.revised_duration = r.contract_qty, r.original_rotations, r.original_duration
				r.revised_rate, r.revised_excess_rate = r.original_rate, r.original_excess_rate
				r.revised_billing_basis, r.revised_billing_frequency = r.original_billing_basis, r.original_billing_frequency
				r.revised_amount = _amount(done, 1, r.original_rate)  # only the jobs already reported keep their charge
				continue
			# anything left blank keeps its current term, so a row only needs the changed fields
			for new, old in (("revised_qty", r.contract_qty), ("revised_duration", r.original_duration), ("revised_rotations", r.original_rotations)):
				if not flt(r.get(new)):
					r.set(new, old)
			for new, old in (("revised_rate", r.original_rate), ("revised_excess_rate", r.original_excess_rate)):
				if r.get(new) is None:
					r.set(new, old)
			r.revised_billing_basis = r.revised_billing_basis or r.original_billing_basis
			r.revised_billing_frequency = r.revised_billing_frequency or r.original_billing_frequency
			self.check_terms(r)
			if all(flt(r.get(a)) == flt(r.get(b)) for a, b in (("revised_qty", "contract_qty"), ("revised_duration", "original_duration"),
					("revised_rotations", "original_rotations"), ("revised_rate", "original_rate"), ("revised_excess_rate", "original_excess_rate"))) \
					and r.revised_billing_basis == r.original_billing_basis and r.revised_billing_frequency == r.original_billing_frequency:
				frappe.throw(_("Row {0}: nothing is changed. Remove the row or change a term").format(r.idx))
			if flt(r.revised_qty) * cint(r.revised_rotations) + EPS < done:
				frappe.throw(_("Row {0}: {1} jobs are already reported, more than the revised {2} jobs x {3} rotations")
					.format(r.idx, f"{done:g}", f"{flt(r.revised_qty):g}", cint(r.revised_rotations)))
			r.revised_amount = _amount(r.revised_qty, r.revised_rotations, r.revised_rate)
		self.original_value = sum(flt(r.original_amount) for r in self.lines)
		self.revised_value = sum(flt(r.revised_amount) for r in self.lines)
		self.value_change = self.revised_value - self.original_value

	def check_terms(self, r):
		if flt(r.revised_qty) <= 0:
			frappe.throw(_("Row {0}: Revised Quantity must be greater than zero").format(r.idx))
		if cint(r.revised_duration) < 1:
			frappe.throw(_("Row {0}: Revised Contract Days must be at least 1").format(r.idx))
		if cint(r.revised_rotations) < 1:
			frappe.throw(_("Row {0}: Revised Rotations must be at least 1").format(r.idx))
		if flt(r.revised_rate) < 0 or flt(r.revised_excess_rate) < 0:
			frappe.throw(_("Row {0}: charges cannot be negative").format(r.idx))

	def validate_added(self, r):
		if r.get("hoc_line") and self.docstatus == 0:
			r.hoc_line = None  # created when the amendment takes effect
		if not r.job_type or not frappe.db.exists("Job Type", {"name": r.job_type, "disabled": 0}):
			frappe.throw(_("Row {0}: {1} is not an active Job Type").format(r.idx, frappe.bold(r.job_type or "")))
		r.job_type_name = frappe.db.get_value("Item", r.job_type, "item_name") or r.job_type
		r.revised_rotations = cint(r.revised_rotations) or 1
		r.revised_billing_basis = r.revised_billing_basis or "Daily"
		r.revised_billing_frequency = r.revised_billing_frequency or frappe.db.get_value("Hire Order Contract", self.hire_order_contract, "contract_charge_billing") or "On Erection"
		if r.revised_rate is None:
			r.revised_rate = 0
		self.check_terms(r)
		r.previous_revision, r.revision_no = None, 1
		r.contract_qty = r.original_duration = r.original_rotations = r.original_rate = r.original_excess_rate = 0
		r.original_billing_basis = r.original_billing_frequency = None
		r.original_amount = 0
		r.revised_amount = _amount(r.revised_qty, r.revised_rotations, r.revised_rate)

	def validate_type(self):
		acts = {r.amendment_action for r in self.lines}
		kind = self.amendment_type
		if kind == "Addition of Job Lines" and acts != {"ADD"}:
			frappe.throw(_("An Addition of Job Lines amendment can only have ADD rows"))
		if kind == "Cancellation of Job Lines" and acts != {"CANCEL"}:
			frappe.throw(_("A Cancellation of Job Lines amendment can only have CANCEL rows"))
		if kind in ("Reduction of Job Quantity", "Extension of Contract Period", "Rate Revision") and acts != {"MODIFY"}:
			frappe.throw(_("A {0} amendment can only have MODIFY rows").format(_(kind)))
		for r in self.lines:
			if kind == "Reduction of Job Quantity" and _amount(r.revised_qty, r.revised_rotations, 1) >= _amount(r.contract_qty, r.original_rotations, 1) - EPS:
				frappe.throw(_("Row {0}: a reduction must lower the quantity or the rotations").format(r.idx))
			if kind == "Extension of Contract Period" and cint(r.revised_duration) <= cint(r.original_duration) and cint(r.revised_rotations) <= cint(r.original_rotations):
				frappe.throw(_("Row {0}: an extension must raise the contract days or the rotations").format(r.idx))
			if kind == "Rate Revision" and (flt(r.revised_qty) != flt(r.contract_qty) or cint(r.revised_duration) != cint(r.original_duration)
					or cint(r.revised_rotations) != cint(r.original_rotations)):
				frappe.throw(_("Row {0}: a rate revision cannot change the quantity, contract days or rotations").format(r.idx))

	def validate_no_conflict(self):
		clash = rev.pending_conflicts([r.hoc_line for r in self.lines if r.hoc_line], exclude=self.name)
		if clash:
			frappe.throw(_("{0} also changes these job lines and is waiting for approval or for its Effective Date. Settle it first").format(", ".join(clash)),
				title=_("Conflicting amendment"))

	# ------------------------------------------------------------------ approval
	def before_submit(self):
		if not self.flags.approving:
			frappe.throw(_("Use Approve on a Pending Approval amendment"))
		_require_approver()
		if self.status != "Pending Approval":
			frappe.throw(_("Only an amendment that is Pending Approval can be approved"))

	def on_submit(self):
		self.db_set({"status": "Approved", "approved_by": frappe.session.user, "approval_date": nowdate()})
		self.set_line_status("Approved")
		self.apply_if_due()

	def on_update(self):
		for r in self.lines:
			if r.new_revision != r.name:
				frappe.db.set_value("HOC Amendment Job Line", r.name, "new_revision", r.name, update_modified=False)

	def set_line_status(self, status):
		frappe.db.sql("update `tabHOC Amendment Job Line` set status = %s where parent = %s", (status, self.name))

	def apply_if_due(self):
		if self.docstatus == 1 and self.status == "Approved" and getdate(self.effective_date) <= getdate(nowdate()):
			self.make_effective()

	def make_effective(self):
		"""The effective date is reached: added lines join the contract and the revisions they replace are superseded."""
		hoc = frappe.get_doc("Hire Order Contract", self.hire_order_contract)
		for r in self.lines:
			if r.amendment_action == "ADD" and not r.hoc_line:
				r.db_set("hoc_line", self.add_job_line(hoc, r), update_modified=False)
		self.db_set("status", "Effective")
		self.set_line_status("Effective")
		for r in self.lines:
			if r.previous_revision:
				frappe.db.set_value("HOC Amendment Job Line", r.previous_revision, "status", "Superseded", update_modified=False)
				self.supersede_amendment(frappe.db.get_value("HOC Amendment Job Line", r.previous_revision, "parent"))

	@staticmethod
	def supersede_amendment(name):
		if frappe.db.exists("HOC Amendment Job Line", {"parent": name, "status": ["!=", "Superseded"]}):
			return
		frappe.db.set_value("Hire Order Contract Amendment", name, "status", "Superseded", update_modified=False)

	def add_job_line(self, hoc, r):
		"""A new row on the submitted contract: nothing existing is changed. Its rental items are added to the contract's materials."""
		from thinknxg_rental.events.job_type import get_job_type_items

		row = frappe.get_doc({
			"doctype": "Hire Order Contract Item", "parent": hoc.name, "parenttype": "Hire Order Contract", "parentfield": "items", "docstatus": 1,
			"idx": len(hoc.items) + 1, "job_type": r.job_type, "job_type_name": r.job_type_name, "location": r.location, "qty": r.revised_qty,
			"included_days": r.revised_duration, "nxg_duration": r.revised_rotations, "contract_rate": r.revised_rate,
			"contract_amount": _amount(r.revised_qty, r.revised_rotations, r.revised_rate), "excess_rate_basis": r.revised_billing_basis,
			"excess_rate": r.revised_excess_rate, "added_by_amendment": self.name,
		})
		row.insert(ignore_permissions=True)
		for c in get_job_type_items(r.job_type):
			frappe.get_doc({"doctype": "Hire Order Contract Material", "parent": hoc.name, "parenttype": "Hire Order Contract", "parentfield": "materials",
				"docstatus": 1, "idx": len(hoc.materials) + 1, "job_type": r.job_type, "item_code": c.item_code, "item_name": c.item_name, "uom": c.uom,
				"qty_per_job": c.qty, "qty": flt(c.qty), "added_by_amendment": self.name}).insert(ignore_permissions=True)
		return row.name

	# ------------------------------------------------------------------ cancel
	def before_cancel(self):
		_require_approver()
		if not (self.cancellation_reason or "").strip():
			frappe.throw(_("Give the Cancellation Reason"))
		names = [r.name for r in self.lines]
		used = frappe.db.sql("""select distinct parent from `tabJob Completion Report Line` where hoc_amendment_line in %s""", (tuple(names),), pluck=True) if names else []
		if self.status in ("Effective", "Superseded"):
			if used:
				frappe.throw(_("Job Completion Report {0} was made on these revisions. They cannot be cancelled").format(", ".join(used)))
			later = frappe.db.sql(
				"""select distinct a.name from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
				where l.previous_revision in %s and a.docstatus = 1 and a.status in ('Approved', 'Effective', 'Superseded')""", (tuple(names),), pluck=True)
			if later:
				frappe.throw(_("{0} revises these job lines further. Cancel it first").format(", ".join(later)))
			for r in self.lines:
				if r.amendment_action == "ADD" and r.hoc_line:
					self.check_added_unused(r.hoc_line)

	def check_added_unused(self, hoc_line):
		jcr = frappe.db.exists("Job Completion Report Line", {"contract_item": hoc_line})
		if jcr:
			frappe.throw(_("Job line {0} added by this amendment already has a Job Completion Report").format(hoc_line))

	def on_cancel(self):
		for r in self.lines:
			if r.amendment_action == "ADD" and r.hoc_line:
				frappe.db.delete("Hire Order Contract Item", {"name": r.hoc_line})
		frappe.db.delete("Hire Order Contract Material", {"parent": self.hire_order_contract, "added_by_amendment": self.name})
		# the revisions this one replaced are in force again
		for r in self.lines:
			if r.previous_revision:
				frappe.db.set_value("HOC Amendment Job Line", r.previous_revision, "status", "Effective", update_modified=False)
				parent = frappe.db.get_value("HOC Amendment Job Line", r.previous_revision, "parent")
				if frappe.db.get_value("Hire Order Contract Amendment", parent, "status") == "Superseded":
					frappe.db.set_value("Hire Order Contract Amendment", parent, "status", "Effective", update_modified=False)
		self.db_set("status", "Cancelled")
		self.set_line_status("Cancelled")


@frappe.whitelist()
def make_amendment(source_name: str):
	"""A new amendment for a submitted Hire Order Contract."""
	hoc = frappe.get_doc("Hire Order Contract", source_name)
	hoc.check_permission("read")
	if hoc.docstatus != 1:
		frappe.throw(_("Only a submitted Hire Order Contract can be amended"))
	doc = frappe.new_doc("Hire Order Contract Amendment")
	doc.update({"hire_order_contract": hoc.name, "company": hoc.company, "customer": hoc.customer, "customer_name": hoc.customer_name,
		"project": hoc.project, "amendment_date": nowdate(), "effective_date": nowdate(), "amendment_type": "Modification of Existing Job Lines"})
	return doc


def _get(name):
	doc = frappe.get_doc("Hire Order Contract Amendment", name)
	doc.check_permission("read")
	return doc


@frappe.whitelist()
def load_job_lines(hire_order_contract: str):
	"""The contract's job lines as they stand today, for the amendment form: the user keeps the rows to change."""
	hoc = frappe.get_doc("Hire Order Contract", hire_order_contract)
	hoc.check_permission("read")
	out = []
	for d in hoc.items:
		t = rev.terms(d, nowdate(), hoc.contract_charge_billing)
		if not t.available or t.cancelled:
			continue
		out.append({"amendment_action": "MODIFY", "hoc_line": d.name, "job_type": d.job_type, "job_type_name": d.job_type_name, "location": d.location,
			"contract_qty": flt(t.qty), "revised_qty": flt(t.qty), "original_rotations": max(cint(t.nxg_duration), 1), "revised_rotations": max(cint(t.nxg_duration), 1),
			"original_duration": cint(t.included_days), "revised_duration": cint(t.included_days), "original_rate": flt(t.contract_rate), "revised_rate": flt(t.contract_rate),
			"original_excess_rate": flt(t.excess_rate), "revised_excess_rate": flt(t.excess_rate), "original_billing_basis": t.excess_rate_basis,
			"revised_billing_basis": t.excess_rate_basis, "original_billing_frequency": t.contract_charge_billing, "revised_billing_frequency": t.contract_charge_billing})
	return out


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
def approve(name: str):
	_require_approver()
	doc = _get(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only an amendment that is Pending Approval can be approved"))
	doc.flags.approving = True
	doc.flags.workflow_move = True
	doc.submit()
	return frappe.db.get_value("Hire Order Contract Amendment", name, "status")


@frappe.whitelist()
def reject(name: str, reason: str):
	_require_approver()
	doc = _get(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only an amendment that is Pending Approval can be rejected"))
	if not (reason or "").strip():
		frappe.throw(_("Give the reason for rejecting the amendment"))
	doc.db_set({"status": "Rejected", "rejection_reason": reason})
	return "Rejected"


@frappe.whitelist()
def cancel_amendment(name: str, reason: str):
	_require_approver()
	doc = _get(name)
	if doc.docstatus == 2:
		frappe.throw(_("Already cancelled"))
	if not (reason or "").strip():
		frappe.throw(_("Give the Cancellation Reason"))
	if doc.docstatus == 0:
		doc.db_set({"status": "Cancelled", "cancellation_reason": reason})
		return "Cancelled"
	doc.cancellation_reason = reason
	doc.flags.ignore_validate_update_after_submit = True
	doc.db_set("cancellation_reason", reason)
	doc.cancel()
	return "Cancelled"


def promote_effective():
	"""Daily: approved amendments whose Effective Date has arrived become Effective."""
	for name in frappe.get_all("Hire Order Contract Amendment", filters={"docstatus": 1, "status": "Approved", "effective_date": ["<=", nowdate()]}, pluck="name"):
		try:
			frappe.get_doc("Hire Order Contract Amendment", name).make_effective()
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Contract amendment {name} could not take effect", message=frappe.get_traceback())


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def hoc_line_query(doctype, txt, searchfield, start, page_len, filters):
	"""Job lines of the contract being amended, as the user knows them (job type @ location)."""
	hoc = (filters or {}).get("hire_order_contract")
	if not hoc:
		return []
	like = f"%{txt}%"
	return frappe.db.sql(
		"""select name, concat(ifnull(job_type_name, job_type), ifnull(concat(' @ ', location), '')) from `tabHire Order Contract Item`
		where parent = %s and parenttype = 'Hire Order Contract' and (job_type_name like %s or job_type like %s or location like %s)
		order by idx limit %s offset %s""", (hoc, like, like, like, cint(page_len), cint(start)))


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def revision_query(doctype, txt, searchfield, start, page_len, filters):
	"""Approved revisions of one contract job line, for the Job Completion Report."""
	line = (filters or {}).get("hoc_line")
	if not line:
		return []
	return [(r.name, f"Rev {r.revision_no} - {r.amendment} - from {frappe.format(r.effective_date, {'fieldtype': 'Date'})}") for r in rev.revision_rows(line)]

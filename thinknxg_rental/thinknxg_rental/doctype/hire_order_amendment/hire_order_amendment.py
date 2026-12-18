import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, date_diff, flt, getdate, nowdate

from thinknxg_rental.hoc_vat import calculate_vat, template_rate
from thinknxg_rental.services import ho_revisions as rev

MANAGERS = ("Rental Manager", "System Manager")
PROTECTED = ("status", "revision_no", "previous_revision", "base_revision", "approved_by", "approval_date", "applied_on", "rejection_reason",
	"cancellation_reason", "affects_billing", "previous_header", "prepared_by", "previous_net_total")


class HireOrderAmendment(Document):
	def autoname(self):
		from frappe.model.naming import make_autoname

		self.name = make_autoname(self.naming_series or "HO-AMD-.YYYY.-.#####", doc=self)

	def validate(self):
		self.protect_fields()
		if self.docstatus == 0 and self.status not in ("Draft", "Pending Approval", "Rejected") and not (self.flags.in_workflow and self.status == "Approved"):
			self.status = "Draft"
		if self.status in ("Pending Approval",) and not self.flags.in_workflow:
			frappe.throw(_("A revision waiting for approval cannot be edited. Recall it first"))
		self.load_order()
		self.prepare_lines()
		calculate_vat(self)
		self.classify()
		self.check_dates()
		self.check_rules()
		self.prepared_by = self.prepared_by or frappe.session.user

	# ---------------------------------------------------------------- guards
	def protect_fields(self):
		if self.is_new():
			for f in PROTECTED:
				if f not in ("prepared_by",):
					self.set(f, None if f not in ("status",) else "Draft")
			self.status = "Draft"
			return
		if self.flags.in_workflow or frappe.flags.in_install or frappe.flags.in_migrate:
			return
		before = self.get_doc_before_save()
		if before:
			for f in PROTECTED:
				if self.get(f) != before.get(f):
					self.set(f, before.get(f))

	def load_order(self):
		ho = frappe.get_doc("Hire Order", self.hire_order)
		if ho.docstatus != 1:
			frappe.throw(_("{0} is not a submitted Hire Order").format(ho.name))
		self.customer, self.customer_name, self.company = ho.customer, ho.customer_name, ho.company
		contract = rev.contract_of(ho.name)
		if not contract:
			frappe.throw(_("{0} has no live Rental Contract to amend").format(ho.name))
		self.rental_contract = contract
		self._ho = ho
		if self.is_new() or not self.previous_header:
			header, _lines, revision = rev.projected(ho)
			self.base_revision = revision
			self.previous_header = json.dumps(header, default=str)
			self.previous_net_total = flt(header.get("net_total_before_disc"))
			self._base_lines = _lines
		else:
			self._base_lines = self._lines_before()

	def _lines_before(self):
		"""The lines of the revision this amendment is based on (a draft keeps comparing against it)."""
		ho = self._ho
		if cint(self.base_revision):
			name = frappe.db.get_value(rev.DT, {"hire_order": ho.name, "revision_no": cint(self.base_revision), "docstatus": 1}, "name")
			if name:
				return {d.item_code: {f: d.get(f) for f in rev.LINE} for d in frappe.get_doc(rev.DT, name).items}
		h, lines, r = rev.projected(ho)
		return lines if cint(r) == cint(self.base_revision) else {}

	# ---------------------------------------------------------------- lines
	def prepare_lines(self):
		seen = set()
		for d in self.items:
			if d.item_code in seen:
				frappe.throw(_("Row {0}: {1} is listed twice. A rental item appears once on a Hire Order").format(d.idx, d.item_code))
			seen.add(d.item_code)
			if flt(d.qty) <= 0 and not cint(d.close_line):
				frappe.throw(_("Row {0}: enter a quantity for {1}, or close the line").format(d.idx, d.item_code))
			if not d.rate_basis:
				d.rate_basis = "Monthly"
		missing = [c for c in self._base_lines if c not in seen]
		if missing:
			frappe.throw(_("{0} cannot be removed from the revision. Tick Close Line instead, so its history stays on the order").format(", ".join(missing)),
				title=_("Item Removed"))
		ho = self._ho
		end = self.expected_return_date or ho.expected_return_date
		days = date_diff(end, ho.required_from) + 1 if end and ho.get("required_from") else cint(ho.get("expected_hire_days")) or 30
		rate = template_rate(self.taxes_and_charges) if self.taxes_and_charges else 0
		for d in self.items:
			d.expected_hire_days = max(days, 1)
			if d.vat_percent is None or d.vat_percent == "":
				d.vat_percent = rate
			details = frappe.db.get_value("Item", d.item_code, ["item_name", "stock_uom"], as_dict=True) or {}
			d.item_name = d.item_name or details.get("item_name")
			d.uom = d.uom or details.get("stock_uom")
			base = self._base_lines.get(d.item_code)
			if base:
				d.previous_qty, d.previous_rate, d.previous_rate_basis = flt(base.get("qty")), flt(base.get("rate")), base.get("rate_basis")
				d.previous_customer_reference = base.get("customer_reference")
				if base.get("close_line") and not cint(d.close_line):
					frappe.throw(_("{0} was closed by an earlier revision. A closed item cannot be reopened; add a new Hire Order for it").format(d.item_code))
			else:
				d.previous_qty = d.previous_rate = 0
				d.previous_rate_basis = d.previous_customer_reference = None
			d.action = self.line_action(d, base)
			d.line_status = "Closed" if cint(d.close_line) else "Open"
			# estimate: the order's own helper (rate x days basis) via the Hire Order item logic
			d.estimated_amount = 0 if cint(d.close_line) else self.estimate(d)

	@staticmethod
	def line_action(d, base):
		if not base:
			return "ADD"
		if cint(d.close_line) and not base.get("close_line"):
			return "REMOVE"
		changed = (flt(d.qty) != flt(base.get("qty")) or flt(d.rate) != flt(base.get("rate")) or (d.rate_basis or "") != (base.get("rate_basis") or "")
			or (rev._clean(d.customer_reference) != rev._clean(base.get("customer_reference"))) or flt(d.vat_percent) != flt(base.get("vat_percent"))
			or rev._clean(d.customer_reference_date) != rev._clean(base.get("customer_reference_date")))
		return "MODIFY" if changed else "UNCHANGED"

	def estimate(self, d):
		from thinknxg_rental.services.utils import estimate_amount

		return flt(estimate_amount(d.qty, d.expected_hire_days, d.rate_basis, d.rate), 3)

	def classify(self):
		self.affects_billing = 1 if rev.changes_billing_terms(self) else 0

	# ---------------------------------------------------------------- dates and rules
	def check_dates(self):
		c = frappe.get_doc("Rental Contract", self.rental_contract)
		eff = getdate(self.effective_date)
		if c.last_billed_upto and eff <= getdate(c.last_billed_upto):
			frappe.throw(_("Effective Date must be after {0}: {1} is already billed up to that date. Billed periods are never repriced; use a Sales Invoice "
				"amendment or credit note for them").format(c.last_billed_upto, c.name), title=_("Billed Period"))
		if c.start_date and eff < getdate(c.start_date):
			frappe.throw(_("Effective Date cannot be before the contract starts on {0}").format(c.start_date))
		prior = frappe.db.get_value(rev.DT, {"hire_order": self.hire_order, "docstatus": 1, "status": ["in", list(rev.LIVE)], "name": ["!=", self.name or ""]},
			"effective_date", order_by="revision_no desc")
		if prior and eff < getdate(prior):
			frappe.throw(_("Effective Date cannot be before the previous revision's date ({0})").format(prior))
		if self.affects_billing and rev.billing_started(c):
			starts = rev.period_starts(c)
			if eff not in starts:
				frappe.throw(_("A change of rate, discount, VAT or billing cycle takes effect at the start of a billing period, so no period is part-priced. "
					"Choose one of: {0}").format(", ".join(str(s) for s in starts[:4])), title=_("Effective Date"))

	def check_rules(self):
		c = frappe.get_doc("Rental Contract", self.rental_contract)
		state = rev.physical(c.name)
		for d in self.items:
			if d.action in ("MODIFY", "REMOVE"):
				rev.check_physical(c, d, state)
		others = frappe.get_all(rev.DT, filters={"hire_order": self.hire_order, "docstatus": 0, "status": "Pending Approval", "name": ["!=", self.name or ""]}, pluck="name")
		if others and self.status == "Pending Approval":
			frappe.throw(_("{0} is already waiting for approval for this Hire Order. Approve or reject it first").format(others[0]))
		if not any(d.action != "UNCHANGED" for d in self.items) and not rev.header_changed(self):
			frappe.throw(_("Nothing has changed from the revision in force. Change a quantity, rate, item, discount or term"))

	# ---------------------------------------------------------------- submit / cancel
	def before_submit(self):
		if self.status != "Approved" and not self.flags.in_workflow:
			frappe.throw(_("A revision is approved from its form by a Rental Manager. Use Submit for Approval, then Approve"))
		last = rev.latest_live(self.hire_order)
		self.revision_no = cint(last.revision_no if last else 0) + 1
		self.previous_revision = last.name if last else None

	def on_submit(self):
		# an approved revision whose date has come is applied now; otherwise the daily job or the next billing run applies it
		self.db_set("status", "Approved")
		rev.apply_due(self.rental_contract)

	def before_cancel(self):
		if self.applied_on and not self.flags.ignore_applied_check:
			frappe.throw(_("{0} is already applied to {1} and cannot be cancelled. Make a new amendment that reverses it").format(self.name, self.rental_contract))
		self.cancellation_reason = self.cancellation_reason or ""

	def on_cancel(self):
		self.db_set("status", "Cancelled")


def _manager():
	if not set(frappe.get_roles()) & set(MANAGERS):
		frappe.throw(_("Only a Rental Manager can approve, reject or cancel an amendment"), frappe.PermissionError)


def _doc(name):
	doc = frappe.get_doc(rev.DT, name)
	doc.flags.in_workflow = True
	return doc


@frappe.whitelist()
def submit_for_approval(name: str):
	doc = _doc(name)
	doc.check_permission("write")
	if doc.docstatus != 0 or doc.status not in ("Draft", "Rejected"):
		frappe.throw(_("Only a draft revision can be sent for approval"))
	doc.status = "Pending Approval"
	doc.save()
	return doc.status


@frappe.whitelist()
def recall(name: str):
	doc = _doc(name)
	doc.check_permission("write")
	if doc.status != "Pending Approval":
		frappe.throw(_("{0} is not waiting for approval").format(name))
	doc.status = "Draft"
	doc.save()
	return doc.status


@frappe.whitelist()
def approve(name: str):
	"""Approves the revision: it is submitted, becomes the order's current revision and, from its Effective Date, the contract's terms."""
	_manager()
	doc = _doc(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only a revision waiting for approval can be approved"))
	doc.flags.ignore_permissions = True
	doc.status = "Approved"
	doc.approved_by, doc.approval_date = frappe.session.user, nowdate()
	doc.save()
	doc.submit()
	return frappe.db.get_value(rev.DT, name, "status")


@frappe.whitelist()
def reject(name: str, reason: str):
	_manager()
	if not (reason or "").strip():
		frappe.throw(_("Enter the reason for rejecting the revision"))
	doc = _doc(name)
	if doc.docstatus != 0 or doc.status != "Pending Approval":
		frappe.throw(_("Only a revision waiting for approval can be rejected"))
	doc.status, doc.rejection_reason = "Rejected", reason
	doc.flags.ignore_permissions = True
	doc.save()
	return doc.status


@frappe.whitelist()
def cancel_amendment(name: str, reason: str):
	"""Cancels a draft/rejected revision, or an approved one that has not yet taken effect. An applied revision is amended again instead."""
	_manager()
	if not (reason or "").strip():
		frappe.throw(_("Enter the reason for cancelling the revision"))
	doc = _doc(name)
	if doc.applied_on:
		frappe.throw(_("{0} is already in force on {1}. Make a new amendment that reverses it").format(name, doc.rental_contract))
	doc.cancellation_reason = reason
	doc.flags.ignore_permissions = True
	if doc.docstatus == 1:
		doc.cancel()
	else:
		doc.db_set({"status": "Cancelled", "cancellation_reason": reason})
	return "Cancelled"

import frappe
from frappe import _
from frappe.model.document import Document

from frappe.utils import add_days, cint, flt, getdate, nowdate

from thinknxg_rental.services import damage_charges
from thinknxg_rental.services.warehouses import available_own_qty, default_own_warehouse
from thinknxg_rental.events.job_type import get_job_type_items
from thinknxg_rental.services.utils import get_contract_for_source, get_settings


class HireOrderContract(Document):
	"""Job type rental: a job (a non-stock Job Type Item) is hired for a fixed number of days at a
	contract charge, with an excess charge beyond them. Independent of Hire Order. The actual
	duration is controlled by the Job Completion Report (JCR)."""

	def validate(self):
		if self.rental_site and frappe.db.get_value("Rental Site", self.rental_site, "customer") != self.customer:
			frappe.throw(_("Rental Site {0} does not belong to customer {1}").format(self.rental_site, self.customer))
		self.validate_jobs()
		# the job types' rental items fill a NEW contract; rows deleted afterwards stay deleted
		# (Refresh Materials rebuilds them on request)
		if self.is_new() and not self.materials and not self.get("skip_explode"):
			self.explode_materials()
		self.validate_materials()
		damage_charges.hire_order_contract(self)

	def validate_jobs(self):
		self.total_jobs = self.total_contract_amount = 0
		for d in self.items:
			if not frappe.db.exists("Job Type", {"name": d.job_type, "disabled": 0}):
				frappe.throw(_("Row #{0}: {1} is not an active Job Type").format(d.idx, frappe.bold(d.job_type)))
			# the same job type may appear on several rows, also at the same location: each row is tracked on its own
			if flt(d.qty) <= 0:
				frappe.throw(_("Row #{0}: No. of Jobs must be greater than zero").format(d.idx))
			if cint(d.included_days) < 1:
				frappe.throw(_("Row #{0}: Contract Days must be at least 1").format(d.idx))
			nxg_apply_dimensions(self, d)
			d.contract_amount = flt(d.qty) * (cint(d.nxg_duration) or 1) * flt(d.contract_rate)
			if self.docstatus == 0:
				d.jcr_qty = 0
			self.total_jobs += flt(d.qty)
			self.total_contract_amount += d.contract_amount

	def explode_materials(self):
		"""Job type -> its rental items -> physical stock items. Qty is the rental item's own qty, not multiplied by the number of jobs."""
		self.set("materials", [])
		for d in self.items:
			for c in get_job_type_items(d.job_type):
				self.append(
					"materials",
					{
						"job_type": d.job_type,
						"item_code": c.item_code,
						"item_name": c.item_name,
						"uom": c.uom,
						"qty_per_job": c.qty,
						"qty": flt(c.qty),
					},
				)

	def validate_materials(self):
		# physical rental items are not required here: they can be delivered later on a Hire Delivery Order
		# (as additional items, for a job type of this contract)
		totals = {}
		for m in self.materials:
			if not frappe.get_cached_value("Item", m.item_code, "is_stock_item"):
				frappe.throw(_("Materials row #{0}: {1} is not a stock item").format(m.idx, frappe.bold(m.item_code)))
			if flt(m.qty) <= 0:
				frappe.throw(_("Materials row #{0}: Total Qty must be greater than zero").format(m.idx))
			totals[m.item_code] = totals.get(m.item_code, 0) + flt(m.qty)
		if self.docstatus == 0:
			left = {k: available_own_qty(k) for k in totals}
			for m in self.materials:
				m.available_qty = left[m.item_code]
				m.shortfall_qty = max(flt(m.qty) - left[m.item_code], 0)
				left[m.item_code] = max(left[m.item_code] - flt(m.qty), 0)

	def get_material_totals(self):
		"""{item_code: total qty} across every job on this contract."""
		totals = {}
		for m in self.materials:
			totals[m.item_code] = totals.get(m.item_code, 0) + flt(m.qty)
		return totals

	@frappe.whitelist()
	def refresh_materials(self):
		"""Re-explode the job types, discarding manual changes to the materials table."""
		self.check_permission("write")
		if self.docstatus != 0:
			frappe.throw(_("Materials can only be rebuilt on a draft"))
		self.validate_jobs()
		self.explode_materials()
		self.save()

	def on_submit(self):
		self.db_set("status", "Open")

	def on_cancel(self):
		self.db_set("status", "Cancelled")


def _source(source_name):
	doc = frappe.get_doc("Hire Order Contract", source_name)
	doc.check_permission("read")
	if doc.docstatus != 1:
		frappe.throw(_("Hire Order Contract {0} is not submitted").format(source_name))
	return doc


@frappe.whitelist()
def make_rental_contract(source_name: str, target_doc=None):
	"""The Rental Contract is the common rental account; its items are the exploded physical materials."""
	source = _source(source_name)
	if get_contract_for_source("Hire Order Contract", source.name):
		frappe.throw(_("Hire Order Contract {0} already has a submitted Rental Contract").format(source.name))
	if not source.rental_site:
		frappe.throw(_("Set the Rental Site on the Hire Order Contract first"))
	settings = get_settings()
	start = getdate(source.required_from)
	longest = max(cint(d.included_days) for d in source.items)
	target = frappe.new_doc("Rental Contract")
	target.update(
		{
			"company": source.company,
			"customer": source.customer,
			"rental_site": source.rental_site,
			"source_type": "Hire Order Contract",
			"source_document": source.name,
			"contract_type": "Job Type Contract",
			"contract_date": source.order_date,
			"start_date": start,
			"end_date": add_days(start, longest - 1),
			"grace_days": cint(settings.default_grace_days),
			"billing_cycle": "Monthly",
			"taxes_and_charges": source.taxes_and_charges,
			"payment_terms_template": source.payment_terms_template,
			"cost_center": source.cost_center,
			"terms": source.terms,
		}
	)
	charges = damage_charges.material_charges(source.name)
	for item_code, qty in source.get_material_totals().items():
		# the agreed damage and loss charges of the materials travel with the item
		target.append("items", {"item_code": item_code, "qty": qty, "rate_basis": "Monthly", "rate": 0, **charges.get(item_code, {})})
	return target


@frappe.whitelist()
def make_reservation(source_name: str, target_doc=None):
	"""Reserve the physical stock items, never the non-stock job type."""
	from thinknxg_rental.thinknxg_rental.doctype.rental_material_reservation.rental_material_reservation import get_source_items

	source = _source(source_name)
	data = get_source_items("Hire Order Contract", source.name)
	target = frappe.new_doc("Rental Material Reservation")
	target.update(
		{
			"company": source.company,
			"customer": source.customer,
			"rental_site": source.rental_site,
			"rental_contract": data["rental_contract"],
			"source_type": "Hire Order Contract",
			"source_document": source.name,
			"reservation_date": source.get("order_date") or nowdate(),
			"required_from": source.required_from,
			"source_warehouse": default_own_warehouse(),
		}
	)
	for row in data["items"]:
		target.append("items", row)
	if not target.items:
		if not source.materials:
			frappe.throw(_("This contract has no physical rental items to reserve. They can be added on a Hire Delivery Order."))
		frappe.throw(_("Everything on this contract has already been dispatched"))
	return target


def get_open_job_lines(doc, all_lines=False):
	"""Job lines of a Hire Order Contract that still have jobs without a JCR, on today's approved terms (original lines and the
	lines of approved amendments)."""
	from thinknxg_rental.services import hoc_revisions
	from thinknxg_rental.thinknxg_rental.doctype.job_completion_report.job_completion_report import get_reported_qty, get_returned_qty_by_line, remaining_jobs

	# counted from the submitted JCRs themselves, never from a stored counter (a duplicated or
	# amended contract would otherwise inherit the old one)
	reported = get_reported_qty(doc.name)
	returned = get_returned_qty_by_line(doc.name)
	out = []
	for idx, d in enumerate(hoc_revisions.resolve(doc).values(), 1):
		remaining = remaining_jobs(d, reported, returned)
		if d.cancelled or (not all_lines and remaining <= 1e-6):
			continue
		out.append(frappe._dict(
			idx=idx, name=d.key, description=d.get("description"), job_type=d.job_type, job_type_name=d.job_type_name, location=d.location, qty=flt(d.qty),
			remaining=remaining, included_days=cint(d.included_days), nxg_duration=cint(d.nxg_duration),
			contract_rate=flt(d.contract_rate), excess_rate_basis=d.excess_rate_basis, excess_rate=flt(d.excess_rate),
			contract_charge_billing=d.contract_charge_billing, hoc_amendment=d.amendment, amendment_line=d.amendment_line,
			revision_no=cint(d.revision_no), original_qty=flt(d.original_qty), reported=flt(reported.get(d.key)),
		))
	return out


@frappe.whitelist()
def get_job_lines(hire_order_contract: str, all_lines=0):
	"""For the JCR form: every job line with jobs still to report, and the contract's billing choice."""
	doc = _source(hire_order_contract)
	return {
		"lines": get_open_job_lines(doc, all_lines=bool(cint(all_lines))) or get_open_job_lines(doc, all_lines=True),
		"contract_charge_billing": doc.contract_charge_billing,
		"company": doc.company,
		"rental_contract": get_contract_for_source("Hire Order Contract", doc.name),
	}


@frappe.whitelist()
def make_jcr(source_name: str, target_doc=None, args=None):
    """Create one JCR for the Hire Order Contract. args {"contract_item": line} takes only that job line
    (the portal asks which one when the contract has several); without it the JCR takes every job line
    still to report. Each child row can later carry its own erection/dismantle date."""
    source = _source(source_name)
    lines = get_open_job_lines(source)
    if not lines:
        # work cannot stop while the client's amendment is pending: a fully reported contract still takes a JCR
        lines = get_open_job_lines(source, all_lines=True)
    if not lines:
        frappe.throw(_("Every job on this contract already has a Job Completion Report"))
    contract_item = (frappe.parse_json(args) if isinstance(args, str) else args or {}).get("contract_item")
    if contract_item:
        from thinknxg_rental.services import hoc_revisions

        if contract_item not in hoc_revisions.resolve(source):
            frappe.throw(_("Job line {0} is not on Hire Order Contract {1}").format(contract_item, source.name))
        lines = [l for l in get_open_job_lines(source, all_lines=True) if l.name == contract_item]
        if not lines:
            frappe.throw(_("Every job of that job line on {0} already has a Job Completion Report").format(source.name))
    target = frappe.new_doc("Job Completion Report")
    target.update({"company":source.company,"hire_order_contract":source.name,"rental_contract":get_contract_for_source("Hire Order Contract",source.name),"customer":source.customer,"rental_site":source.rental_site})
    for line in lines:
        target.append("job_lines",{
            "contract_item":line.name,"description":line.get("description"),"job_type":line.job_type,"job_type_name":line.job_type_name,"location":line.location,
            "job_qty":None,"nxg_contract_qty":line.get("qty"),"erection_date":None,"included_days":line.included_days,"nxg_duration":line.nxg_duration,
            "contract_end_date":None,"contract_rate":line.contract_rate,
            "contract_charge_billing":line.contract_charge_billing or source.contract_charge_billing,"excess_rate_basis":line.excess_rate_basis,
            "excess_rate":line.excess_rate,"status":"Draft","hoc_amendment":line.hoc_amendment,"amendment_line":line.amendment_line,
            "revision_no":line.revision_no,"original_qty":line.original_qty,"previously_completed_qty":line.reported
        })
    return target


def nxg_apply_dimensions(doc, row):
    """Quantity = Length x Breadth x Height when all three are given and they are new or changed;
    No. of Jobs follows the Quantity, as on the Quotation."""
    length, breadth, height = flt(row.get("nxg_length")), flt(row.get("nxg_breadth")), flt(row.get("nxg_height"))
    if not (length and breadth and height):
        return
    before = doc.get_doc_before_save()
    old = next((r for r in (before.get("items") or []) if r.name == row.name), None) if before else None
    if old is None or any(flt(old.get(f)) != flt(row.get(f)) for f in ("nxg_length", "nxg_breadth", "nxg_height")):
        row.nxg_qty = flt(length * breadth * height, row.precision("nxg_qty"))
        row.qty = row.nxg_qty


INCREASE_QTY_ROLES = ("System Manager", "Rental Manager")


@frappe.whitelist()
def increase_quantity(hire_order_contract, contract_item, new_qty, reason):
    """The client's PO amendment: raise the No. of Jobs of one line of a SUBMITTED contract. The line amount,
    the contract totals and the balances are recalculated, and the change is logged on the contract."""
    from thinknxg_rental.thinknxg_rental.doctype.job_completion_report.job_completion_report import (
        get_reported_qty, get_returned_qty_by_line, rotation_state)
    frappe.only_for(INCREASE_QTY_ROLES)
    doc = frappe.get_doc("Hire Order Contract", hire_order_contract)
    if doc.docstatus != 1:
        frappe.throw(_("Only a submitted contract can be changed this way"))
    reason = (reason or "").strip()
    if not reason:
        frappe.throw(_("Enter the reason (for example the amended PO number)"))
    line = next((d for d in doc.items if d.name == contract_item), None)
    if not line:
        frappe.throw(_("Job line not found on {0}").format(doc.name))
    old_qty, new_qty = flt(line.qty), flt(new_qty)
    if new_qty <= old_qty:
        frappe.throw(_("The new quantity must be more than the current {0}").format(f"{old_qty:g}"))
    amount = new_qty * (cint(line.nxg_duration) or 1) * flt(line.contract_rate)
    line.db_set({"qty": new_qty, "contract_amount": amount}, update_modified=False)
    reported = get_reported_qty(doc.name)
    returned = get_returned_qty_by_line(doc.name)
    balance, rotation, _rotations = rotation_state(line, reported, returned)
    line.db_set({"jcr_qty": flt(reported.get(line.name)), "balance_qty": balance, "rotation_no": rotation}, update_modified=False)
    doc.db_set({"total_jobs": sum(flt(d.qty) for d in doc.items),
                "total_contract_amount": sum(flt(d.contract_amount) for d in doc.items)}, update_modified=False)
    doc.add_comment("Edit", _("{0}: quantity of {1} raised from {2} to {3}. Reason: {4}").format(
        frappe.session.user, line.job_type_name or line.job_type, f"{old_qty:g}", f"{new_qty:g}", reason))
    doc.notify_update()
    return {"old_qty": old_qty, "new_qty": new_qty, "contract_amount": amount, "balance_qty": balance}

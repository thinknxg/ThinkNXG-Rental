"""Revisions of a submitted Hire Order.

The submitted Hire Order is never edited: it is revision 0. A Hire Order Amendment is a full snapshot of the order as amended
(header terms, discount and every rental item), approved by a manager. Once approved and its Effective Date has arrived, the
revision is *applied to the Rental Contract*, which is where the billing engine reads its rates, quantities and terms. Billing
itself is unchanged: quantities still come from the Rental Ownership Ledger, so a change of quantity bills only what is delivered.

Rules (see docs/HIRE_WORKFLOW_ENHANCEMENTS.md):
* Draft -> Pending Approval -> Approved (submitted) -> Effective (applied to the contract) -> Superseded (a later revision applied).
* Effective Date is after the last billed date. A change of rate, rate basis, discount, VAT template or billing cycle takes effect
  at a billing-period start, so no billed or part-billed period is ever repriced. Added items, larger quantities at the same
  rate, LPO, end date and remarks may take effect on any later date.
* A quantity cannot go below what is at site plus what is reserved; an item is closed (never deleted) only when nothing is at
  site or reserved. Stock is never moved here: the usual reservation, delivery and off-hire documents do that.
* Billed schedules and submitted invoices are never touched; an applied amendment cannot be cancelled, it is amended again.
"""
import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate

DT = "Hire Order Amendment"
LIVE = ("Approved", "Effective", "Superseded")
EPS = 1e-6
HEADER = ("customer_reference", "customer_reference_date", "expected_return_date", "billing_cycle", "payment_terms_template",
	"taxes_and_charges", "apply_discount_on", "disc_percentage", "disc_amount", "remarks")
LINE = ("item_code", "item_name", "uom", "qty", "rate_basis", "rate", "vat_percent", "expected_hire_days", "customer_reference",
	"customer_reference_date", "required_from", "close_line", "replacement_value")


def _clean(v):
	return None if v in ("", None) else v


def same(a, b):
	"""Header values compared as the user sees them (dates as text, numbers as numbers)."""
	a, b = _clean(a), _clean(b)
	if a is None or b is None:
		return a is None and b is None
	try:
		return abs(flt(a) - flt(b)) < 1e-9 if not isinstance(a, str) or not isinstance(b, str) or (a.replace(".", "", 1).isdigit() and b.replace(".", "", 1).isdigit()) else a == b
	except Exception:
		return str(a) == str(b)


def latest_live(hire_order):
	return frappe.db.get_value(DT, {"hire_order": hire_order, "docstatus": 1, "status": ["in", list(LIVE)]}, ["name", "revision_no"], as_dict=True,
		order_by="revision_no desc")


def projected(ho):
	"""(header, {item_code: line}) of the order once every approved amendment is in force: the latest approved snapshot, or the
	Hire Order itself (revision 0)."""
	if isinstance(ho, str):
		ho = frappe.get_doc("Hire Order", ho)
	last = latest_live(ho.name)
	if last:
		doc = frappe.get_doc(DT, last.name)
		header = {f: doc.get(f) for f in HEADER}
		header["net_total_before_disc"] = flt(doc.net_total_before_disc)
		lines = {d.item_code: {f: d.get(f) for f in LINE} for d in doc.items}
		return header, lines, cint(doc.revision_no)
	header = {f: ho.get(f) for f in HEADER}
	header["net_total_before_disc"] = flt(ho.net_total_before_disc)
	header["expected_return_date"] = ho.expected_return_date
	contract = contract_of(ho.name)
	if contract:
		# the contract holds the cycle and terms actually in use (set when it was made and since adjusted)
		cc = frappe.db.get_value("Rental Contract", contract, ["billing_cycle", "taxes_and_charges", "payment_terms_template", "end_date"], as_dict=True)
		header["billing_cycle"] = cc.billing_cycle or header.get("billing_cycle")
	lines = {}
	for d in ho.items:
		line = {f: d.get(f) for f in LINE}
		line.update(customer_reference=None, customer_reference_date=None, required_from=None, close_line=0)
		lines[d.item_code] = line
	return header, lines, 0


def contract_of(hire_order):
	return frappe.db.get_value("Rental Contract", {"hire_order": hire_order, "docstatus": 1, "status": ["not in", ["Completed", "Cancelled"]]}, "name")


@frappe.whitelist()
def make_amendment(source_name: str, target_doc=None):
	"""A draft amendment of the Hire Order, filled with the terms now in force (the latest approved revision)."""
	ho = frappe.get_doc("Hire Order", source_name)
	ho.check_permission("read")
	if not frappe.has_permission(DT, "create"):
		frappe.throw(_("You do not have permission to create Hire Order Amendments"), frappe.PermissionError)
	if ho.docstatus != 1:
		frappe.throw(_("Only a submitted Hire Order can be amended"))
	contract = contract_of(ho.name)
	if not contract:
		frappe.throw(_("{0} has no live Rental Contract. Until a contract is made, cancel and amend the Hire Order itself").format(ho.name))
	header, lines, revision = projected(ho)
	c = frappe.db.get_value("Rental Contract", contract, ["last_billed_upto", "start_date"], as_dict=True)
	doc = frappe.new_doc(DT)
	doc.update(header)
	doc.update({"hire_order": ho.name, "rental_contract": contract, "customer": ho.customer, "customer_name": ho.customer_name, "company": ho.company,
		"amendment_date": nowdate(), "base_revision": revision,
		"effective_date": max(getdate(nowdate()), getdate(add_days(c.last_billed_upto, 1)) if c.last_billed_upto else getdate(nowdate()))})
	for line in lines.values():
		doc.append("items", dict(line))
	return doc


# ------------------------------------------------------------------------------------------------ dates
def period_starts(contract, count=120):
	"""The dates a billing period of the contract starts on, from the next unbilled day onward."""
	from thinknxg_rental.services.billing import get_period_end

	start = getdate(add_days(contract.last_billed_upto, 1)) if contract.last_billed_upto else getdate(contract.billing_start_date or contract.start_date)
	out, d = [], start
	for _i in range(count):
		out.append(d)
		d = getdate(add_days(get_period_end(contract, d), 1))
	return out


def billing_started(contract):
	return bool(contract.last_billed_upto) or flt(contract.total_dispatched_qty) > 0


# ------------------------------------------------------------------------------------------------ physical checks
def physical(contract_name):
	"""{item_code: {at_site, reserved}} on the contract right now."""
	from thinknxg_rental.services import ledger
	from thinknxg_rental.thinknxg_rental.doctype.rental_material_reservation.rental_material_reservation import get_reserved_stock

	out = {}
	for (item, _own, _cho), qty in ledger.get_site_balance(contract_name).items():
		out.setdefault(item, {"at_site": 0, "reserved": 0})["at_site"] += flt(qty)
	for item, _w, balance in get_reserved_stock(contract_name):
		out.setdefault(item, {"at_site": 0, "reserved": 0})["reserved"] += flt(balance)
	return out


def check_physical(contract, line, state=None):
	"""Closing an item or reducing its quantity must leave what is at site and reserved covered. Raises with the figures."""
	state = state if state is not None else physical(contract.name)
	row = next((d for d in contract.items if d.item_code == line.item_code), None)
	have = state.get(line.item_code, {"at_site": 0, "reserved": 0})
	if cint(line.close_line):
		if have["at_site"] > EPS:
			frappe.throw(_("{0}: {1} is still at the customer's site. Return it with a Hire Off-Hire Note before closing the item").format(
				frappe.bold(line.item_code), have["at_site"]), title=_("Material At Site"))
		if have["reserved"] > EPS:
			frappe.throw(_("{0}: {1} is reserved for this contract. Release the reservation before closing the item").format(
				frappe.bold(line.item_code), have["reserved"]), title=_("Reserved Material"))
		return
	if flt(line.qty) + EPS < flt(line.get("previous_qty")):
		floor = have["at_site"] + have["reserved"]
		if flt(line.qty) + EPS < floor:
			frappe.throw(_("{0}: the quantity cannot be reduced to {1}. Delivered {2}, returned {3}, lost {4}, at site {5}, reserved {6}. "
				"Return the surplus with a Hire Off-Hire Note (or release the reservation) first").format(
				frappe.bold(line.item_code), flt(line.qty), flt(row.dispatched_qty) if row else 0, flt(row.returned_qty) if row else 0, flt(row.lost_qty) if row else 0, have["at_site"],
				have["reserved"]), title=_("Material At Site Or Reserved"))


# ------------------------------------------------------------------------------------------------ applying
def header_changed(a):
	before = json.loads(a.previous_header or "{}")
	return {f for f in HEADER if not same(before.get(f), a.get(f))}


def changes_billing_terms(a):
	changed = header_changed(a)
	if changed & {"billing_cycle", "taxes_and_charges", "apply_discount_on", "disc_percentage", "disc_amount"}:
		return True
	return any(d.action == "MODIFY" and (flt(d.rate) != flt(d.previous_rate) or (d.rate_basis or "") != (d.previous_rate_basis or "")) for d in a.items)


def apply(name):
	"""Make an approved amendment the terms of the Rental Contract (once). Raises, changing nothing, when it cannot be applied."""
	a = frappe.get_doc(DT, name)
	if a.docstatus != 1 or a.applied_on:
		return
	from thinknxg_rental.services import ledger

	ledger.update_contract_progress(a.rental_contract)
	c = frappe.get_doc("Rental Contract", a.rental_contract)
	if c.docstatus != 1 or c.status in ("Completed", "Cancelled"):
		frappe.throw(_("Rental Contract {0} is {1}. Amendment {2} cannot be applied").format(c.name, c.status, a.name))
	eff = getdate(a.effective_date)
	if cint(a.affects_billing) and c.last_billed_upto and eff <= getdate(c.last_billed_upto):
		frappe.throw(_("{0} changes billing terms from {1}, but {2} is already billed up to {3}. Use a Sales Invoice amendment or a credit note for billed periods, "
			"and make a new amendment effective from {4}").format(a.name, eff, c.name, c.last_billed_upto, add_days(c.last_billed_upto, 1)))
	state = physical(c.name)
	rows = {d.item_code: d for d in c.items}
	for d in a.items:
		if d.action in ("MODIFY", "REMOVE"):
			check_physical(c, d, state)
	c.flags.ignore_permissions = True
	for d in a.items:
		if d.action == "UNCHANGED":
			continue
		row = rows.get(d.item_code)
		# the contract quantity caps everything ever delivered: the amended quantity plus the material already returned, lost or settled
		returned = (flt(row.dispatched_qty) - flt(row.at_site_qty)) if row else 0
		qty = flt(row.dispatched_qty) if (row and cint(d.close_line)) else flt(d.qty) + returned
		values = dict(qty=qty, rate=flt(d.rate), rate_basis=d.rate_basis, customer_reference=_clean(d.customer_reference),
			customer_reference_date=_clean(d.customer_reference_date), required_from=_clean(d.required_from), line_closed=1 if cint(d.close_line) else 0,
			hire_order_amendment=a.name)
		if row:
			row.update(values)
			if d.action == "ADD":
				row.rate = flt(d.rate)
		else:
			c.append("items", dict(values, item_code=d.item_code, item_name=d.item_name, uom=d.uom, replacement_value=flt(d.replacement_value)))
	changed = header_changed(a)
	if "taxes_and_charges" in changed:
		c.taxes_and_charges = a.taxes_and_charges
	if "payment_terms_template" in changed:
		c.payment_terms_template = a.payment_terms_template
	if "expected_return_date" in changed and a.expected_return_date and getdate(a.expected_return_date) != getdate(c.end_date):
		c.append("extensions", {"extension_date": nowdate(), "previous_end_date": c.end_date, "new_end_date": a.expected_return_date,
			"extended_by": frappe.session.user, "remarks": _("Hire Order Amendment {0}").format(a.name)})
		c.end_date = a.expected_return_date
	c.save()
	pct = flt(a.disc_percentage)
	values = {"contract_estimated_net_total": flt(a.net_total_before_disc), "current_revision_no": cint(a.revision_no), "current_amendment": a.name}
	if "customer_reference" in changed or "customer_reference_date" in changed:
		values.update(customer_reference=a.customer_reference, customer_reference_date=a.customer_reference_date)
	if changed & {"apply_discount_on", "disc_percentage", "disc_amount"}:
		values.update(contract_discount_on=a.apply_discount_on or "Net Total", contract_discount_percentage=pct, contract_discount_amount=0 if pct else flt(a.disc_amount))
	if "billing_cycle" in changed and a.billing_cycle:
		values["billing_cycle"] = a.billing_cycle
	frappe.db.set_value("Rental Contract", c.name, values, update_modified=False)
	if "billing_cycle" in changed and a.billing_cycle:
		from thinknxg_rental.services.billing import set_billing_pointers

		c.reload()
		set_billing_pointers(c, c.last_billed_upto)
	frappe.db.set_value("Hire Order", a.hire_order, {"current_revision_no": cint(a.revision_no), "current_amendment": a.name}, update_modified=False)
	a.db_set({"applied_on": frappe.utils.now_datetime(), "status": "Effective"})
	frappe.db.sql("update `tabHire Order Amendment` set status = 'Superseded' where hire_order = %s and docstatus = 1 and name != %s "
		"and status = 'Effective' and revision_no < %s", (a.hire_order, a.name, a.revision_no))


def unbilled_start(contract):
	"""The first day not yet billed, or None while nothing has been delivered."""
	if contract.last_billed_upto:
		return getdate(add_days(contract.last_billed_upto, 1))
	return getdate(contract.billing_start_date) if contract.billing_start_date else None


def apply_due(rental_contract, as_of=None):
	"""Apply the approved amendments of the contract whose Effective Date has arrived, in revision order. Called before billing,
	so a period is never billed on terms that were due to change. An amendment that changes rates, discount, VAT or the cycle
	waits until billing reaches its date, so the periods before it keep the old terms."""
	as_of = getdate(as_of or nowdate())
	contract = frappe.db.get_value("Rental Contract", rental_contract, ["last_billed_upto", "billing_start_date"], as_dict=True)
	start = unbilled_start(contract)
	for row in frappe.get_all(DT, filters={"rental_contract": rental_contract, "docstatus": 1, "status": "Approved", "applied_on": ["is", "not set"],
			"effective_date": ["<=", as_of]}, fields=["name", "affects_billing", "effective_date"], order_by="revision_no asc"):
		if cint(row.affects_billing) and start and getdate(row.effective_date) > start:
			break
		apply(row.name)


def next_billing_change(rental_contract):
	"""Effective Date of the earliest approved amendment that changes billing terms and is not yet in force."""
	return frappe.db.get_value(DT, {"rental_contract": rental_contract, "docstatus": 1, "status": "Approved", "affects_billing": 1, "applied_on": ["is", "not set"]},
		"effective_date", order_by="effective_date asc")


def run_daily():
	for contract in frappe.get_all(DT, filters={"docstatus": 1, "status": "Approved", "applied_on": ["is", "not set"], "effective_date": ["<=", nowdate()]},
			pluck="rental_contract", distinct=True):
		try:
			apply_due(contract)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Hire Order amendment could not be applied to {contract}", message=frappe.get_traceback())


# ------------------------------------------------------------------------------------------------ history
@frappe.whitelist()
def get_history(hire_order: str):
	"""The Hire Order (revision 0) and every amendment, with what changed, the contract, billing schedules and invoices."""
	frappe.has_permission("Hire Order", "read", throw=True)
	rows = frappe.get_all(DT, filters={"hire_order": hire_order, "docstatus": ["<", 2]}, order_by="creation asc",
		fields=["name", "revision_no", "status", "amendment_date", "effective_date", "amendment_reason", "approved_by", "approval_date", "applied_on",
			"rental_contract", "net_total_before_disc", "previous_net_total", "affects_billing"])
	contract = contract_of(hire_order) or frappe.db.get_value("Rental Contract", {"hire_order": hire_order, "docstatus": 1}, "name")
	for r in rows:
		r["changes"] = frappe.get_all("Hire Order Amendment Item", filters={"parent": r.name, "action": ["!=", "UNCHANGED"]},
			fields=["action", "item_code", "previous_qty", "qty", "previous_rate", "rate", "previous_rate_basis", "rate_basis", "customer_reference", "close_line"], order_by="idx")
		r["billing_schedules"] = frappe.get_all("Rental Billing Schedule", filters={"hire_order_amendment": r.name, "docstatus": 1}, fields=["name", "sales_invoice", "from_date", "to_date"])
	return {"contract": contract, "revisions": rows}

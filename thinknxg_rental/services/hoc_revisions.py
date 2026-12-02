"""Revisions of Hire Order Contract job lines.

A submitted Hire Order Contract is never rewritten. An approved Hire Order Contract Amendment adds revisions: each
HOC Amendment Job Line is the next revision of one contract job line (revision 0 is the line as contracted).
`terms()` answers "what are this line's terms on this date": the contracted terms with every approved revision whose
effective date has been reached applied in order. Job Completion Reports, the contract's open jobs and the pro forma
read the terms from here, so billing follows the revision in force and finished reports keep the terms they were
made with (a JCR row stores the revision it used).
"""
import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

APPROVED = ("Approved", "Effective", "Superseded")  # amendment statuses whose revisions are approved
IN_FORCE = ("Effective", "Superseded")  # their effective date has been reached and they were applied
TERM_FIELDS = ("qty", "included_days", "nxg_duration", "contract_rate", "excess_rate_basis", "excess_rate", "contract_charge_billing")


def revision_rows(hoc_line):
    """Approved revisions of one contract job line, oldest first."""
    return frappe.db.sql(
        """select l.name, l.parent as amendment, l.amendment_action, l.revision_no, l.previous_revision, l.effective_date, l.status,
            l.revised_qty, l.revised_duration, l.revised_rotations, l.revised_rate, l.revised_excess_rate, l.revised_billing_basis,
            l.revised_billing_frequency, a.status as amendment_status, a.amendment_reason
        from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
        where l.hoc_line = %s and a.docstatus = 1 and a.status in ('Approved', 'Effective', 'Superseded')
        order by l.revision_no, l.creation""",
        hoc_line, as_dict=True,
    )


def _plain(item):
    return item.as_dict() if hasattr(item, "as_dict") else dict(item)


def _apply(base, rev):
    if rev.amendment_action == "ADD":
        return  # an added line is created with the revised terms; revision 1 is the line itself
    base.revision_no, base.amendment, base.hoc_amendment_line = rev.revision_no, rev.amendment, rev.name
    if rev.amendment_action == "CANCEL":
        base.cancelled = True
        return
    base.update(qty=flt(rev.revised_qty), included_days=cint(rev.revised_duration), nxg_duration=cint(rev.revised_rotations),
        contract_rate=flt(rev.revised_rate), excess_rate_basis=rev.revised_billing_basis, excess_rate=flt(rev.revised_excess_rate),
        contract_charge_billing=rev.revised_billing_frequency)
    base.contract_amount = flt(base.qty) * max(cint(base.nxg_duration), 1) * flt(base.contract_rate)


def _start(item, hoc_billing):
    base = frappe._dict(_plain(item))
    base.contract_charge_billing = hoc_billing
    base.nxg_duration = max(cint(base.get("nxg_duration")), 1)
    base.update(cancelled=False, available=True, revision_no=0, amendment=None, hoc_amendment_line=None, added_on=None)
    return base


def _gate_added(base, as_of):
    """A line added by an amendment is part of the contract only once that amendment is in force."""
    if not base.get("added_by_amendment"):
        return
    amendment = frappe.db.get_value("Hire Order Contract Amendment", base.added_by_amendment, ["status", "docstatus", "effective_date"], as_dict=True)
    base.revision_no = 1
    base.amendment = base.added_by_amendment
    base.hoc_amendment_line = frappe.db.get_value("HOC Amendment Job Line", {"parent": base.added_by_amendment, "hoc_line": base.name, "amendment_action": "ADD"}, "name")
    base.added_on = getdate(amendment.effective_date) if amendment else None
    base.available = bool(amendment and amendment.docstatus == 1 and amendment.status in IN_FORCE and getdate(amendment.effective_date) <= getdate(as_of))


def terms(item, as_of=None, hoc_billing=None, revision=None):
    """The job line as it stands on `as_of` (default today): a copy of the HOC row with the terms of the revision in force.
    `revision` (a HOC Amendment Job Line name, or "" for the line as contracted) ignores dates and gives the terms of that revision."""
    as_of = getdate(as_of or nowdate())
    if hoc_billing is None:
        hoc_billing = frappe.db.get_value("Hire Order Contract", item.parent, "contract_charge_billing")
    base = _start(item, hoc_billing)
    _gate_added(base, as_of)
    target = _revision_no(revision) if revision else None
    for rev in revision_rows(base.name):
        if revision == "":
            break  # the line as contracted (or as added)
        if revision is not None:
            if rev.amendment_action != "ADD" and rev.revision_no > target:
                continue
        elif getdate(rev.effective_date) > as_of:
            continue
        _apply(base, rev)
    return base


def _revision_no(name):
    return cint(frappe.db.get_value("HOC Amendment Job Line", name, "revision_no"))


def effective_items(hoc, as_of=None):
    """Every job line of the contract with its terms in force on `as_of`."""
    return [terms(d, as_of, hoc.contract_charge_billing) for d in hoc.items]


def latest(item):
    """(terms after the latest approved revision, that revision's row or None): what a new amendment starts from."""
    rows = [r for r in revision_rows(item.name) if r.amendment_action != "ADD"]
    base = _start(item, frappe.db.get_value("Hire Order Contract", item.parent, "contract_charge_billing"))
    _gate_added(base, nowdate())
    for rev in revision_rows(item.name):
        _apply(base, rev)
    return base, (rows[-1] if rows else None)


def latest_effective_date(item):
    """Effective date of the newest approved revision of the line, or of the amendment that added it."""
    rows = revision_rows(item.name)
    if rows:
        return getdate(max(rows, key=lambda r: (cint(r.revision_no), r.effective_date)).effective_date)
    return None


def current_for(hoc_line, as_of=None):
    item = frappe.get_doc("Hire Order Contract Item", hoc_line)
    return terms(item, as_of)


def contract_value(hoc, as_of=None):
    """Value of the contract with the revisions in force: jobs x rotations x contract charge, cancelled and not-yet-added lines left out."""
    total = 0
    for d in effective_items(hoc, as_of):
        if d.available and not d.cancelled:
            total += flt(d.qty) * max(cint(d.nxg_duration), 1) * flt(d.contract_rate)
    return total


def pick_revision(item, row_revision, as_of):
    """The terms for a JCR row. A chosen revision must be the one in force on `as_of`; otherwise the one in force is used."""
    current = terms(item, as_of)
    if row_revision and current.hoc_amendment_line != row_revision:
        info = frappe.db.get_value("HOC Amendment Job Line", row_revision, ["parent", "revision_no", "hoc_line"], as_dict=True)
        if not info or info.hoc_line != item.name:
            frappe.throw(_("Revision {0} is not a revision of this job line").format(row_revision))
        frappe.throw(_("Revision {0} of {1} is not the revision in force on {2}. Leave Contract Revision empty to use the one in force")
            .format(info.revision_no, info.parent, frappe.format(as_of, {"fieldtype": "Date"})))
    return current


def pending_conflicts(hoc_lines, exclude=None):
    """Other amendments waiting for approval, or approved and not yet in force, that touch the same job lines."""
    if not hoc_lines:
        return []
    return frappe.db.sql(
        """select distinct a.name from `tabHOC Amendment Job Line` l join `tabHire Order Contract Amendment` a on a.name = l.parent
        where l.hoc_line in %(lines)s and a.name != %(me)s and ((a.docstatus = 0 and a.status = 'Pending Approval') or (a.docstatus = 1 and a.status = 'Approved'))""",
        {"lines": tuple(hoc_lines), "me": exclude or ""}, pluck=True,
    )

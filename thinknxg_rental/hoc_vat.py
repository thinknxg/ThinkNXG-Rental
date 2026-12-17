import frappe
from frappe.utils import flt

AMOUNT_FIELDS = ("contract_amount", "amount", "estimated_amount")


def _rows(doc):
    for tf in doc.meta.get_table_fields():
        cm = frappe.get_meta(tf.options)
        if not cm.has_field("vat_percent"):
            continue
        af = next((f for f in AMOUNT_FIELDS if cm.has_field(f)), None)
        if af:
            for row in doc.get(tf.fieldname) or []:
                yield row, af


def template_rate(template):
    """The VAT rate of a Sales Taxes and Charges Template: its 'On Net Total' rows (as the Quotation tax is read)."""
    if not template:
        return 0
    return sum(flt(t.rate) for t in frappe.get_cached_doc("Sales Taxes and Charges Template", template).taxes
        if t.charge_type == "On Net Total")


@frappe.whitelist()
def get_template_rate(template=None):
    return template_rate(template)


def calculate_vat(doc, method=None):
    rows = list(_rows(doc))
    if doc.doctype == "Hire Order" and doc.get("taxes_and_charges"):
        # a row whose VAT % was never set starts from the template; an explicit 0 stays exempt
        rate = template_rate(doc.taxes_and_charges)
        for r, af in rows:
            if r.get("vat_percent") is None:
                r.vat_percent = rate
    net = sum(flt(r.get(af)) for r, af in rows)
    if doc.get("apply_discount_on") == "Grand Total":
        return _grand_total_discount(doc, rows, net)
    pct = flt(doc.disc_percentage)
    disc = flt(net * pct / 100, 3) if pct else flt(doc.disc_amount)
    disc = min(disc, net)
    ratio = (net - disc) / net if net else 1
    vat = 0
    for r, af in rows:
        r.vat_amount = flt(flt(r.get(af)) * ratio * flt(r.vat_percent) / 100, 3)
        vat += r.vat_amount
    doc.net_total_before_disc = net
    doc.disc_amount = disc
    doc.net_after_disc = net - disc
    doc.total_vat = vat
    doc.grand_total_incl_vat = net - disc + vat


def _grand_total_discount(doc, rows, net):
    """Discount on Grand Total, as ERPNext does it: the discount comes off the total including VAT, and ERPNext spreads it over
    the net amounts and the taxes alike (net and VAT both fall in the proportion the total falls)."""
    full = sum(flt(flt(r.get(af)) * flt(r.vat_percent) / 100, 3) for r, af in rows)
    gross = net + full
    pct = flt(doc.disc_percentage)
    disc = min(flt(gross * pct / 100, 3) if pct else flt(doc.disc_amount), gross)
    ratio = (gross - disc) / gross if gross else 1
    vat = 0
    for r, af in rows:
        r.vat_amount = flt(flt(r.get(af)) * flt(r.vat_percent) / 100 * ratio, 3)
        vat += r.vat_amount
    doc.net_total_before_disc = net
    doc.disc_amount = disc
    doc.net_after_disc = flt(net * ratio, 3)
    doc.total_vat = vat
    doc.grand_total_incl_vat = gross - disc


def set_from_quotation(doc, quotation):
    """Call where the HOC is created from a Quotation."""
    q = frappe.get_doc("Quotation", quotation) if isinstance(quotation, str) else quotation
    doc.disc_percentage = flt(q.get("additional_discount_percentage"))
    doc.disc_amount = flt(q.get("discount_amount"))
    if doc.meta.has_field("apply_discount_on"):
        # the Quotation's choice; "Net Total" (the default) when it has none
        doc.apply_discount_on = q.get("apply_discount_on") or "Net Total"
    rate = sum(flt(t.rate) for t in (q.get("taxes") or []) if t.charge_type == "On Net Total")
    for r, af in _rows(doc):
        if not flt(r.vat_percent):
            r.vat_percent = rate

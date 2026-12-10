import frappe
from frappe.utils import flt

AMOUNT_FIELDS = ("contract_amount", "amount")


def _rows(doc):
    for tf in doc.meta.get_table_fields():
        cm = frappe.get_meta(tf.options)
        if not cm.has_field("vat_percent"):
            continue
        af = next((f for f in AMOUNT_FIELDS if cm.has_field(f)), None)
        if af:
            for row in doc.get(tf.fieldname) or []:
                yield row, af


def calculate_vat(doc, method=None):
    rows = list(_rows(doc))
    net = sum(flt(r.get(af)) for r, af in rows)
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


def set_from_quotation(doc, quotation):
    """Call where the HOC is created from a Quotation."""
    q = frappe.get_doc("Quotation", quotation) if isinstance(quotation, str) else quotation
    doc.disc_percentage = flt(q.get("additional_discount_percentage"))
    doc.disc_amount = flt(q.get("discount_amount"))
    rate = sum(flt(t.rate) for t in (q.get("taxes") or []) if t.charge_type == "On Net Total")
    for r, af in _rows(doc):
        if not flt(r.vat_percent):
            r.vat_percent = rate

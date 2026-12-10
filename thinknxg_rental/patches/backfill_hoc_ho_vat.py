import frappe
from frappe.utils import flt

from thinknxg_rental.hoc_vat import _rows, calculate_vat


def _default_vat_rate():
    tpl = frappe.db.get_value(
        "Sales Taxes and Charges Template", {"is_default": 1, "disabled": 0}, "name"
    )
    if tpl:
        rate = frappe.db.sql(
            """select sum(rate) from `tabSales Taxes and Charges`
               where parent=%s and charge_type='On Net Total'""",
            tpl,
        )[0][0]
        if flt(rate):
            return flt(rate)
    return 5.0  # GCC standard VAT fallback


def execute():
    rate = _default_vat_rate()
    for dt in ("Hire Order Contract", "Hire Order"):
        if not frappe.db.table_exists(dt):
            continue
        done = 0
        for name in frappe.get_all(dt, pluck="name"):
            doc = frappe.get_doc(dt, name)
            for row, _af in _rows(doc):
                if not flt(row.vat_percent):
                    row.vat_percent = rate
            calculate_vat(doc)
            for row, _af in _rows(doc):
                row.db_update()
            doc.db_update()   # no validate/submit side effects, works for submitted docs
            done += 1
        frappe.db.commit()
        print(f"{dt}: backfilled {done} records at VAT {rate}%")

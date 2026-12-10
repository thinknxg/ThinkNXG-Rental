["Hire Order Contract", "Hire Order"].forEach(dt => {
    frappe.ui.form.on(dt, {
        setup(frm) {
            frm.meta.fields.filter(f => f.fieldtype === "Table").forEach(t => {
                if (frappe.meta.has_field(t.options, "vat_percent")) {
                    frappe.ui.form.on(t.options, {
                        vat_percent: () => hoc_calc(cur_frm),
                        contract_amount: () => hoc_calc(cur_frm),
                        amount: () => hoc_calc(cur_frm),
                        [t.fieldname + "_remove"]: () => hoc_calc(cur_frm),
                    });
                }
            });
        },
        disc_percentage(frm) { hoc_calc(frm); },
        disc_amount(frm) { if (!flt(frm.doc.disc_percentage)) hoc_calc(frm); },
    });
});

function hoc_calc(frm) {
    const rows = [];
    frm.meta.fields.filter(f => f.fieldtype === "Table").forEach(t => {
        if (!frappe.meta.has_field(t.options, "vat_percent")) return;
        const af = ["contract_amount", "amount"].find(n => frappe.meta.has_field(t.options, n));
        if (af) (frm.doc[t.fieldname] || []).forEach(r => rows.push([r, af]));
    });
    const net = rows.reduce((s, [r, af]) => s + flt(r[af]), 0);
    const pct = flt(frm.doc.disc_percentage);
    const disc = Math.min(pct ? net * pct / 100 : flt(frm.doc.disc_amount), net);
    const ratio = net ? (net - disc) / net : 1;
    let vat = 0;
    rows.forEach(([r, af]) => { r.vat_amount = flt(r[af]) * ratio * flt(r.vat_percent) / 100; vat += r.vat_amount; });
    frm.set_value({
        net_total_before_disc: net, disc_amount: disc, net_after_disc: net - disc,
        total_vat: vat, grand_total_incl_vat: net - disc + vat,
    });
    frm.refresh_fields();
}

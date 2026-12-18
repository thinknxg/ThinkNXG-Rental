frappe.provide("thinknxg_rental");

thinknxg_rental.fetch_rental_details = function (frm, cdt, cdn, extra) {
	const row = locals[cdt][cdn];
	if (!row.item_code) return;
	frappe.call({
		method: "thinknxg_rental.services.utils.get_item_rental_details",
		args: {
			item_code: row.item_code,
			customer: frm.doc.customer,
			rate_basis: row.rate_basis || frm.doc.rate_basis,
			posting_date: frm.doc.order_date || frm.doc.contract_date,
		},
		callback(r) {
			if (!r.message) return;
			const m = r.message;
			const values = { item_name: m.item_name, uom: m.uom, rate_basis: m.rate_basis, rate: m.rate };
			(extra || []).forEach((f) => (values[f] = m[f]));
			frappe.model.set_value(cdt, cdn, values);
		},
	});
};

frappe.ui.form.on("Hire Order", {
	// the default rate basis is the basis of every row; each row then re-prices itself at its own basis (see Hire Order Item below)
	rate_basis(frm) {
		(frm.doc.items || []).forEach((d) => {
			if (d.rate_basis !== frm.doc.rate_basis) frappe.model.set_value(d.doctype, d.name, "rate_basis", frm.doc.rate_basis);
		});
		frm.refresh_field("items");
	},
	setup(frm) {
		frm.set_query("item_code", "items", () => ({ filters: { is_stock_item: 1, disabled: 0 } }));
		frm.set_query("rental_site", () => ({ filters: { customer: frm.doc.customer, disabled: 0 } }));
		frm.set_query("cost_center", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
	},
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		if (frm.doc.status === "Open") {
			frm.add_custom_button(
				__("Rental Contract"),
				() => frappe.model.open_mapped_doc({ method: "thinknxg_rental.thinknxg_rental.doctype.hire_order.hire_order.make_contract", frm }),
				__("Create")
			);
		}
		if (["Open", "Contracted"].includes(frm.doc.status)) {
			frm.add_custom_button(
				__("Material Reservation"),
				() => frappe.model.open_mapped_doc({ method: "thinknxg_rental.thinknxg_rental.doctype.hire_order.hire_order.make_reservation", frm }),
				__("Create")
			);
		}
		if (frm.doc.status === "Contracted") {
			frm.add_custom_button(__("Amendment"), () => frappe.new_doc("Hire Order Amendment", { hire_order: frm.doc.name }), __("Create"));
		}
		frm.page.set_inner_btn_group_as_primary(__("Create"));
		frm.add_custom_button(__("Revision History"), () => thinknxg_rental.show_revision_history(frm), __("View"));
		if (frm.doc.current_revision_no) frm.dashboard.add_comment(__("Revision {0} is in force ({1}). The original order is revision 0.", [frm.doc.current_revision_no, frm.doc.current_amendment]), "blue", true);
	},
});

thinknxg_rental.show_revision_history = function (frm) {
	frappe.call({ method: "thinknxg_rental.services.ho_revisions.get_history", args: { hire_order: frm.doc.name } }).then((r) => {
		const data = r.message || { revisions: [] };
		const rows = [`<tr><td>0</td><td>${frappe.utils.escape_html(frm.doc.name)}</td><td>${__("Original order")}</td><td>${frm.doc.transaction_date || ""}</td><td></td><td></td></tr>`];
		(data.revisions || []).forEach((v) => {
			const ch = (v.changes || []).map((c) => `${c.action} ${frappe.utils.escape_html(c.item_code)}: qty ${c.previous_qty || 0} → ${c.qty}, rate ${c.previous_rate || 0} → ${c.rate}`).join("<br>");
			rows.push(`<tr><td>${v.revision_no || ""}</td><td><a href="/app/hire-order-amendment/${v.name}">${v.name}</a></td><td>${v.status}</td><td>${v.effective_date}</td><td>${frappe.utils.escape_html(v.approved_by || "")}</td><td>${ch}<br>${frappe.utils.escape_html(v.amendment_reason || "")}</td></tr>`);
		});
		frappe.msgprint({ title: __("Revision History"), wide: true, message: `<table class="table table-bordered"><thead><tr><th>${__("Rev")}</th><th>${__("Document")}</th><th>${__("Status")}</th><th>${__("Effective")}</th><th>${__("Approved By")}</th><th>${__("Changes")}</th></tr></thead><tbody>${rows.join("")}</tbody></table>` });
	});
};

frappe.ui.form.on("Hire Order Item", {
	items_add(frm, cdt, cdn) {
		// a new row starts on the order's Default Rate Basis
		if (frm.doc.rate_basis) frappe.model.set_value(cdt, cdn, "rate_basis", frm.doc.rate_basis);
	},
	item_code(frm, cdt, cdn) {
		// a new row starts from the profile's damage and loss charges; once saved it keeps its own
		thinknxg_rental.fetch_rental_details(frm, cdt, cdn, ["security_deposit_rate", "replacement_value", "available_qty",
			"lost_charge", "beyond_repair_charge", "repair_charge"]);
	},
	rate_basis(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "rate", 0);
		thinknxg_rental.fetch_rental_details(frm, cdt, cdn);
	},
});

// Rate Basis Amount = Qty x Hire Rate
function nxg_rate_basis_amount(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    frappe.model.set_value(cdt, cdn, "rate_basis_amount", flt(row.qty) * flt(row.rate));
}

frappe.ui.form.on("Hire Order Item", {
    qty(frm, cdt, cdn) {
        nxg_rate_basis_amount(frm, cdt, cdn);
    },
    rate(frm, cdt, cdn) {
        nxg_rate_basis_amount(frm, cdt, cdn);
    },
});

// A user who saved their own grid columns gets the new column next to Estimated Amount, once.
frappe.ui.form.on("Hire Order", {
    onload() {
        try {
            const grid = frappe.get_user_settings("Hire Order", "GridView") || {};
            const cols = grid["Hire Order Item"];
            if (!cols || !cols.length || cols.some((c) => c.fieldname === "rate_basis_amount")) return;
            return; // replaced by the nxg_ho_cols_v2 layout below
            localStorage.setItem("nxg_ho_cols_v1", "1");
            const next = cols.slice();
            const at = next.findIndex((c) => c.fieldname === "estimated_amount");
            next.splice(at >= 0 ? at : next.length, 0, { fieldname: "rate_basis_amount", columns: 1 });
            frappe.model.user_settings.save("Hire Order", "GridView", { "Hire Order Item": next }).then(() => location.reload());
        } catch (e) {
            console.warn("Hire Order grid layout not updated", e);
        }
    },
});

// Pro Forma Invoice and money received before the contract exists (rental_pro_forma_invoice.py, services/deposits.py)
frappe.ui.form.on("Hire Order", {
	refresh(frm) {
		if (frm.doc.docstatus === 2 || frm.is_new()) return;
		frm.add_custom_button(__("Pro Forma Invoice"), () => frappe.model.open_mapped_doc({
			method: "thinknxg_rental.thinknxg_rental.doctype.rental_pro_forma_invoice.rental_pro_forma_invoice.make_from_hire_order", frm }), __("Create"));
	},
});

// Default Terms and Conditions on a new Hire Order, from the "Hire Order" Terms and Conditions record
frappe.ui.form.on("Hire Order", {
        refresh(frm) {
                if (!frm.is_new() || frm.doc.terms) return;
                frappe.db.get_value("Terms and Conditions", "Hire Order", "terms").then((r) => {
                        if (r.message && r.message.terms) {
                                frm.set_value("terms", r.message.terms);
                        }
                });
        },
});

// Hire Order items column order: Item Code, Item Name, Description, Quantity, UOM, Rate Basis, Rate, Hire Days, Rate Basis Amount, Estimated Amount.
const NXG_HO_ITEM_COLUMNS = [
    ["item_code", 90], ["item_name", 180], ["description", 300], ["qty", 80], ["uom", 70],
    ["rate_basis", 100], ["rate", 90], ["expected_hire_days", 90],
    ["rate_basis_amount", 110], ["estimated_amount", 120], ["vat_percent", 70], ["vat_amount", 90],
].map(([fieldname, width]) => ({ fieldname, width, sticky: 0 }));

frappe.ui.form.on("Hire Order", {
    onload(frm) {
        try {
            if (localStorage.getItem("nxg_ho_cols_v3") === "1") return;
            const grid = frm.fields_dict.items && frm.fields_dict.items.grid;
            if (!grid) return;
            const us = frappe.get_user_settings("Hire Order") || {};
            const gv = Object.assign({}, us.GridView || {});
            gv["Hire Order Item"] = NXG_HO_ITEM_COLUMNS;
            frappe.model.user_settings.save("Hire Order", "GridView", gv);
            if (grid.setup_user_defined_columns) grid.setup_user_defined_columns();
            if (grid.reset_grid) grid.reset_grid();
            localStorage.setItem("nxg_ho_cols_v3", "1");
        } catch (e) {
            console.warn("Hire Order grid layout not updated", e);
        }
    },
});

// Description starts as the item name when an item is picked (still editable afterwards).
frappe.ui.form.on("Hire Order Item", {
    item_code(frm, cdt, cdn) {
        const code = locals[cdt][cdn].item_code;
        if (!code) return;
        frappe.db.get_value("Item", code, "item_name").then((r) => {
            const name = r && r.message && r.message.item_name;
            const row = locals[cdt] && locals[cdt][cdn];
            if (!name || !row || row.item_code !== code) return;
            if (row.description !== name) frappe.model.set_value(cdt, cdn, "description", name);
        });
    },
});

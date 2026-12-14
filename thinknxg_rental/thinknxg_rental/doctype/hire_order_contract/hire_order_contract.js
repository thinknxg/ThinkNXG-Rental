frappe.ui.form.on("Hire Order Contract", {
	before_save(frm) {
		// materials the user left out (or deleted) stay out: the server only fills them in for a contract made through the API
		if (frm.is_new() && !(frm.doc.materials || []).length) frm.doc.skip_explode = 1;
	},
	setup(frm) {
		frm.set_query("job_type", "items", () => ({ query: "thinknxg_rental.events.job_type.job_type_query" }));
		frm.set_query("nxg_item_code", "items", () => ({ query: "thinknxg_rental.events.job_type.quotation_item_query", filters: { nxg_job_types_only: 1 } }));
		frm.set_query("item_code", "materials", () => ({ filters: { is_stock_item: 1, disabled: 0 } }));
		frm.set_query("job_type", "materials", () => ({ query: "thinknxg_rental.events.job_type.job_type_query" }));
		frm.set_query("rental_site", () => ({ filters: { customer: frm.doc.customer, disabled: 0 } }));
		frm.set_query("taxes_and_charges", () => ({ filters: { company: frm.doc.company } }));
		frm.set_query("cost_center", () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
	},
	make_jcr(frm) {
		const method = "thinknxg_rental.thinknxg_rental.doctype.hire_order_contract.hire_order_contract.make_jcr";
		frappe.model.open_mapped_doc({ method, frm });
	},
	refresh(frm) {
		const base = "thinknxg_rental.thinknxg_rental.doctype.hire_order_contract.hire_order_contract.";
		if (frm.doc.docstatus === 0) {
			frm.set_intro(
				__("Physical Rental Items are filled from the job types when you first save. Edit them to match the actual job, or rebuild them after changing the jobs.")
			);
			if (!frm.is_new()) {
				frm.add_custom_button(__("Rebuild Materials from Job Types"), () =>
					frappe.confirm(__("Replace the Physical Rental Items table with a fresh explosion of the job types?"), () =>
						frm.call("refresh_materials").then(() => frm.reload_doc())
					)
				);
			}
			return;
		}
		if (frm.doc.docstatus !== 1) return;
		const create = (label, method) =>
			frm.add_custom_button(__(label), () => frappe.model.open_mapped_doc({ method: base + method, frm }), __("Create"));
		if (frm.doc.status === "Open") create("Rental Contract", "make_rental_contract");
		create("Material Reservation", "make_reservation");
		frm.add_custom_button(__("Job Completion Report (JCR)"), () => frm.trigger("make_jcr"), __("Create"));
		// contract and excess charge per job line, up to the chosen date (month end unless changed)
		frm.add_custom_button(__("Pro Forma Invoice"), () => frappe.prompt(
			{ fieldname: "bill_upto", fieldtype: "Date", label: __("Bill Up To"), reqd: 1, default: frappe.datetime.month_end(),
				description: __("Contract charges that fall due and excess days up to this date") },
			(v) => frappe.model.open_mapped_doc({ method: "thinknxg_rental.thinknxg_rental.doctype.rental_pro_forma_invoice.rental_pro_forma_invoice.make_from_hire_order_contract", frm, args: { bill_upto: v.bill_upto } }),
			__("Pro Forma Invoice")), __("Create"));
		frm.page.set_inner_btn_group_as_primary(__("Create"));
		nxg_amendment_buttons(frm);
	},
});

// amendments (revisions) of the contract: the original lines are never edited, each approved amendment is a new revision
const NXG_AMD = "thinknxg_rental.services.hoc_revisions.";

function nxg_amendment_buttons(frm) {
	const group = __("Amendments");
	frm.add_custom_button(__("Create Amendment"), () => frappe.new_doc("Hire Order Contract Amendment", { hire_order_contract: frm.doc.name }), group);
	frm.add_custom_button(__("Amendment History"), () => frappe.set_route("List", "Hire Order Contract Amendment", { hire_order_contract: frm.doc.name }), group);
	frm.add_custom_button(__("Current Approved Revision"), () =>
		frappe.call({ method: NXG_AMD + "get_current_lines", args: { hire_order_contract: frm.doc.name, as_of: frappe.datetime.get_today() } }).then((r) => {
			const rows = (r.message || []).map((l) => `<tr><td>${frappe.utils.escape_html(l.job_type_name || l.job_type)}</td><td>${frappe.utils.escape_html(l.location || "")}</td>
				<td class="text-right">${flt(l.qty)}</td><td class="text-right">${l.included_days}</td><td class="text-right">${format_currency(l.contract_rate)}</td>
				<td class="text-right">${format_currency(l.excess_rate)}</td><td class="text-right">${l.revision_no}</td><td class="text-right">${flt(l.reported_qty || 0)}</td></tr>`).join("");
			frappe.msgprint({ title: __("Current Approved Revision"), wide: true, message: `<table class="table table-bordered"><thead><tr><th>${__("Job Type")}</th><th>${__("Location")}</th>
				<th>${__("Qty")}</th><th>${__("Included Days")}</th><th>${__("Contract Rate")}</th><th>${__("Excess Rate")}</th><th>${__("Revision")}</th><th>${__("Reported")}</th></tr></thead><tbody>${rows}</tbody></table>` });
		}), group);
	frm.add_custom_button(__("Compare Revisions"), () => {
		const d = new frappe.ui.Dialog({ title: __("Compare Revisions"), fields: [
			{ fieldname: "a", fieldtype: "Int", label: __("From Revision"), default: 0, reqd: 1, description: __("0 is the original contract") },
			{ fieldname: "b", fieldtype: "Int", label: __("To Revision"), description: __("Blank for the latest") }],
			primary_action_label: __("Compare"), primary_action(v) {
				frappe.call({ method: NXG_AMD + "compare_revisions", args: { hire_order_contract: frm.doc.name, revision_a: v.a, revision_b: v.b } }).then((r) => {
					d.hide();
					frappe.msgprint({ title: __("Revision {0} to {1}", [v.a, v.b == null ? __("latest") : v.b]), wide: true, message: nxg_comparison_html(r.message) });
				});
			} });
		d.show();
	}, group);
	frm.add_custom_button(__("Job Completion Report (current revision)"), () => frm.trigger("make_jcr"), group);
}

function nxg_comparison_html(data) {
	const f = ["qty", "included_days", "contract_rate", "excess_rate"];
	const cell = (x, y, k) => (x ? flt(x[k]) : "-") + (y && x && flt(x[k]) !== flt(y[k]) ? ` &rarr; <b>${flt(y[k])}</b>` : "");
	const rows = ((data || {}).rows || []).map((r) => `<tr class="${(r.changed || []).length ? "" : "text-muted"}"><td>${frappe.utils.escape_html(r.job_type_name || "")}</td>
		<td>${frappe.utils.escape_html(r.location || "")}</td>${f.map((k) => `<td class="text-right">${cell(r.a, r.b, k)}</td>`).join("")}
		<td>${(r.changed || []).map((c) => __(c)).join(", ")}</td></tr>`).join("");
	return `<table class="table table-bordered"><thead><tr><th>${__("Job Type")}</th><th>${__("Location")}</th><th>${__("Qty")}</th><th>${__("Included Days")}</th>
		<th>${__("Contract Rate")}</th><th>${__("Excess Rate")}</th><th>${__("Changed")}</th></tr></thead><tbody>${rows}</tbody></table>`;
}

frappe.ui.form.on("Hire Order Contract Item", {
	qty: (frm, cdt, cdn) => set_contract_amount(cdt, cdn),
	contract_rate: (frm, cdt, cdn) => set_contract_amount(cdt, cdn),
});

function set_contract_amount(cdt, cdn) {
	const d = locals[cdt][cdn];
	frappe.model.set_value(cdt, cdn, "contract_amount", flt(d.qty) * (cint(d.nxg_duration) || 1) * flt(d.contract_rate));
}

// Physical Rental Items (Materials): Job Type, Rental Item and Qty Per Job are editable and are filled
// from the job type's rental items on the Item master. Total Qty follows Qty Per Job.
function nxg_job_type_items(job_type) {
        if (!job_type) return Promise.resolve([]);
        return frappe.db.get_doc("Job Type", job_type).then((doc) => doc.rental_items || []).catch(() => []);
}

function nxg_fill_material(row, c) {
        Object.assign(row, { item_code: c.item_code, item_name: c.item_name, uom: c.uom, qty_per_job: flt(c.qty), qty: flt(c.qty) });
}

frappe.ui.form.on("Hire Order Contract Material", {
        job_type(frm, cdt, cdn) {
                const row = locals[cdt][cdn];
                nxg_job_type_items(row.job_type).then((list) => {
                        if (!list.length) return;
                        const match = list.find((c) => c.item_code === row.item_code);
                        if (match) {
                                // the row's item belongs to this job type: only fetch its quantity
                                row.qty_per_job = flt(match.qty);
                                row.qty = flt(match.qty);
                        } else {
                                nxg_fill_material(row, list[0]);
                                const present = new Set((frm.doc.materials || []).filter((m) => m.job_type === row.job_type).map((m) => m.item_code));
                                list.slice(1).forEach((c) => {
                                        if (present.has(c.item_code)) return;
                                        const child = frm.add_child("materials");
                                        child.job_type = row.job_type;
                                        nxg_fill_material(child, c);
                                });
                        }
                        frm.refresh_field("materials");
                });
        },
        item_code(frm, cdt, cdn) {
                const row = locals[cdt][cdn];
                nxg_job_type_items(row.job_type).then((list) => {
                        const match = list.find((c) => c.item_code === row.item_code);
                        if (!match) return;
                        row.qty_per_job = flt(match.qty);
                        row.qty = flt(match.qty);
                        frm.refresh_field("materials");
                });
        },
        qty_per_job(frm, cdt, cdn) {
                frappe.model.set_value(cdt, cdn, "qty", flt(locals[cdt][cdn].qty_per_job));
        },
});


// Default grid columns for the contract items: quotation details first, then the two charges users must fill.
const NXG_HOC_ITEM_COLUMNS = [
    ["nxg_item_code", 100], ["job_type_name", 160], ["description", 300], ["nxg_uom", 80],
    ["nxg_length", 80], ["nxg_breadth", 80], ["nxg_height", 80], ["nxg_duration", 80],
    ["qty", 80], ["included_days", 100], ["contract_rate", 110], ["contract_amount", 120],
];

function nxg_apply_default_item_columns(frm) {
    const grid = frm.fields_dict.items && frm.fields_dict.items.grid;
    if (!grid) return;
    const flag = "nxg_hoc_item_cols_v5";
    try {
        if (localStorage.getItem(flag) === "1") return;
    } catch (e) {}
    const cols = NXG_HOC_ITEM_COLUMNS.map(([fieldname, width]) => ({ fieldname, width, sticky: 0 }));
    const us = frappe.get_user_settings("Hire Order Contract") || {};
    const gv = Object.assign({}, us.GridView || {});
    gv["Hire Order Contract Item"] = cols;
    frappe.model.user_settings.save("Hire Order Contract", "GridView", gv);
    if (grid.setup_user_defined_columns) grid.setup_user_defined_columns();
    if (grid.reset_grid) grid.reset_grid();
    try {
        localStorage.setItem(flag, "1");
    } catch (e) {}
}

frappe.ui.form.on("Hire Order Contract", {
    onload(frm) {
        frm.$wrapper.addClass("nxg-hoc-form");
        nxg_apply_default_item_columns(frm);
    },
    refresh(frm) {
        frm.$wrapper.addClass("nxg-hoc-form");
        nxg_apply_default_item_columns(frm);
    },
});

// Quantity = Length x Breadth x Height (as on the Quotation); No. of Jobs follows the Quantity.
function nxg_dimension_qty(cdt, cdn) {
    const row = locals[cdt][cdn];
    const length = flt(row.nxg_length), breadth = flt(row.nxg_breadth), height = flt(row.nxg_height);
    if (!(length && breadth && height)) return;
    frappe.model.set_value(cdt, cdn, "nxg_qty", flt(length * breadth * height, precision("nxg_qty", row)));
}

frappe.ui.form.on("Hire Order Contract Item", {
    nxg_length: (frm, cdt, cdn) => nxg_dimension_qty(cdt, cdn),
    nxg_breadth: (frm, cdt, cdn) => nxg_dimension_qty(cdt, cdn),
    nxg_height: (frm, cdt, cdn) => nxg_dimension_qty(cdt, cdn),
    nxg_qty: (frm, cdt, cdn) => {
        const row = locals[cdt][cdn];
        if (flt(row.nxg_qty) > 0) frappe.model.set_value(cdt, cdn, "qty", flt(row.nxg_qty));
    },
});

// Contract Amount = No. of Jobs x Rotation x Contract Charge: recalculate when Rotation changes.
frappe.ui.form.on("Hire Order Contract Item", {
    nxg_duration: (frm, cdt, cdn) => set_contract_amount(cdt, cdn),
});

// Totals follow the lines live in the form (the server recalculates them again on save).
function nxg_update_totals(frm) {
    let jobs = 0, amount = 0;
    (frm.doc.items || []).forEach((d) => {
        jobs += flt(d.qty);
        amount += flt(d.qty) * (cint(d.nxg_duration) || 1) * flt(d.contract_rate);
    });
    if (flt(frm.doc.total_jobs) !== jobs) frm.set_value("total_jobs", jobs);
    if (flt(frm.doc.total_contract_amount) !== amount) frm.set_value("total_contract_amount", amount);
}

frappe.ui.form.on("Hire Order Contract Item", {
    qty: (frm) => nxg_update_totals(frm),
    contract_rate: (frm) => nxg_update_totals(frm),
    nxg_duration: (frm) => nxg_update_totals(frm),
});

frappe.ui.form.on("Hire Order Contract", {
    items_remove: (frm) => nxg_update_totals(frm),
});

// Increase Quantity: the client's PO amendment on a submitted contract (logged on the contract)
frappe.ui.form.on("Hire Order Contract", {
        refresh(frm) {
                if (frm.doc.docstatus !== 1 || !["System Manager", "Rental Manager"].some((r) => frappe.user.has_role(r))) return;
                frm.add_custom_button(__("Increase Quantity"), () => {
                        const opts = (frm.doc.items || []).map((d) => ({
                                value: d.name,
                                label: `${d.job_type_name || d.job_type}${d.location ? " @ " + d.location : ""} (${flt(d.qty)} now)`,
                        }));
                        frappe.prompt(
                                [
                                        { fieldname: "line", fieldtype: "Select", label: __("Job Line"), options: opts, reqd: 1 },
                                        { fieldname: "qty", fieldtype: "Float", label: __("New No. of Jobs"), reqd: 1 },
                                        { fieldname: "reason", fieldtype: "Small Text", label: __("Reason (e.g. amended PO no.)"), reqd: 1 },
                                ],
                                (v) => {
                                        frappe.call({
                                                method: "thinknxg_rental.thinknxg_rental.doctype.hire_order_contract.hire_order_contract.increase_quantity",
                                                args: { hire_order_contract: frm.doc.name, contract_item: v.line, new_qty: v.qty, reason: v.reason },
                                                freeze: true,
                                        }).then(() => frm.reload_doc());
                                },
                                __("Increase Quantity"),
                                __("Update")
                        );
                }, __("Actions"));
        },
});

// Item Code column on contract job rows shows only the code (e.g. SER-01), not "SER-01: Labour Cost".
(function () {
    const prev = frappe.form.link_formatters["Item"];
    frappe.form.link_formatters["Item"] = function (value, doc, docfield) {
        if (doc && (doc.doctype === "Quotation Item" || doc.doctype === "Hire Order Contract Item")) return value;
        return prev ? prev(value, doc, docfield) : value;
    };
})();

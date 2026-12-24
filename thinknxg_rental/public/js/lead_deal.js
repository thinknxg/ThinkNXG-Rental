frappe.ui.form.on("Lead", {
	setup(frm) {
		// Existing customer: search by customer name only
		frm.set_query("customer", () => ({ query: "thinknxg_rental.services.lead_fields.customer_name_search" }));
		nxg_lead_item_query(frm);
	},
	deal_type(frm) { nxg_lead_item_query(frm); },
	refresh(frm) {
		nxg_site_defaults(frm);
		if (frm.is_new() && frm.doc.lead_owner && !frm.doc.nxg_tender_assignee) frm.set_value("nxg_tender_assignee", frm.doc.lead_owner);
		if (frm.is_new() || frm.doc.docstatus !== 0 || !frm.doc.deal_type) return;
		frm.add_custom_button(__("Quotation"), () => {
			frappe.model.open_mapped_doc({
				method: "thinknxg_rental.services.deal_flow.make_quotation_from_lead",
				frm,
			});
		}, __("Create"));
		frm.page.set_inner_btn_group_as_primary(__("Create"));
	},
	customer(frm) {
		if (!frm.doc.customer) return;
		// Existing customer: fill the organization, address and primary contact details
		frappe.call({
			method: "thinknxg_rental.services.lead_fields.get_customer_details",
			args: { customer: frm.doc.customer },
		}).then((r) => {
			const d = r.message || {};
			Object.keys(d).forEach((k) => { if (d[k]) frm.set_value(k, d[k]); });
		});
	},
	lead_owner(frm) {
		if (frm.doc.lead_owner && !frm.doc.nxg_tender_assignee) frm.set_value("nxg_tender_assignee", frm.doc.lead_owner);
	},
	nxg_required_from(frm) { nxg_lead_hire_days(frm); },
	nxg_expected_return_date(frm) { nxg_lead_hire_days(frm); },
	validate(frm) {
		if (frm.doc.nxg_required_from && frm.doc.nxg_expected_return_date && frm.doc.nxg_expected_return_date < frm.doc.nxg_required_from) {
			frappe.throw(__("Expected Return Date cannot be before Required From."));
		}
	},
});

function nxg_lead_hire_days(frm) {
	const a = frm.doc.nxg_required_from, b = frm.doc.nxg_expected_return_date;
	frm.set_value("nxg_hire_period_days", a && b ? Math.max(frappe.datetime.get_diff(b, a) + 1, 0) : 0);
}

// New Rental Site made from the Lead's Rental Site field: the Lead's Customer, Company and Project are filled in.
function nxg_site_defaults(frm) {
	const df = frm.fields_dict.rental_site && frm.fields_dict.rental_site.df;
	if (!df) return; // field not created yet (migrate pending)
	df.get_route_options_for_new_doc = (field) => {
		const doc = ((field && field.frm) || frm).doc;
		frappe.flags.nxg_site_from_lead = { lead: doc.name, at: Date.now() };  // Rental Site goes back to this Lead after save
		const values = {};
		if (doc.customer) values.customer = doc.customer;
		if (doc.company) values.company = doc.company;
		if (doc.project) values.project = doc.project;
		return values;
	};
}

// Items: the same search as the Quotation's (sales items; Job Types only for a Hire Order Contract, never for other deals).
function nxg_lead_item_query(frm) {
	if (!frm.fields_dict.items) return; // field not created yet (migrate pending)
	frm.set_query("item_code", "items", (doc) => {
		const filters = { is_sales_item: 1, has_variants: 0 };
		if (doc.customer) filters.customer = doc.customer;
		if (doc.deal_type === "Hire Order Contract") filters.nxg_job_types_only = 1;
		return { query: "thinknxg_rental.events.job_type.quotation_item_query", filters };
	});
}

// Material Hire rows follow the Lead's Default Rate Basis and Hire Period (Days), as on the Hire Order: changing either one
// updates the rows, and a new row starts on them. A row can still be changed by hand afterwards.
function nxg_lead_apply_to_rows(frm, only_blank) {
	if (frm.doc.deal_type !== "Material Hire") return;
	(frm.doc.items || []).forEach((row) => {
		if (frm.doc.nxg_default_rate_basis && (!only_blank || !row.nxg_rate_basis)) frappe.model.set_value(row.doctype, row.name, "nxg_rate_basis", frm.doc.nxg_default_rate_basis);
		if (frm.doc.nxg_hire_period_days && (!only_blank || !row.nxg_hire_days)) frappe.model.set_value(row.doctype, row.name, "nxg_hire_days", frm.doc.nxg_hire_period_days);
	});
}

frappe.ui.form.on("Lead", {
	nxg_default_rate_basis(frm) {
		if (frm.doc.deal_type !== "Material Hire") return;
		(frm.doc.items || []).forEach((row) => frappe.model.set_value(row.doctype, row.name, "nxg_rate_basis", frm.doc.nxg_default_rate_basis || ""));
	},
	nxg_hire_period_days(frm) { nxg_lead_apply_to_rows(frm, false); },
	deal_type(frm) { nxg_lead_apply_to_rows(frm, true); },
});

frappe.ui.form.on("Lead Item", {
	items_add(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (frm.doc.deal_type !== "Material Hire") return;
		if (frm.doc.nxg_default_rate_basis) frappe.model.set_value(cdt, cdn, "nxg_rate_basis", frm.doc.nxg_default_rate_basis);
		if (frm.doc.nxg_hire_period_days) frappe.model.set_value(cdt, cdn, "nxg_hire_days", frm.doc.nxg_hire_period_days);
	},
	item_code(frm, cdt, cdn) {
		if (frm.doc.deal_type !== "Material Hire") return;
		const row = locals[cdt][cdn];
		if (!row.nxg_rate_basis && frm.doc.nxg_default_rate_basis) frappe.model.set_value(cdt, cdn, "nxg_rate_basis", frm.doc.nxg_default_rate_basis);
		if (!row.nxg_hire_days && frm.doc.nxg_hire_period_days) frappe.model.set_value(cdt, cdn, "nxg_hire_days", frm.doc.nxg_hire_period_days);
	},
});

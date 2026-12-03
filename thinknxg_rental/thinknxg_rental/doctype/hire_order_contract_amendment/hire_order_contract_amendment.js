const AMD = "thinknxg_rental.thinknxg_rental.doctype.hire_order_contract_amendment.hire_order_contract_amendment.";

frappe.ui.form.on("Hire Order Contract Amendment", {
	setup(frm) {
		frm.set_query("hire_order_contract", () => ({ filters: { docstatus: 1 } }));
		frm.set_query("rental_site", () => ({ filters: { customer: frm.doc.customer, disabled: 0 } }));
		frm.set_query("job_type", "job_lines", () => ({ query: "thinknxg_rental.events.job_type.job_type_query" }));
	},
	refresh(frm) {
		const act = (label, method, args, confirm) =>
			frm.add_custom_button(__(label), () => {
				const run = () => frappe.call({ method: AMD + method, args: { name: frm.doc.name, ...args }, freeze: true }).then(() => frm.reload_doc());
				confirm ? frappe.confirm(__(confirm), run) : run();
			}, __("Actions"));
		const reason = (label, method) =>
			frm.add_custom_button(__(label), () => frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
				(v) => frappe.call({ method: AMD + method, args: { name: frm.doc.name, reason: v.reason }, freeze: true }).then(() => frm.reload_doc())), __("Actions"));
		if (!frm.is_new() && frm.doc.docstatus === 0) {
			if (["Draft", "Rejected"].includes(frm.doc.status)) act("Send for Approval", "submit_for_approval");
			if (frm.doc.status === "Pending Approval") {
				act("Recall", "recall");
				act("Approve", "approve", {}, "Approve this amendment? It becomes a new revision of the contract.");
				reason("Reject", "reject");
			}
		}
		if (frm.doc.docstatus === 1 && frm.doc.status !== "Cancelled") reason("Cancel Amendment", "cancel_amendment");
		if (frm.doc.docstatus === 0 && frm.doc.hire_order_contract && ["Draft", "Rejected"].includes(frm.doc.status || "Draft")) {
			frm.add_custom_button(__("Load Job Line"), () => nxg_load_line(frm));
		}
		nxg_render_comparison(frm);
	},
	hire_order_contract(frm) {
		if (frm.doc.hire_order_contract) frappe.db.get_value("Hire Order Contract", frm.doc.hire_order_contract, ["customer", "company", "project", "rental_site", "customer_reference"]).then((r) => frm.set_value(r.message || {}));
	},
});

function nxg_load_line(frm) {
	frappe.call({ method: "thinknxg_rental.services.hoc_revisions.get_current_lines", args: { hire_order_contract: frm.doc.hire_order_contract, as_of: frm.doc.effective_date || frappe.datetime.get_today() } }).then((r) => {
		const lines = (r.message || []).filter((l) => !l.cancelled);
		const d = new frappe.ui.Dialog({ title: __("Load Job Line"), fields: [{ fieldname: "key", fieldtype: "Select", label: __("Job Line"), reqd: 1,
			options: lines.map((l) => ({ value: l.key, label: `${l.job_type_name || l.job_type} @ ${l.location || ""} (${flt(l.qty)})` })) }],
			primary_action_label: __("Add"), primary_action(v) {
				const l = lines.find((x) => x.key === v.key);
				const row = frm.add_child("job_lines", { action: "MODIFY", contract_line: l.key, job_type: l.job_type, job_type_name: l.job_type_name, location: l.location,
					qty: l.qty, included_days: l.included_days, contract_rate: l.contract_rate, excess_rate_basis: l.excess_rate_basis, excess_rate: l.excess_rate, rotations: l.nxg_duration });
				frm.refresh_field("job_lines"); d.hide();
			} });
		d.show();
	});
}

// before / after, side by side, from the lines on the form (the server fills "before" on save)
function nxg_render_comparison(frm) {
	const fld = frm.fields_dict.comparison;
	if (!fld) return;
	const fields = [["qty", "qty_before", "Qty"], ["included_days", "included_days_before", "Included Days"], ["contract_rate", "rate_before", "Contract Rate"], ["excess_rate", "excess_rate_before", "Excess Rate"]];
	const rows = (frm.doc.job_lines || []).map((l) => {
		const cells = l.action === "ADD" ? fields.map(([a]) => `<td class="text-right"><b>${flt(l[a])}</b></td><td></td>`).join("")
			: fields.map(([a, b]) => { const changed = flt(l[a]) !== flt(l[b]) && l.action !== "CANCEL";
				return `<td class="text-right text-muted">${flt(l[b])}</td><td class="text-right">${changed ? `<b>${flt(l[a])}</b>` : flt(l[a])}</td>`; }).join("");
		return `<tr><td>${__(l.action)}</td><td>${frappe.utils.escape_html(l.job_type_name || l.job_type || "")}</td>${l.action === "ADD" ? cells.replace(/<td class="text-right"><b>/g, '<td class="text-right"><b>') : cells}</tr>`;
	}).join("");
	const head = fields.map(([, , t]) => `<th colspan="2" class="text-center">${__(t)}<br><small class="text-muted">${__("Before")} / ${__("After")}</small></th>`).join("");
	fld.$wrapper.html(rows ? `<table class="table table-bordered"><thead><tr><th>${__("Action")}</th><th>${__("Job Type")}</th>${head}</tr></thead><tbody>${rows}</tbody></table>` : "");
}

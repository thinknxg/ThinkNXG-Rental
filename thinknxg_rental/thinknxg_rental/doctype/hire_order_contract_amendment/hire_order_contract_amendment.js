const HOCA = "thinknxg_rental.thinknxg_rental.doctype.hire_order_contract_amendment.hire_order_contract_amendment.";

frappe.ui.form.on("Hire Order Contract Amendment", {
	setup(frm) {
		frm.set_query("hire_order_contract", () => ({ filters: { docstatus: 1, status: ["!=", "Cancelled"] } }));
		frm.set_query("hoc_line", "lines", () => ({ query: HOCA + "hoc_line_query", filters: { hire_order_contract: frm.doc.hire_order_contract } }));
		frm.set_query("job_type", "lines", () => ({ query: "thinknxg_rental.events.job_type.job_type_query" }));
	},
	refresh(frm) {
		const call = (method, args, done) => frappe.call({ method: HOCA + method, args: Object.assign({ name: frm.doc.name }, args || {}), freeze: true }).then(() => (done || (() => frm.reload_doc()))());
		const status = frm.doc.status;
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			if (status === "Draft") {
				frm.add_custom_button(__("Send for Approval"), () => call("submit_for_approval"));
				frm.page.set_primary_action(__("Send for Approval"), () => frm.save().then(() => call("submit_for_approval")));
			}
			if (status === "Pending Approval" && frappe.user.has_role(["Rental Manager", "System Manager"])) {
				frm.add_custom_button(__("Approve"), () => frappe.confirm(__("Approve this amendment? It applies from {0}.", [frappe.datetime.str_to_user(frm.doc.effective_date)]), () => call("approve")));
				frm.add_custom_button(__("Reject"), () => frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }, (v) => call("reject", { reason: v.reason }), __("Reject Amendment")));
			}
			if (["Draft", "Pending Approval"].includes(status) && frappe.user.has_role(["Rental Manager", "System Manager"])) {
				frm.add_custom_button(__("Cancel Amendment"), () => frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Cancellation Reason"), reqd: 1 }, (v) => call("cancel_amendment", { reason: v.reason }), __("Cancel Amendment")), __("Actions"));
			}
		}
		if (frm.doc.docstatus === 0 && status === "Draft") {
			frm.add_custom_button(__("Load Job Lines"), () => {
				if (!frm.doc.hire_order_contract) return frappe.msgprint(__("Select the Hire Order Contract first"));
				frappe.call({ method: HOCA + "load_job_lines", args: { hire_order_contract: frm.doc.hire_order_contract } }).then((r) => {
					(r.message || []).forEach((l) => {
						if ((frm.doc.lines || []).some((x) => x.hoc_line === l.hoc_line)) return;
						Object.assign(frm.add_child("lines"), l);
					});
					frm.refresh_field("lines");
					frm.dirty();
					frappe.show_alert({ message: __("Delete the lines that do not change, then edit the Revised columns."), indicator: "blue" });
				});
			});
		}
		if (frm.doc.docstatus === 1) {
			if (["Approved", "Effective", "Superseded"].includes(status) && frappe.user.has_role(["Rental Manager", "System Manager"])) {
				frm.add_custom_button(__("Cancel Amendment"), () => frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Cancellation Reason"), reqd: 1 }, (v) => call("cancel_amendment", { reason: v.reason }), __("Cancel Amendment")), __("Actions"));
			}
			if (status === "Effective") {
				frm.add_custom_button(__("Job Completion Report"), () => frappe.model.open_mapped_doc({
					method: "thinknxg_rental.thinknxg_rental.doctype.hire_order_contract.hire_order_contract.make_jcr",
					source_name: frm.doc.hire_order_contract, args: { amendment: frm.doc.name } }), __("Create"));
			}
			frm.add_custom_button(__("Hire Order Contract"), () => frappe.set_route("Form", "Hire Order Contract", frm.doc.hire_order_contract), __("View"));
		}
		const colour = { Draft: "gray", "Pending Approval": "orange", Approved: "blue", Effective: "green", Superseded: "gray", Rejected: "red", Cancelled: "red" }[status];
		if (!frm.is_new()) frm.page.set_indicator(__(status), colour || "gray");
		if (status === "Approved") frm.set_intro(__("Approved. It becomes Effective on {0}.", [frappe.datetime.str_to_user(frm.doc.effective_date)]), "blue");
		if (status === "Rejected") frm.set_intro(__("Rejected: {0}", [frm.doc.rejection_reason || ""]), "red");
	},
	hire_order_contract(frm) {
		frm.clear_table("lines");
		frm.refresh_field("lines");
	},
});

frappe.ui.form.on("HOC Amendment Job Line", {
	amendment_action(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.amendment_action === "ADD") frappe.model.set_value(cdt, cdn, "hoc_line", null);
	},
	hoc_line(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.hoc_line || !frm.doc.hire_order_contract) return;
		frappe.call({ method: HOCA + "load_job_lines", args: { hire_order_contract: frm.doc.hire_order_contract } }).then((r) => {
			const l = (r.message || []).find((x) => x.hoc_line === row.hoc_line);
			if (l) Object.assign(row, l, { amendment_action: row.amendment_action, name: row.name, idx: row.idx });
			frm.refresh_field("lines");
		});
	},
});

frappe.ui.form.on("Hire Order Amendment", {
	refresh(frm) {
		const call = (method, args) => frappe.call({ method: "thinknxg_rental.thinknxg_rental.doctype.hire_order_amendment.hire_order_amendment." + method, args: Object.assign({ name: frm.doc.name }, args || {}), freeze: true }).then(() => frm.reload_doc());
		const asking = (method, label) => frappe.prompt({ fieldname: "reason", label: __("Reason"), fieldtype: "Small Text", reqd: 1 }, (v) => call(method, { reason: v.reason }), label);
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			if (["Draft", "Rejected"].includes(frm.doc.status)) frm.add_custom_button(__("Submit for Approval"), () => frm.save().then(() => call("submit_for_approval"))).addClass("btn-primary");
			if (frm.doc.status === "Pending Approval") {
				frm.add_custom_button(__("Recall"), () => call("recall"));
				if (frappe.user.has_role(["Rental Manager", "System Manager"])) {
					frm.add_custom_button(__("Approve"), () => call("approve")).addClass("btn-primary");
					frm.add_custom_button(__("Reject"), () => asking("reject", __("Reject Revision")));
				}
				frm.disable_form();
			}
		}
		if (frm.doc.docstatus === 1 && !frm.doc.applied_on && frappe.user.has_role(["Rental Manager", "System Manager"])) frm.add_custom_button(__("Cancel Revision"), () => asking("cancel_amendment", __("Cancel Revision")));
		if (frm.doc.rental_contract) frm.add_custom_button(__("Rental Contract"), () => frappe.set_route("Form", "Rental Contract", frm.doc.rental_contract), __("View"));
		if (frm.doc.hire_order) frm.add_custom_button(__("Hire Order"), () => frappe.set_route("Form", "Hire Order", frm.doc.hire_order), __("View"));
		frm.set_df_property("items", "cannot_delete_rows", 1);
		if (frm.doc.docstatus === 0) frm.dashboard.set_headline(__("Change only what differs. The whole order is shown; rows you leave alone stay as they are."));
	},
	hire_order(frm) {
		if (!frm.doc.hire_order || frm.doc.items?.length) return;
		frappe.call({ method: "thinknxg_rental.services.ho_revisions.make_amendment", args: { source_name: frm.doc.hire_order } }).then((r) => {
			const d = r.message || {};
			["customer_reference", "customer_reference_date", "expected_return_date", "billing_cycle", "payment_terms_template", "taxes_and_charges", "apply_discount_on", "disc_percentage", "disc_amount", "remarks", "effective_date", "rental_contract", "base_revision"].forEach((f) => frm.set_value(f, d[f]));
			frm.clear_table("items");
			(d.items || []).forEach((row) => frm.add_child("items", row));
			frm.refresh_field("items");
		});
	},
});

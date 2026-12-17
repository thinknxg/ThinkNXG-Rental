frappe.ui.form.on("Hire Off-Hire Note", {
	setup(frm) {
		const base = "thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note.";
		// one search for both fields: Customer Reference / LPO, Customer, Rental Site, Project, Hire Order or Rental Contract
		frm.set_query("hire_order", () => ({ query: base + "search_hire_orders", filters: { company: frm.doc.company } }));
		frm.set_query("rental_contract", () => ({ query: base + "search_open_contracts", filters: { company: frm.doc.company } }));
		// own material: an own rental warehouse or the inspection warehouse; cross hire: a cross hire warehouse
		Promise.all([thinknxg_rental.rental_warehouses(), frappe.db.get_single_value("Rental Settings", "inspection_warehouse")]).then(([list, inspection]) => {
			const of = (kind) => list.filter((w) => w.category === kind).map((w) => w.warehouse);
			frm.set_query("target_warehouse", "items", (doc, cdt, cdn) => {
				const cross = locals[cdt][cdn].ownership === "Cross Hire";
				return { filters: { name: ["in", cross ? of("Cross Hire") : of("Own").concat(inspection ? [inspection] : [])], company: frm.doc.company } };
			});
			frm.set_query("return_to_warehouse", "items", () => ({ filters: { name: ["in", of("Own")], company: frm.doc.company } }));
			frm.set_query("delivered_from", "items", () => ({ filters: { name: ["in", list.map((w) => w.warehouse)] } }));
		});
	},
	refresh(frm) {
		const base = "thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note.";
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Get Items at Site"), () => frm.trigger("get_items"));
		}
		if (frm.doc.docstatus !== 1) return;
		if (frm.doc.inspection_status === "Pending") {
			frm.add_custom_button(__("Return Inspection"), () => frappe.model.open_mapped_doc({ method: base + "make_inspection", frm }), __("Create"));
		} else {
			frm.add_custom_button(__("Damage Settlement"), () => frappe.model.open_mapped_doc({ method: base + "make_damage_settlement", frm }), __("Create"));
		}
		// excess material: return it to the customer, or settle outstanding material against it
		const rental = "thinknxg_rental.thinknxg_rental.doctype.";
		if (flt(frm.doc.total_excess_qty) > 0 && !["Settled", "Cancelled"].includes(frm.doc.excess_status)) {
			frm.add_custom_button(__("Excess Material Return"), () => frappe.model.open_mapped_doc({
				method: rental + "excess_material_return_note.excess_material_return_note.make_from_off_hire", frm }), __("Create"));
		}
		frm.add_custom_button(__("Dismantling Entry"), () => frappe.model.open_mapped_doc({
			method: rental + "dismantling_entry.dismantling_entry.make_from_off_hire", frm }), __("Create"));
		if (flt(frm.doc.total_excess_qty) > 0 && !["Settled", "Cancelled"].includes(frm.doc.excess_status)) {
			frm.add_custom_button(__("Excess Material Abandonment"), () => frappe.model.open_mapped_doc({
				method: rental + "excess_material_abandonment.excess_material_abandonment.make_from_off_hire", frm }), __("Create"));
		}
		if (flt(frm.doc.total_excess_qty) > 0) {
			frm.add_custom_button(__("Excess Material Register"), () =>
				frappe.set_route("List", "Excess Material Register", { hire_off_hire_note: frm.doc.name }), __("View"));
			frm.add_custom_button(__("Adjustment History"), () => thinknxg_rental.excess_history({ hire_off_hire_note: frm.doc.name }), __("View"));
		}
		frm.page.set_inner_btn_group_as_primary(__("Create"));
	},
	// one tick for a return that came back entirely in good condition: every row is marked inspected, nothing repairable or beyond repair
	all_returned_good(frm) {
		const on = frm.doc.all_returned_good ? 1 : 0;
		(frm.doc.items || []).forEach((d) => {
			const values = { inspection_completed: on };
			if (on) Object.assign(values, { repairable_qty: 0, beyond_repair_qty: 0 });
			frappe.model.set_value(d.doctype, d.name, values);
		});
		frm.refresh_field("items");
	},
	// picking a Hire Order selects its contract; the contract handler below then fills customer, reference, site, project and the items
	hire_order(frm) {
		if (!frm.doc.hire_order || frm.__hire_order_from_contract) return;
		frappe.call({
			method: "thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note.get_contract_of_hire_order",
			args: { hire_order: frm.doc.hire_order },
			callback(r) {
				if (r.message && r.message !== frm.doc.rental_contract) {
					frm.clear_table("items");
					frm.set_value("rental_contract", r.message);
				}
			},
		});
	},
	rental_contract(frm) {
		if (!frm.doc.rental_contract) return;
		frm.__hire_order_from_contract = true;
		frappe.db.get_value("Rental Contract", frm.doc.rental_contract, ["hire_order", "customer_reference"]).then((r) => {
			if (r.message) { frm.set_value("hire_order", r.message.hire_order); frm.set_value("customer_reference", r.message.customer_reference); }
			frm.__hire_order_from_contract = false;
		});
		frappe.db.get_value("Rental Contract", frm.doc.rental_contract, "grace_days").then((r) => {
			frm.set_value("grace_days", (r.message && r.message.grace_days) || 0);
		});
		if (!(frm.doc.items || []).some((d) => d.item_code)) frm.trigger("get_items");
	},
	get_items(frm) {
		if (!frm.doc.rental_contract) return frappe.msgprint(__("Select a Rental Contract first"));
		frappe.call({
			method: "thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note.get_items_at_site",
			args: { rental_contract: frm.doc.rental_contract },
			callback(r) {
				frm.clear_table("items");
				(r.message || []).forEach((row) => frm.add_child("items", row));
				frm.refresh_field("items");
			},
		});
	},
});

// Received: everything that physically came back. The server splits it into Returned (up to what is at
// site) and Excess (the rest) when the note is saved; shown here as a preview for a single row.
// Returned = Good + Repairable + Beyond Repair. Repairable and Beyond Repair are part of Returned, never added to it.
thinknxg_rental.off_hire_good = function (frm, cdt, cdn) {
	const d = locals[cdt][cdn];
	const good = flt(d.returned_qty) - flt(d.repairable_qty) - flt(d.beyond_repair_qty);
	if (good < -1e-6) {
		frappe.show_alert({ message: __("Row #{0}: Repairable + Beyond Repair is more than Returned", [d.idx]), indicator: "red" });
	}
	const values = { good_qty: good };
	if (flt(d.repairable_qty) || flt(d.beyond_repair_qty)) values.inspection_completed = 1;
	frappe.model.set_value(cdt, cdn, values);
	// a row that is not ticked, or has a repair quantity, means the whole return is no longer "all good"
	if (frm.doc.all_returned_good && (flt(d.repairable_qty) || flt(d.beyond_repair_qty) || !d.inspection_completed)) {
		frm.set_value("all_returned_good", 0);
	}
};

frappe.ui.form.on("Hire Off-Hire Item", {
	returned_qty: (frm, cdt, cdn) => thinknxg_rental.off_hire_good(frm, cdt, cdn),
	repairable_qty: (frm, cdt, cdn) => thinknxg_rental.off_hire_good(frm, cdt, cdn),
	beyond_repair_qty: (frm, cdt, cdn) => thinknxg_rental.off_hire_good(frm, cdt, cdn),
	inspection_completed(frm, cdt, cdn) {
		if (frm.doc.all_returned_good && !locals[cdt][cdn].inspection_completed) frm.set_value("all_returned_good", 0);
	},
	received_qty(frm, cdt, cdn) {
		const d = locals[cdt][cdn];
		if (!flt(d.received_qty)) return;
		if (d.ownership === "Cross Hire") {
			frappe.model.set_value(cdt, cdn, { returned_qty: flt(d.received_qty), excess_qty: 0 });
			return;
		}
		const returned = Math.max(Math.min(flt(d.received_qty), flt(d.at_site_qty) - flt(d.lost_qty)), 0);
		frappe.model.set_value(cdt, cdn, { returned_qty: returned, excess_qty: flt(d.received_qty) - returned });
	},
});

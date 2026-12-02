frappe.query_reports["HOC Revision History"] = {
	filters: [
		{ fieldname: "hire_order_contract", label: __("Hire Order Contract"), fieldtype: "Link", options: "Hire Order Contract" },
		{ fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer" },
		{ fieldname: "status", label: __("Status"), fieldtype: "Select", options: "\nPending Approval\nApproved\nEffective\nSuperseded\nRejected\nCancelled" },
		{ fieldname: "from_date", label: __("Effective From"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("Effective To"), fieldtype: "Date" },
	],
};

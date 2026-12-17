frappe.query_reports["Rental Transport Charges Summary"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.add_months(frappe.datetime.get_today(), -1) },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "rental_contract", label: __("Rental Contract"), fieldtype: "Link", options: "Rental Contract" },
		{ fieldname: "project", label: __("Project"), fieldtype: "Link", options: "Project" },
		{ fieldname: "customer", label: __("Customer"), fieldtype: "Link", options: "Customer" },
		{ fieldname: "transporter", label: __("Transporter"), fieldtype: "Link", options: "Supplier" },
		{ fieldname: "customer_reference", label: __("Customer Reference / LPO"), fieldtype: "Data" },
		{ fieldname: "invoice_status", label: __("PI Status"), fieldtype: "Select", options: "\nDraft\nUnpaid\nPartly Paid\nPaid\nOverdue\nDebit Note Issued\nReturn" },
		{ fieldname: "hire_delivery_order", label: __("Hire Delivery Order"), fieldtype: "Link", options: "Hire Delivery Order" },
	],
};

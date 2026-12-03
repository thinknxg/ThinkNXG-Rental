frappe.query_reports["HOC Amendment Register"] = {
	filters: [
	 {
	  "fieldname": "company",
	  "label": "Company",
	  "fieldtype": "Link",
	  "options": "Company"
	 },
	 {
	  "fieldname": "customer",
	  "label": "Customer",
	  "fieldtype": "Link",
	  "options": "Customer"
	 },
	 {
	  "fieldname": "project",
	  "label": "Project",
	  "fieldtype": "Link",
	  "options": "Project"
	 },
	 {
	  "fieldname": "hire_order_contract",
	  "label": "Hire Order Contract",
	  "fieldtype": "Link",
	  "options": "Hire Order Contract"
	 },
	 {
	  "fieldname": "hoc_amendment",
	  "label": "Amendment",
	  "fieldtype": "Link",
	  "options": "Hire Order Contract Amendment"
	 },
	 {
	  "fieldname": "job_type",
	  "label": "Job Type",
	  "fieldtype": "Link",
	  "options": "Job Type"
	 },
	 {
	  "fieldname": "location",
	  "label": "Job Location",
	  "fieldtype": "Data"
	 },
	 {
	  "fieldname": "from_date",
	  "label": "From Date",
	  "fieldtype": "Date"
	 },
	 {
	  "fieldname": "to_date",
	  "label": "To Date",
	  "fieldtype": "Date"
	 },
	 {
	  "fieldname": "billing_status",
	  "label": "Billing Status",
	  "fieldtype": "Select",
	  "options": "\nDraft\nPending Approval\nApproved\nEffective\nRejected\nCancelled\nSuperseded"
	 }
	],
};

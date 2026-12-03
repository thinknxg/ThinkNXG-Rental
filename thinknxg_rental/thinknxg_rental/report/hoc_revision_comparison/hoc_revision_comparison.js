frappe.query_reports["HOC Revision Comparison"] = {
	filters: [
	 {
	  "fieldname": "hire_order_contract",
	  "label": "Hire Order Contract",
	  "fieldtype": "Link",
	  "options": "Hire Order Contract",
	  "reqd": 1
	 },
	 {
	  "fieldname": "revision_a",
	  "label": "From Revision",
	  "fieldtype": "Int",
	  "default": 0
	 },
	 {
	  "fieldname": "revision_b",
	  "label": "To Revision",
	  "fieldtype": "Int"
	 }
	],
};

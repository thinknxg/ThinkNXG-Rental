"""Move the rental Subcontracting records to the module "ThinkNXG Rental Subcontracting".

Why: ERPNext v16 ships a module called "Subcontracting" as well (Subcontracting Order, Receipt, BOM ...). Frappe's
module namespace is flat -- a Module Def is named after the module and `scrub(module)` picks the app and the Python
package of every DocType in it -- so with both apps declaring "Subcontracting" the later app (this one) won and
ERPNext's own DocTypes were looked up under thinknxg_rental.subcontracting.*, which fails on install and migrate
("No module named ...subcontracting_receipt_supplied_item").

What this does, for records this app ships only (names are read from the module folder, nothing is guessed):
- makes sure the new Module Def exists, placed in this app;
- points each of our DocTypes, Reports and the Workspace at the new module;
- hands the shared "Subcontracting" Module Def back to ERPNext if it was recorded against this app.

It never touches a record of ERPNext's module of that name and never changes data, names, permissions or
settings: DocType names, table names and every document stay as they are. Safe to run again.
Runs before the model sync so the DocType controllers resolve through the new module path.
"""
import json
import os

import frappe

APP = "thinknxg_rental"
OLD = "Subcontracting"
NEW = "ThinkNXG Rental Subcontracting"
# metadata folders a module can hold, and the DocType each one is stored in
FOLDERS = {
	"doctype": "DocType",
	"report": "Report",
	"workspace": "Workspace",
	"page": "Page",
	"print_format": "Print Format",
	"dashboard_chart": "Dashboard Chart",
	"number_card": "Number Card",
}


def shipped_records():
	"""(doctype, name) of every metadata record in this app's new module folder."""
	base = frappe.get_app_path(APP, frappe.scrub(NEW))
	for folder, doctype in FOLDERS.items():
		root = os.path.join(base, folder)
		if not os.path.isdir(root):
			continue
		for entry in sorted(os.listdir(root)):
			path = os.path.join(root, entry, f"{entry}.json")
			if not os.path.isfile(path):
				continue
			with open(path) as f:
				doc = json.load(f)
			if doc.get("doctype") == doctype and doc.get("name"):
				yield doctype, doc["name"]


def execute():
	if not frappe.db.exists("Module Def", NEW):
		module = frappe.new_doc("Module Def")
		module.module_name = NEW
		module.app_name = APP
		module.insert(ignore_permissions=True, ignore_if_duplicate=True)

	moved = 0
	for doctype, name in shipped_records():
		if not frappe.db.table_exists(doctype) or not frappe.db.exists(doctype, name):
			continue
		if frappe.db.get_value(doctype, name, "module") == OLD:
			frappe.db.set_value(doctype, name, "module", NEW, update_modified=False)
			moved += 1

	# "Subcontracting" belongs to ERPNext; it was recorded against this app only because this app claimed the name
	if (
		frappe.db.exists("Module Def", OLD)
		and frappe.db.get_value("Module Def", OLD, "app_name") == APP
		and "erpnext" in frappe.get_installed_apps()
	):
		frappe.db.set_value("Module Def", OLD, "app_name", "erpnext", update_modified=False)

	frappe.clear_cache()
	if moved:
		print(f"Rental Subcontracting: {moved} records moved to module '{NEW}'")

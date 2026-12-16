"""Rename this app's Workspace "Subcontracting" to "Rental Subcontracting".

The workspace is named by its label, so the DocType sync would add "Rental Subcontracting" and leave the old
"Subcontracting" page behind as a second copy. Renaming first keeps one page: its shortcuts, role access and any
changes the site made to it, and every link to it follows the new name (rename_doc). Runs before the model sync.
Only the page this app shipped is touched (its module is this app's, or still the old shared name; the Workspace
DocType has no `app` column in v16); idempotent.
"""
import frappe

OLD = "Subcontracting"
NEW = "Rental Subcontracting"
MODULES = ("ThinkNXG Rental Subcontracting", "Subcontracting")  # the module patch may or may not have run


def execute():
	if not frappe.db.exists("Workspace", OLD):
		return
	# v16's Workspace has no `app` column: the module says whose page it is
	row = frappe.db.get_value("Workspace", OLD, ["module", "for_user"], as_dict=True)
	# a private page, or a page of another module, is not ours
	if row.for_user or row.module not in MODULES:
		return

	if frappe.db.exists("Workspace", NEW):
		# the sync already added the new page: the old one is the stale copy of this app's shipped page
		frappe.delete_doc("Workspace", OLD, force=True, ignore_permissions=True)
	else:
		from frappe.model.rename_doc import rename_doc

		rename_doc("Workspace", OLD, NEW, force=True, ignore_permissions=True, show_alert=False)
		frappe.db.set_value("Workspace", NEW, {"label": NEW, "title": NEW}, update_modified=False)
	frappe.clear_cache()

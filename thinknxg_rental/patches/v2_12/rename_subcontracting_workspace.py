"""Rename this app's Workspace "Subcontracting" to "Rental Subcontracting".

The workspace is named by its label, so the DocType sync would add "Rental Subcontracting" and leave the old
"Subcontracting" page behind as a second copy. Renaming first keeps one page: its shortcuts, role access and any
changes the site made to it, and every link to it follows the new name (rename_doc). The module and the heading of
the page are updated too. Runs before the model sync.
Only the page this app shipped is touched (its module is this app's, or still the old shared name; the Workspace
DocType has no `app` column in v16); idempotent.
"""
import json
import re

import frappe

OLD = "Subcontracting"
NEW = "Rental Subcontracting"
NEW_MODULE = "ThinkNXG Rental Subcontracting"
MODULES = (NEW_MODULE, "Subcontracting")  # the module patch may or may not have run


def renamed_heading(name):
	"""The page content with its heading block reading the new name; the site's other blocks stay as they are."""
	content = frappe.db.get_value("Workspace", name, "content")
	try:
		blocks = json.loads(content or "[]")
	except ValueError:
		return content
	for block in blocks:
		if block.get("type") == "header":
			data = block.setdefault("data", {})
			data["text"] = re.sub(r"(?<!Rental )Subcontracting", NEW, data.get("text") or "", count=1)
			break
	return json.dumps(blocks)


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
		# The model sync that follows skips a page the site already holds unless the shipped file is newer than the
		# row, and a rename makes the row newer: so the module and the page heading are set here, not left to it.
		frappe.db.set_value(
			"Workspace",
			NEW,
			{"label": NEW, "title": NEW, "module": NEW_MODULE, "content": renamed_heading(NEW)},
			update_modified=False,
		)
	frappe.clear_cache()

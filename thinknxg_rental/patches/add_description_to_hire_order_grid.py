import json

import frappe


def execute():
    """Show Description right after Item Code in every saved Hire Order grid layout."""
    rows = frappe.db.sql("select user, data from `__UserSettings` where doctype = 'Hire Order'")
    for user, data in rows:
        settings = json.loads(data or "{}")
        cols = (settings.get("GridView") or {}).get("Hire Order Item")
        if not cols or any(c.get("fieldname") == "description" for c in cols):
            continue
        pos = next((i for i, c in enumerate(cols) if c.get("fieldname") == "item_code"), -1)
        entry = {"fieldname": "description", "width": 250, "sticky": 0} if any("width" in c for c in cols) else {"fieldname": "description", "columns": 2}
        cols.insert(pos + 1, entry)
        frappe.db.sql(
            "update `__UserSettings` set data = %s where user = %s and doctype = 'Hire Order'",
            (json.dumps(settings), user),
        )
    frappe.db.commit()

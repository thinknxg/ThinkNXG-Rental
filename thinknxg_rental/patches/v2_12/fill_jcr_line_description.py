import frappe


def execute():
    """One-time backfill: copy the Hire Order Contract Item description onto JCR lines that have none.
    Only blank descriptions are filled and only lines whose contract_item is a Hire Order Contract Item row,
    so amendment-added lines are left alone and a re-run changes nothing."""
    frappe.db.sql(
        """update `tabJob Completion Report Line` l
        join `tabHire Order Contract Item` h on h.name = l.contract_item
        set l.description = h.description
        where ifnull(l.description, '') = '' and ifnull(h.description, '') != ''"""
    )

import frappe


def default_terms(doc, method=None):
    """Fill Terms on a new Hire Order from the 'Hire Order' Terms and Conditions record."""
    if not doc.is_new() or doc.terms:
        return
    doc.terms = frappe.db.get_value("Terms and Conditions", "Hire Order", "terms") or doc.terms

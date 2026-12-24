import frappe
from frappe import _
from frappe.model.mapper import get_mapped_doc

from thinknxg_rental.hoc_vat import set_from_quotation
from thinknxg_rental.services.damage_charges import quotation_row_charges
from frappe.utils import date_diff, nowdate

DEAL_TYPES = ("Material Hire", "Material Sale", "Hire Order Contract")


def _check_deal_type(doc):
    if doc.get("deal_type") not in DEAL_TYPES:
        frappe.throw(_("Please select a valid Deal Type before creating the next document."))


def _customer_from_lead(lead):
    """The Customer already made from this Lead, otherwise a new one made with ERPNext's own
    Lead -> Customer routine (contacts and addresses come across the standard way; the Lead is marked converted)."""
    customer = frappe.db.get_value("Customer", {"lead_name": lead.name}, "name")
    if customer:
        return customer
    frappe.has_permission("Customer", "create", throw=True)
    make_customer = frappe.get_attr("erpnext.crm.doctype.lead.lead.make_customer")
    doc = make_customer(lead.name)
    if not hasattr(doc, "insert"):
        doc = frappe.get_doc(doc)
    if not doc.get("customer_group"):
        doc.customer_group = frappe.db.get_single_value("Selling Settings", "customer_group")
    if not doc.get("territory"):
        doc.territory = frappe.db.get_single_value("Selling Settings", "territory")
    doc.insert()
    return doc.name


def _prospect_from_lead(lead):
    """The Prospect this Lead already belongs to, otherwise a new one named after the Lead's company
    (or the Lead's own name when it has no company). An existing Prospect of that name is reused."""
    prospect = frappe.db.get_value("Prospect Lead", {"lead": lead.name, "parenttype": "Prospect"}, "parent")
    if prospect:
        return prospect
    frappe.has_permission("Prospect", "create", throw=True)
    leads_table = next(df.fieldname for df in frappe.get_meta("Prospect").get_table_fields() if df.options == "Prospect Lead")
    name = lead.get("company_name") or lead.get("lead_name") or lead.name
    if frappe.db.exists("Prospect", name):
        doc = frappe.get_doc("Prospect", name)
        doc.append(leads_table, {"lead": lead.name})
        doc.save()
    else:
        doc = frappe.new_doc("Prospect")
        doc.company_name = name
        for field in ("territory", "industry", "market_segment", "no_of_employees", "website", "company"):
            if doc.meta.has_field(field) and lead.get(field):
                doc.set(field, lead.get(field))
        if doc.meta.has_field("customer_group") and not doc.get("customer_group"):
            doc.customer_group = frappe.db.get_single_value("Selling Settings", "customer_group")
        doc.append(leads_table, {"lead": lead.name})
        doc.insert()
    return doc.name


def _lead_customer(lead):
    """The existing Customer of a Lead: the one chosen in its Customer field (From Customer), else the one
    made from it. A Lead that has a Customer is always quoted to that Customer. Quoting it to a Prospect would
    make a second Customer when the quotation moves on to a Hire Order, Contract or Rental Site."""
    chosen = lead.get("customer")
    if chosen and frappe.db.exists("Customer", chosen):
        return chosen
    if not lead.get("name"):
        return None
    return frappe.db.get_value("Customer", {"lead_name": lead.get("name")}, "name")


def _set_party_from_lead(source, target):
    # An existing Customer of this Lead is quoted directly. A new lead is quoted as a Prospect
    # (made here, or the one it already belongs to), and becomes a Customer later from the quotation.
    customer = _lead_customer(source)
    if customer:
        target.quotation_to = "Customer"
        target.party_name = customer
        target.customer_name = frappe.db.get_value("Customer", customer, "customer_name") or source.get("lead_name") or source.name
    else:
        prospect = _prospect_from_lead(source)
        target.quotation_to = "Prospect"
        target.party_name = prospect
        target.customer_name = prospect
    if source.get("email_id") and target.meta.has_field("contact_email"):
        target.contact_email = source.email_id
    if source.get("phone") and target.meta.has_field("contact_mobile"):
        target.contact_mobile = source.phone


LEAD_CONTACT_FIELDS = {
    "salutation": "nxg_contact_salutation",
    "first_name": "nxg_contact_first_name",
    "last_name": "nxg_contact_last_name",
    "job_title": "nxg_contact_job_title",
    "phone_ext": "nxg_contact_phone_ext",
    "nxg_project_contact_name": "nxg_project_contact_name",
    "nxg_project_contact_job_title": "nxg_project_contact_job_title",
    "nxg_project_contact_email": "nxg_project_contact_email",
}


def _carry_lead_contacts(lead, quotation):
    """Lead -> Quotation: customer contact and project contact details (read-only on the Quotation)."""
    for src_field, dst_field in LEAD_CONTACT_FIELDS.items():
        if quotation.meta.has_field(dst_field) and lead.get(src_field):
            quotation.set(dst_field, lead.get(src_field))


@frappe.whitelist()
def make_quotation_from_lead(source_name: str, target_doc=None):
    source = frappe.get_doc("Lead", source_name)
    source.check_permission("read")
    _check_deal_type(source)
    if source.docstatus != 0:
        frappe.throw(_("Lead {0} cannot be converted because it is not open.").format(source.name))

    def post_process(src, target):
        target.transaction_date = nowdate()
        target.deal_type = src.deal_type
        target.nxg_lead = src.name  # the Lead this quotation is made from
        _set_party_from_lead(src, target)
        if src.get("company") and target.meta.has_field("company"):
            target.company = src.company
        # Project Title and Project go across only into empty fields (never replace a set Project)
        from thinknxg_rental.services.project_link import carry_to_quotation

        carry_to_quotation(src, target)
        _carry_lead_contacts(src, target)
        if src.deal_type == "Material Hire":  # a row left blank follows the Lead's Default Rate Basis and Hire Period
            days = src.get("nxg_hire_period_days")
            if not days and src.get("nxg_required_from") and src.get("nxg_expected_return_date"):
                days = max(date_diff(src.nxg_expected_return_date, src.nxg_required_from) + 1, 0)
            for lead_row, row in zip(src.get("items") or [], target.get("items") or []):  # same order as the Lead's rows
                if not lead_row.get("nxg_rate_basis") and src.get("nxg_default_rate_basis"):
                    row.nxg_rate_basis = src.nxg_default_rate_basis
                if not lead_row.get("nxg_hire_days") and days:
                    row.nxg_hire_days = days

    return get_mapped_doc(
        "Lead",
        source_name,
        {"Lead": {"doctype": "Quotation", "validation": {"docstatus": ["=", 0]},
            "field_no_map": ["project", "project_title"]},
         # the Lead's items become the Quotation's rows, field by field (same names); the Quotation prices them
         "Lead Item": {"doctype": "Quotation Item"}},
        target_doc,
        post_process,
    )


def _quotation_source(source_name):
    source = frappe.get_doc("Quotation", source_name)
    source.check_permission("read")
    if source.docstatus != 1:
        frappe.throw(_("Quotation {0} must be submitted before creating the next document.").format(source.name))
    _check_deal_type(source)
    return source


def _make_customer_from_quotation(quotation_name):
    """The Customer of a quotation made for a Lead or Prospect: the one already made from that Lead
    if there is one, otherwise a new one. This is ERPNext's own routine (the one its Sales Order
    uses), so Customer Group, Territory, contacts and addresses come across the standard way."""
    make_customer = frappe.get_attr("erpnext.selling.doctype.quotation.quotation._make_customer")
    customer = make_customer(quotation_name)
    if not customer:
        frappe.throw(_("A Customer could not be created from the party of quotation {0}.").format(quotation_name))
    return customer


def _get_customer(source):
    # A quotation created against a Lead has no Customer yet. Do not stop there: use the Customer
    # already made from the Lead, or make it now.
    # Made for a Lead or Prospect: the Customer its Lead already has (chosen on the Lead, or made from it)
    # is used, so a quotation raised to a Prospect before the Lead had a Customer does not make a second one.
    lead = source.get("nxg_lead")
    explicit = source.get("customer") or (source.get("quotation_to") == "Customer" and source.get("party_name"))
    if lead and not explicit:
        existing = _lead_customer(frappe.db.get_value("Lead", lead, ["name", "customer"], as_dict=True) or {})
        if existing:
            return existing
    if source.get("quotation_to") == "Customer" and source.get("party_name"):
        return source.party_name
    if source.get("customer"):
        return source.customer
    return _make_customer_from_quotation(source.name).name


@frappe.whitelist()
def make_customer_from_quotation(source_name: str):
    """Convert the Lead (or Prospect) of a quotation to a Customer, before or after it is submitted.
    Returns the Customer name; if the Lead already has one, that Customer is returned."""
    source = frappe.get_doc("Quotation", source_name)
    source.check_permission("read")
    if source.docstatus == 2:
        frappe.throw(_("Quotation {0} is cancelled.").format(source.name))
    # with an approval workflow on Quotation, a Customer is made only from an approved (submitted) one
    if source.docstatus != 1 and frappe.db.exists("Workflow", {"document_type": "Quotation", "is_active": 1}):
        frappe.throw(_("Quotation {0} must be approved before a Customer is made from it.").format(source.name))
    return _get_customer(source)


def _rental_site_arg(args=None):
    """open_mapped_doc hands its args over in frappe.flags.args, not as the method argument."""
    direct = frappe.parse_json(args) if args else None
    flagged = frappe.flags.get("args")
    return (direct or {}).get("rental_site") or (flagged or {}).get("rental_site")


def _site_for_quotation(customer, rental_site=None):
    """The Rental Site for the next document: the one passed in, otherwise the customer's only active site."""
    if rental_site:
        if frappe.db.get_value("Rental Site", rental_site, "customer") != customer:
            frappe.throw(_("Rental Site {0} does not belong to customer {1}").format(rental_site, customer))
        return rental_site
    sites = frappe.get_all("Rental Site", filters={"customer": customer, "disabled": 0}, pluck="name", limit=2)
    return sites[0] if len(sites) == 1 else None


@frappe.whitelist()
def make_hire_order_from_quotation(source_name: str, target_doc=None, args=None):
    source = _quotation_source(source_name)
    site_arg = _rental_site_arg(args)
    if source.deal_type != "Material Hire":
        frappe.throw(_("This quotation is not a Material Hire deal."))
    customer = _get_customer(source)

    def post_process(src, target):
        target.quotation = src.name
        target.customer = customer
        target.customer_name = src.get("customer_name") or frappe.db.get_value("Customer", customer, "customer_name")
        target.company = src.get("company") or frappe.defaults.get_global_default("company")
        target.order_date = None
        target.rental_site = _site_for_quotation(customer, site_arg or _quotation_site(src, customer))
        _carry_project(src, target)
        target.required_from = src.get("nxg_required_from") or nowdate()
        target.expected_return_date = src.get("nxg_expected_return_date") or target.required_from
        target.rate_basis = src.get("nxg_default_rate_basis") or "Monthly"
        target.billing_cycle = src.get("nxg_billing_cycle") or "Monthly"
        target.payment_terms_template = src.get("payment_terms_template")
        if src.get("items"):
            # Preserve the existing Hire Order validation/rate logic; quotation values
            # are only used as initial values for the existing fields.
            target.set("items", [])
            for row in src.items:
                if not row.item_code:
                    continue
                target.append("items", {
                    "item_code": row.item_code,
                    "item_name": row.item_name,
                    "description": row.get("description"),
                    "uom": row.uom,
                    "qty": row.qty,
                    "rate": row.rate,
                    "rate_basis": row.get("nxg_rate_basis") or "Monthly",
                    "expected_hire_days": row.get("nxg_hire_days") or 0,
                    # the quotation row's own damage and loss charges, as saved (never the profile's)
                    **quotation_row_charges(row),
                })
        # the quotation's discount and Sales Taxes Template, as Hire Order discount and VAT
        target.taxes_and_charges = src.get("taxes_and_charges")
        set_from_quotation(target, src)

    return _new_mapped_doc(
        source, "Hire Order", target_doc, post_process
    )


@frappe.whitelist()
def make_hire_order_contract_from_quotation(source_name: str, target_doc=None, args=None):
    source = _quotation_source(source_name)
    site_arg = _rental_site_arg(args)
    if source.deal_type != "Hire Order Contract":
        frappe.throw(_("This quotation is not a Hire Order Contract deal."))
    customer = _get_customer(source)

    def post_process(src, target):
        target.customer = customer
        target.company = src.get("company") or frappe.defaults.get_global_default("company")
        target.required_from = src.transaction_date or nowdate()
        target.rental_site = _site_for_quotation(customer, site_arg or _quotation_site(src, customer))
        _carry_project(src, target)
        target.quotation = src.name
        target.items = []
        for row in src.items:
            if not row.item_code:
                continue
            target.append("items", {
                "job_type": row.item_code,
                "job_type_name": row.item_name,
                "description": row.get("description"),
                "qty": row.qty,
                "contract_rate": row.rate,
                "nxg_item_code": row.item_code,
                "nxg_uom": row.uom,
                "nxg_length": row.get("nxg_length"),
                "nxg_breadth": row.get("nxg_breadth"),
                "nxg_height": row.get("nxg_height"),
                "nxg_duration": row.get("nxg_duration"),
                "nxg_qty": row.qty,
                "nxg_period": row.get("nxg_period"),
                "included_days": row.get("nxg_included_days") or 0,
                "excess_rate_basis": row.get("nxg_excess_basis") or "Daily",
                "excess_rate": row.get("nxg_excess_rate") or 0,
            })

    return _new_mapped_doc(source, "Hire Order Contract", target_doc, post_process)


@frappe.whitelist()
def make_sales_order_from_quotation(source_name: str, target_doc=None):
    source = _quotation_source(source_name)
    if source.deal_type != "Material Sale":
        frappe.throw(_("This quotation is not a Material Sale deal."))
    # Use ERPNext's standard quotation -> sales order mapper so the existing
    # sales flow and validations remain untouched.
    method = frappe.get_attr("erpnext.selling.doctype.quotation.quotation.make_sales_order")
    target = method(source_name=source.name, target_doc=target_doc)
    if isinstance(target, dict):
        target = frappe.get_doc(target)
    # ERPNext leaves the Payment Terms Template behind; carry it and let the order build its own
    # schedule from the order date.
    if source.get("payment_terms_template"):
        target.payment_terms_template = source.payment_terms_template
        target.set("payment_schedule", [])
    return target


def _carry_project(src, target):
    """Project from the Rental Site, else from the quotation; Cost Center from the quotation."""
    site_project = frappe.db.get_value("Rental Site", target.rental_site, "project") if target.get("rental_site") else None
    target.project = site_project or src.get("project")
    if src.get("cost_center") and target.meta.has_field("cost_center"):
        target.cost_center = src.cost_center


def _new_mapped_doc(source, target_doctype, target_doc, post_process):
    # This mapper copies only the generic fields we explicitly want. The target
    # DocType's own validate/on_submit logic remains responsible for all rental rules.
    target = frappe.new_doc(target_doctype)
    target.flags.ignore_permissions = False
    post_process(source, target)
    return target


def _quotation_site(src, customer):
    """The Rental Site chosen on the quotation, when it belongs to this customer; otherwise ignored."""
    site = src.get("rental_site")
    return site if site and frappe.db.get_value("Rental Site", site, "customer") == customer else None

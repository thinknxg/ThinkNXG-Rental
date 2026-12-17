# Hire workflow enhancements (Frappe / ERPNext v16)

Branch `feature/hire-workflow-enhancements-v16`. Nothing here is merged into `main` and no release was made.
Everything was tested on a separate v16 test bench; **no migration or change was run against production.**

## 1. Return inspection inside the Hire Off-Hire Note (native)

* Item rows carry: Returned, Lost, Repairable, Beyond Repair, Good (read-only = Returned - Repairable - Beyond Repair),
  Previously returned / At Site / Balance (existing columns), and an **Inspected** tick. A note-level **All Returned in Good
  Condition** tick ticks every row and clears Repairable / Beyond Repair.
* A row is *inspected on the note* when Inspected is ticked, all-good is ticked, or a Repairable / Beyond Repair quantity is
  entered. On submit, one Stock Entry moves it from the site warehouse straight to **good stock** (Return To), the **repair
  warehouse** and the **scrap warehouse**. No inspection warehouse hop and **no Rental Return Inspection** is created.
  Serial numbers of the repairable / beyond-repair units are named on the row; the rest are good.
* The note's `inspection_status` becomes `Completed` (all inspected), or stays `Pending` for rows not inspected. Those rows
  still go to the inspection warehouse and are completed by the existing Rental Return Inspection, which now lists only them.
* Damage Settlement and Contract Closure read Lost / Repairable / Beyond Repair from the note rows (marker
  `inspected_in_note`), and from the Return Inspection for rows inspected the old way. Nothing is counted twice.
* Rules unchanged: Repairable + Beyond Repair <= Returned; Lost stays outside Returned; an item that needs no inspection
  cannot carry a repair quantity; cross-hired material stays in the cross-hire warehouse and only feeds the settlement.
* **Historical records:** existing Rental Return Inspections and their notes are not touched or migrated. Old notes have
  `inspected_in_note = 0`, so they are never reprocessed; no data patch is needed. Cancelling an integrated note reverses
  its single stock entry. A note with a manual inspection must still have that inspection cancelled first.

## 2. Off-Hire references and one search

* The note shows Customer Reference / LPO, Customer, Rental Site, Project, Hire Order, Rental Contract.
* **One search** (`hire_off_hire_note.open_contracts`) feeds both the Hire Order and the Rental Contract field. It matches
  Customer Reference, Customer, Rental Site, Project, Hire Order and Rental Contract, returns only submitted contracts on
  hire with material still at site, and uses Frappe's permission-aware list. Picking a Hire Order selects its contract and
  fills customer, reference, site, project and the items at site with their previously returned / outstanding quantities.
  A Hire Order that does not belong to the chosen contract is refused.

## 3. LPO

* Hire Order: `customer_reference` and `customer_reference_date` (LPO Date). They travel to the Rental Contract, the Off-Hire
  Notes, the Sales Invoice (`po_no`, `po_date`) and the **Hire Delivery Order**.
* Hire Delivery Order `customer_reference` is filled from the contract only while empty, is editable on the draft, shown in
  list and filters, searchable, and is never rewritten on a submitted document. The patch
  `v2_13.backfill_customer_reference` fills **empty** values only.

## 4. Hire Order discount and VAT

* VAT reuses the Hire Order Contract calculation (`hoc_vat`): per-row VAT % (from the Sales Taxes Template, 0 stays exempt),
  discount % or amount, Net Total, Net after discount, VAT, Total incl. VAT.
* New `apply_discount_on` (Net Total default; Grand Total supported as ERPNext does it: the discount comes off the total
  including VAT and lowers net and VAT in proportion). A Quotation's choice is carried to the Hire Order; the Quotation
  form now defaults to Net Total (property setter).
* Direct Hire Order creation (no Lead, no Quotation) works; Lead -> Quotation -> Hire Order carries discount, basis and template.

## 5. Discount into the Rental Invoices (`services/contract_discount.py`)

* The discount is copied to the Rental Contract (only for contracts made from a Hire Order).
* Each Sales Invoice made from a billing schedule takes its share through **ERPNext's own** `apply_discount_on`,
  `additional_discount_percentage` / `discount_amount`, so ERPNext works out Net Total, VAT and Grand Total in its usual order.
  The invoice shows Total (gross), Discount, Net Total (taxable), Taxes (VAT) and Grand Total.
  * **Percentage:** the same % on every invoice.
  * **Fixed amount:** `discount x invoice gross / Hire Order estimated net total`, never more than what is left. Given so
    far = sum of `nxg_contract_discount` on the contract's non-cancelled invoices, so cancelling an invoice (or deleting a
    draft) gives its share back, partial periods take a proportional share, and the total can never exceed the order's
    discount. If hire runs longer than estimated, later invoices get no discount once it is used up (decision of the owner).
* The pro forma prepaid credit and the contract discount are added into the single invoice discount; they never apply twice.

## 6. Transport charges: Purchase Invoice, not Journal Entry

* Hire Delivery Order fields: `transporter` (Supplier), `transport_charges`, `transport_expense_account`, `cost_center`,
  `transport_vat_template` (optional; empty = no tax, no company default is applied), `transport_posting_date` (defaults to the
  delivery date, editable, never overwritten), `transport_purchase_invoice` (renamed from `purchase_invoice`; patch
  `v2_14.rename_hdo_purchase_invoice` renames the column in place, keeping values), `customer_reference`.
* On submit one Purchase Invoice is made (once, guarded by the link and by `nxg_hire_delivery_order` on the invoice): supplier
  = transporter, posting date = transport posting date, expense account, cost center, project, rental contract and HDO references, tax rows
  from the template. Optional **Transport Service Item** in Rental Settings (non-stock; checked; never auto-created); if empty
  the line is an item-less service line.
* ERPNext's frozen-accounts and accounting-period checks are applied on the delivery's validate and again by ERPNext when the
  invoice is submitted (a failure rolls back the delivery submit with ERPNext's message).
* Cancelling the delivery cancels the invoice; refused with a clear message if the invoice is paid or adjusted. The invoice
  cannot be cancelled on its own. No Journal Entry is made.
* **Rental Transport Charges Summary** now reads Purchase Invoices (submitted invoices of submitted deliveries only):
  HDO, Customer, Customer Reference/LPO, Transporter, Rental Contract, Project, Transport Posting Date, Purchase Invoice, PI Status,
  Transport Charges, VAT Amount, Grand Total, Outstanding, Paid. Filters: Company, From, To, Customer, Customer Reference,
  Transporter, Rental Contract, Project, HDO, PI Status. Excel export is Frappe's standard report export.

## 7. Discount and VAT on the Hire Order Contract (job type)

The Hire Order Contract's Additional Discount flows into its JCR-consolidated invoices through ERPNext's own discount fields
(`services/contract_discount.apply_hoc`): a percentage applies to every invoice; a fixed amount is shared by each invoice's gross against
the contract's estimated net total and capped at what remains; a cancelled invoice gives its share back; VAT matches a standard
ERPNext invoice (Net Total or Grand Total basis, `apply_discount_on`).

## 8. Revision-based Hire Order amendment

A submitted Hire Order is never edited: it is **revision 0**. A **Hire Order Amendment** holds the whole order as amended
(header terms, discount, every rental item; changed lines are tagged ADD / MODIFY / REMOVE, untouched ones UNCHANGED, with the
previous quantity, rate and LPO beside the new). Revisions are numbered 1, 2, 3 ... and chain through *Previous Revision*.

**Workflow.** Draft -> Pending Approval -> Approved (submitted) -> Effective (applied to the Rental Contract) -> Superseded by a later
revision. Rejected and Cancelled end it. Rental User prepares and submits for approval; only Rental Manager / System Manager approve,
reject or cancel. One revision waits for approval per Hire Order. An applied revision cannot be cancelled: a new amendment reverses it.
Create it from the Hire Order (*Create > Amendment*); *View > Revision History* lists the original, every revision, its changes,
effective date, approver and the schedules it produced.

**Billing is unchanged.** Quantities still come from the Rental Ownership Ledger; rates, basis, discount and terms come from the
Rental Contract rows, which the approved revision updates when it takes effect. Billed schedules and invoices are never rewritten.
New Rental Billing Schedules carry `hire_order`, `hire_order_amendment` and `revision_no`; schedule rows carry the line LPO.

**Effective date.** Must be after the last billed date and not before the previous revision.
* Rate, rate basis, discount, VAT template or billing-cycle changes take effect at a **billing-period start** (a list of valid dates is
  shown); billing is cut at that date so no period is part-priced, and the change waits until billing reaches it.
* Added items, higher quantities, LPO, end date and remarks may take effect on any later date, so material can be delivered
  at once. *Required From* on an added line is informational; billing follows the actual delivery date.
* Customer, company, site, project and start date are not amendable. Extra material for another site or project is a new Hire Order.

**Quantities.** A decrease cannot go below *at site + open reservations* (the message names delivered, returned, lost, at site and
reserved). The contract's own quantity caps everything ever delivered, so an amendment stores *amended quantity + material already
returned*; nothing more can then be delivered until the order is raised again. **Removing** an item = *Close Line*, allowed only
with nothing at site or reserved. The row stays on the contract (and the order's history), takes no more reservations or deliveries.

**LPO per line.** Each amendment line has its own LPO / date; it defaults onto the Hire Delivery rows, the schedule rows and the
invoice rows (`nxg_customer_reference`). The invoice's LPO shows the single LPO of all its rows, or the distinct ones joined.

**Discount.** A revised discount affects later invoices only. Fixed amount: the new total discount minus what earlier invoices
already gave (never negative, nothing clawed back); percentage: the new percentage on later invoices.

**Permissions and audit.** Prepared by, approver, approval date and time of application are recorded; every document is submittable and
carries Frappe's version log.

**Tests.** `tests/test_ho_amendment.py`: basic revision, quantity up, quantity down (floor at site and reserved), add item with line
LPO, remove item (blocked at site, closed when returned), several revisions, billed-invoice protection, discount and VAT, reject / cancel /
duplicate safeguards, and the ordinary Rental Contract edit rules.

## Accounting summary

| Event | Accounting |
|---|---|
| Transport charge | Dr Transport Expense (net) [+ Dr VAT input if a template is chosen] / Cr Transporter payable (grand total), via Purchase Invoice; payment through the usual Payment Entry |
| Rental invoice with contract discount | Standard Sales Invoice: income at net after discount, output VAT on it (Net Total basis) or lowered proportionally (Grand Total basis), receivable = grand total |
| Return inspection on the note | Stock only: Material Transfer site -> good / repair / scrap. No accounting entry |

## Deploy (after review and approval)

1. Back up the site. Do not run anything on production before approval.
2. `bench get-app` / update the branch, then `bench --site <site> migrate`. Pre-model-sync patches run first:
   `v2_14.rename_hdo_purchase_invoice` (column rename). Post-sync: `v2_13.backfill_customer_reference`.
3. In Rental Settings set the optional **Transport Service Item**; in the Rental Company Profile set the Transport Expense Account.
4. Existing documents are not rewritten, except filling empty LPO values by the backfill patch.
5. Hire Order Amendment adds DocTypes and fields only; no patch rewrites existing data.

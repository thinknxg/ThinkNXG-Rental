# Hire workflow enhancements (Frappe / ERPNext v16)

Branch `feature/hire-workflow-enhancements-v16`. Nothing here is merged or released.

## 1. Return inspection on the Hire Off-Hire Note
* New on the row: **Repairable**, **Beyond Repair**, **Good** (read-only, `Returned - Repairable - Beyond Repair`) and **Inspected**.
  Existing `returned_qty` and `lost_qty` are reused.
* Quantity rules: Repairable and Beyond Repair are parts of Returned and are never added to it; `Repairable + Beyond Repair <= Returned`;
  `Returned + Lost <= at site` (existing). Lost stays outside Returned. A row split over delivery warehouses keeps its share of the result.
* New on the note: **All Returned in Good Condition** ticks every row as inspected and clears Repairable / Beyond Repair.
* On submit, when every row that needs inspection is **Inspected**, the note makes and submits a **Rental Return Inspection** from its own
  entries (flag `created_from_off_hire`). Stock movements (good to own warehouse, repairable to repair, beyond repair to scrap),
  history and the Damage Settlement are unchanged. Otherwise the note stays **Inspection Pending** and the manual Return Inspection
  button opens pre-filled with what was entered.
* Cancelling the note cancels an inspection it made; a manual inspection must still be cancelled first.
* An item that needs no inspection cannot carry a Repairable / Beyond Repair quantity.

## 2. Off-Hire references
`customer`, `rental_site` and `project` already existed. Added: `customer_reference`, `hire_order`, `hire_order_contract` (read-only, copied from
the Rental Contract), with filters and search. The contract carries the customer's LPO from its source.

## 3. Hire Order LPO
`customer_reference` already existed. Added **LPO Date** (`customer_reference_date`, the name Hire Order Contract uses). Both are in the list,
filters and search. Rental Contract copies them from its source, and passes them to Off-Hire Notes and to the invoice `po_no` / `po_date`.
Patch `v2_13.backfill_customer_reference` fills existing contracts and notes (empty values only).

## 4. Hire Order discount and VAT
The discount and VAT totals already existed on Hire Order but had no rows to work on (Hire Order Item had no VAT field). Added `vat_percent`,
`vat_amount` on the items and `taxes_and_charges` on the order, and the existing `hoc_vat.calculate_vat` (used by Hire Order Contract) now
runs for it. A row with no VAT % starts from the template's "On Net Total" rate; an explicit 0 stays exempt. A Quotation's discount and Sales
Taxes Template are carried to the Hire Order (`make_hire_order_from_quotation`), and the template to the Rental Contract for billing.
Direct Hire Order (existing customer, no Lead, no Quotation) needed no change: `customer` is mandatory, `quotation` was already optional.
Known limits: the discount is on the net total (a Quotation discount on Grand Total is carried as its percentage); the Hire Order discount
is not applied to rental invoices, which bill at contract rates.

## 5. Transport charges
Hire Delivery Order: **Transport Charges**, **Transport Expense Account** (default on the Rental Company Profile), **Cost Center** and the
**Transport Purchase Invoice** link, reusing `transporter` (Supplier), `project`, `rental_contract` and `company`.

Accounting: a **Purchase Invoice** from the transporter, because the charge is a supplier payable (ageing, payment, tax). Debit: the Transport
Expense Account, with cost center and project. Credit: the transporter's payable account from ERPNext's party account. The invoice carries the
Hire Delivery Order and Rental Contract links (custom fields on Purchase Invoice).
* Posted once, on submit. Transport fields are locked after submit; a repeat run finds the invoice by its link.
* Entering charges needs permission to create Purchase Invoices; submitting needs submit permission.
* Cancelling the delivery cancels the invoice (refused once paid or adjusted). The invoice cannot be cancelled on its own.
  An amendment is a new document and posts its own invoice.
* **Rental Transport Charges Summary** report: submitted deliveries with a submitted invoice only, permission-aware, total row, Excel export.

## Deploy (after review and approval)
```
bench --site <site> backup --with-files
bench get-app / git pull  (branch after merge)
bench --site <site> migrate          # schema, custom fields (after_migrate), patch v2_13
bench build --app thinknxg_rental
bench --site <site> clear-cache && bench restart
```
Set **Transport Expense Account** on each Rental Company Profile. Rental User and Rental Manager need Purchase Invoice create / submit /
cancel rights to enter, submit or cancel deliveries that carry transport charges.

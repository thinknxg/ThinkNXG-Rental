# HOC Amendment, Job Completion Report & Billing: audit and plan (v2.11)

Written from the source of `thinknxg_rental` on `main` (commit c76f297), before any change. Branch: `feature/hoc-amendment-jcr-billing`.

## 1. What exists today (verified in the repository)

| Area | Where | What it does |
|---|---|---|
| Hire Order Contract (HOC) | `doctype/hire_order_contract` (submittable, `HOC-.YYYY.-.#####`) | Job lines in `Hire Order Contract Item`: `qty`, `nxg_duration` (rotations), `included_days`, `contract_rate`, `excess_rate_basis`, `excess_rate`. `contract_charge_billing` (On Erection / At Contract End) is on the header. Counters `jcr_qty`, `balance_qty`, `rotation_no` are written back by the JCR. The standard Frappe amend (`amended_from`) copies the whole contract; it is not a commercial amendment. |
| Job Completion Report (JCR) | `doctype/job_completion_report` (+ `Job Completion Report Line`, `JCR Return`) | One report, many job lines. `validate_lines` reads every contract value **live from `hoc.items`** and **writes it onto the JCR line** (qty, days, rate, excess terms). After submit `validate` does not run again, so a submitted JCR keeps its own terms. Quantity cap and rotations: `rotation_state`, `remaining_jobs`, `line_balances`. |
| JCR billing | `services/jcr_billing.py` | `plan_periods(line)` works the Contract period and the monthly Excess periods **from the JCR line's own stored terms**. `generate_jcr_billing` creates `JCR Billing Schedule` rows (never re-creates an invoiced or Pending-and-invoiced slot). `_create_invoice` builds the Sales Invoice (draft; submitted only if `auto_submit_sales_invoice`). |
| JCR Billing Schedule | `doctype/jcr_billing_schedule` | One row per JCR line per period: type Contract / Excess / Final Excess, status Pending / Invoiced / No Charge, `sales_invoice`, amounts. Unique per JCR, line, type, period start. |
| Sales Invoice links | `services/setup.py` custom fields | `nxg_jcr`, `nxg_jcr_billing_schedule` on the invoice and on each invoice row. |
| Pro forma | `rental_pro_forma_invoice.contract_lines` | Projects contract / excess charges from JCR lines (`plan_periods`) and, for jobs not yet reported, from `hoc.items`. |
| Delivery | `hire_delivery_order.get_contract_job_types` | Job types allowed on a Job Type Contract come from `Hire Order Contract Item`. |
| Reports | `report/` | No HOC amendment, revision, JCR-pending-billing or invoice-traceability report. `unbilled_rental` is for Rental Contract billing. |
| Workflow | none are Frappe Workflow records; the app uses a protected `status` field moved by whitelisted methods with role checks (as in Subcontracting v2.10). |
| Not present | `Hire Order Contract Amendment` and `HOC Amendment Job Line` do not exist (two empty `__pycache__` folders are untracked leftovers, not source). |

## 2. Design decisions that follow from the code

1. **Original HOC lines are never edited.** They are revision 0. An amendment stores its revisions in its own child table.
2. **The JCR already freezes terms per line**, so revisions plug in at one place: the lookup the JCR makes when a row is created. A new service, `services/hoc_revisions.py`, returns the contract line **as it stands on a date** (original values, then each approved amendment whose effective date is on or before it). The JCR resolves each row **by its erection date**.
3. **Historical JCRs, schedules and invoices cannot change**: submitted JCR lines keep their stored values and now also keep the revision they were made on. No amendment code touches a JCR, a schedule or a Sales Invoice that exists.
4. **Line identity.** A logical contract line has a key: the `Hire Order Contract Item` name for original lines, or the name of the first amendment line that added it. The JCR line's `contract_item` already holds this key (it is a Data field), so reported quantities, rotations, returns and balances keep working per key.
5. **Quantity cap** = revised quantity × rotations of the revision in force at the row's erection date; a reduction below what is already reported is refused when the amendment is approved. An increase is the authorised additional scope.
6. **No stock or ledger writes.** Amendments never create or change a reservation, delivery, off-hire, return or ownership-ledger entry. New job types added by an amendment are accepted on a Hire Delivery Order through the same job-type lookup.

## 3. Data model

- `Hire Order Contract Amendment` (submittable): HOC, customer, company, dates, `revision_no`, `previous_revision`, type, reason, `status` (Draft, Pending Approval, Approved, Effective, Rejected, Cancelled, Superseded), prepared/approved by, totals before/after.
- `HOC Amendment Job Line` (child): action ADD / MODIFY / CANCEL, `hoc_item` (original line), `contract_line` key, `previous_line`, `revision_no`, before/after quantity, days, rate, excess basis and rate, billing basis, additional (one-time) charge, reason/remarks.
- `Job Completion Report Line`: `hoc_amendment`, `amendment_line`, `revision_no`, `original_qty`, `previously_completed_qty`, `total_completed_qty`, `additional_charges`, `supporting_documents`.
- `JCR Billing Schedule`: `contract_item`, `hoc_amendment`, `revision_no`, `billing_rate`, `additional_charges`, `tax_amount`, `total_amount`.
- Sales Invoice (header + rows): `nxg_hoc`, `nxg_hoc_amendment`, `nxg_hoc_job_line`, `nxg_revision_no`.

## 4. Workflow

Draft → Pending Approval → Approved (submitted) → Effective (on or after the effective date) ; Rejected (from Pending), Cancelled (cancel of a submitted amendment, refused while a JCR uses it or a later revision depends on it), Superseded (every line replaced by a later effective revision). Moves are whitelisted methods with role checks; `status` cannot be edited by hand.

## 5. Billing

Billing stays on the existing engine: the JCR line carries the revision's terms, `plan_periods` bills them. Added: revision references and rate on every schedule; a one-time additional charge on the first Contract period of the revision's first JCR line (a separate invoice row); tax shown per schedule once invoiced; the schedules are locked (`FOR UPDATE`) while an invoice is made, so two users cannot invoice a period twice; cancelling a Sales Invoice releases its periods for controlled re-billing.

## 6. Out of scope, deliberately

- Re-pricing jobs that are already erected: already-submitted JCRs keep their terms (rule 3). A rate or period change applies to new JCR rows from the effective date.
- Weekly *invoicing* frequency: the engine invoices monthly periods; Weekly/Monthly exist only as the excess rate basis.
- Per-line tax category: tax stays on the HOC's tax template.

## 7. Implementation order

1. DocTypes, resolver, amendment controller and tests. 2. JCR integration. 3. Billing and invoice traceability. 4. Form scripts. 5. Reports. 6. Migration patch, docs, regression run.

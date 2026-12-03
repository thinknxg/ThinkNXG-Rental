# JCR-wise consolidated Sales Invoices

## Architecture (before this change)
- `JCR Billing Schedule` (one row per job line and billing period: Contract / Excess / Final Excess, status Pending / Invoiced / No Charge) is created from a submitted `Job Completion Report` (`jcr_billing._generate_periods`, formerly the body of `generate_jcr_billing`).
- `jcr_billing._create_invoice(schedule_names)` builds one Sales Invoice for any set of schedule rows (a title row per job line, then a row per period) and stamps `sales_invoice`, `billed`, `status`, tax and total back on the rows. It already supported rows of several JCRs of one customer; that is what **make_combined_invoice** (JCR form, Rental Contract form, Command Center) uses.
- The daily job `run_daily_jcr_billing` and the JCR form button called `generate_jcr_billing`, which called `make_sales_invoice` once per schedule row, so a JCR with N job lines produced N invoices for the same period.

## What changed
- `generate_jcr_billing`, the daily job and the schedule-form button now all go through `invoice_schedules()`, which splits the due rows with `invoice_groups()` and calls the existing `_create_invoice` once per group.
- **Group = customer + company + tax template + JCR + billing month** (the month a period starts in). All job lines of a JCR, and both their contract and excess periods of that month (e.g. contract 1-15 Jan and excess 16-31 Jan, lines erected on different dates), are rows of one Sales Invoice. A different JCR, month, customer, company or tax template is a different invoice.
- **Customer-wise combination is kept.** `make_combined_invoice` is unchanged (everything selected goes on one invoice). New setting *Rental Settings → Combine a Customer's JCRs on One Invoice (Automatic Billing)*: when on, the daily job puts the JCRs of one customer that fall due in the same period on one invoice. Off by default (same as before: invoices per JCR).
- Sales Invoice posting date is the billing-cycle date: the month-end date for the "bill before month end" run (as before, due date is that date too), otherwise today. `_create_invoice` now honours the posting date it was given (it ignored it before) and sets `set_posting_time`.
- The schedule-form button invoices the clicked period together with the other uninvoiced periods of the same JCR and period.
- Safety: rows are locked `FOR UPDATE` and their invoice reference is re-read under the lock (a concurrent request waits, then is refused as already invoiced); each invoice is created under a savepoint, so a failure leaves schedules Pending and no invoice; the daily job commits per JCR (or per customer) and rolls back that unit on error. Cancelling or deleting an invoice resets its schedule rows to Pending (existing hook), after which they are invoiced again, together.
- Item rows, rates, quantities, taxes, income account, cost centre, project, LPO and amendment traceability are produced by the unchanged `_period_rows` / `_create_invoice` code.

## Notes
- No new DocType; one new Check field on Rental Settings (`consolidate_auto_invoices_by_customer`, default off). No patch is needed.
- The billing month is the month of a period's start date; a contract period running over a month end belongs to the month it starts in. Several months billed in one run give one invoice per month; *Create Combined Invoice* still puts any selection on one invoice.

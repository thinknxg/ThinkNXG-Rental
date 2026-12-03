# HOC Amendments, Job Completion Reports and Billing (2.11)

## How it works
- The lines of a submitted Hire Order Contract (HOC) are **revision 0** and are never edited.
- A change is a **Hire Order Contract Amendment** (HOC-AMD / `HOCA-…`) with job lines that **ADD**, **MODIFY** or **CANCEL** a contract line. Fields changed are quantity, included days, contract rate, excess rate and basis, location, rotations and a one-time additional charge.
- Workflow: Draft → Pending Approval → Approved → Effective (Rejected, Cancelled and Superseded as side states). The status is moved only by the buttons (Send for Approval, Recall, Approve, Reject, Cancel Amendment); approval needs the Rental Manager or System Manager role and is enforced on the server. Revision numbers are assigned at approval.
- The terms in force on a date are the original line plus approved amendment lines whose effective date is on or before it (`services/hoc_revisions.resolve`). A Job Completion Report (JCR) row uses the revision in force on its **erection date** and stores the amendment, line and revision it used, together with original, previous, current, total and outstanding quantities. A JCR cannot exceed the revised quantity, cannot use a cancelled line or a line before its effective date. A quantity cannot be reduced below what is already reported.
- Billing is created from the terms stored on each JCR line, so earlier JCRs, billing schedules and Sales Invoices keep their values. Each billing schedule row carries the HOC, amendment, revision, contract item, rate, one-time charge, tax and total. The one-time additional charge of an added/amended line is billed once, on the first JCR of that revision, as its own invoice row.
- A billing period can be on one Sales Invoice only (checked on the server under a row lock). Deleting or cancelling the invoice releases the period for re-billing. Stock, ownership and accounting ledgers are not touched.
- Sales Invoices carry HOC, amendment, job line and revision (header and item rows).

## Where
- On the HOC: **Amendments** menu (Create Amendment, Amendment History, Current Approved Revision, Compare Revisions, JCR for the current revision).
- Amendment form: Load Job Line, before/after comparison, workflow buttons.
- Reports (desk and Command Center): HOC Amendment Register, HOC Revision Comparison, Job-wise Completion Report, Amended Job Line Register, JCR Pending Billing Report, HOC-wise Billing Summary, Amendment-wise Billing Summary, Unbilled Hire Charges Report, Sales Invoice Traceability Report. Common filters: Company, Customer, Project, HOC, Amendment, Job Type, Job Location, From/To Date, Billing Status.

## Upgrade
```
bench get-app <repo> --branch feature/hoc-amendment-jcr-billing   # or pull the branch
bench --site <site> migrate
bench build --app thinknxg_rental && bench restart
```
Migrate adds the DocTypes, fields and custom fields and runs `patches.v2_11.hoc_amendment_traceability` (idempotent). It sets contract item, rate and total on existing billing schedules, copies HOC to existing invoices, and does not change any quantity, rate, invoice or amount, and creates no amendment. Existing JCR lines count as revision 0.
Backup the site before upgrading. Roll back by restoring the backup.

## Limits
- An amendment applies from its effective date; JCR rows erected earlier keep their original terms (no retroactive repricing). Reprice earlier work through a credit note and new invoice.
- Weekly invoicing frequency and per-line tax category are not covered. Tax follows the HOC tax template.
- The pro forma projection of unreported jobs uses the revision in force today; pre-billing of an amendment-added line is not netted against earlier pro formas.

## Tests
`bench --site <site> run-tests --module thinknxg_rental.tests.test_hoc_amendments` (amendment, JCR, billing, invoice, history) and `...test_hoc_reports` (reports, patch). Full app suite: `run-tests --app thinknxg_rental`.

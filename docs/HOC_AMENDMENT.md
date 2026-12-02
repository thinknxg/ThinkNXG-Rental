# Hire Order Contract amendments and revision-based billing

Version 2.11. Branch `feature/hoc-amendment-jcr-billing`.

```
Hire Order Contract  ->  Contract Amendment  ->  Approval  ->  Revision in force  ->  Job Completion Report
                                                                                   ->  JCR Billing Schedule  ->  Sales Invoice
```

## Audit: what existed

| Area | Before |
|---|---|
| Changing a signed contract | Only Frappe's cancel-and-amend (`amended_from`), which cancels the contract and everything linked to it. Not usable once Job Completion Reports or invoices exist. |
| Job lines | `Hire Order Contract Item`: job type, quantity (jobs), contract days, rotations (`nxg_duration`), contract charge, excess basis and rate. |
| JCR | `validate_lines` copied the rates, days and quantity from the contract row on every save. |
| Billing | `services/jcr_billing.py` reads the terms stored on each JCR line, so it follows whatever the JCR line holds. |
| Pro forma | Jobs without a JCR were priced from the contract rows. |

Nothing was duplicated: the amendment sits next to the contract, and JCR, billing schedule, pro forma and Sales Invoice are the existing documents.

## What was added

| Piece | Purpose |
|---|---|
| **Hire Order Contract Amendment** (submittable, `HOCA-.YYYY.-.#####`) | The header: contract, type, reason, effective date, status, revision number, previous revision, prepared / approved by, value before and after. |
| **HOC Amendment Job Line** (child) | One revision of one contract job line (action ADD, MODIFY or CANCEL): original job line, previous and new revision, terms before and after, effective date, status. |
| `services/hoc_revisions.py` | `terms(line, date)` = the line as contracted with every approved revision whose date has been reached applied in order. JCR, open jobs, pro forma and contract value all read the terms from here. |
| JCR fields | Header **Approved Amendment**, **Project**; per row **Amendment**, **Contract Revision**, **Revision No.** |
| Fields on the contract | `Added by Amendment` on job lines and materials added by an amendment. Nothing existing is overwritten. |
| Report **HOC Revision History** | Every revision of every line with before / after terms, status and approver. |
| Daily task | Approved amendments whose effective date has arrived become Effective. |

## Workflow

`Draft -> Pending Approval -> Approved -> Effective`, plus `Rejected`, `Cancelled`, `Superseded`.

- Only a submitted, not cancelled contract can be amended.
- **Send for Approval** (any Rental User), **Approve / Reject / Cancel** (Rental Manager or System Manager only; enforced on the server).
- Approval submits the amendment (docstatus 1). If the effective date has passed it becomes Effective at once; otherwise the daily task makes it Effective on its date.
- When a revision takes effect the revision it replaces is **Superseded**; an amendment whose lines are all superseded becomes Superseded.
- A draft or pending amendment changes nothing.
- The workflow is enforced by whitelisted methods with role checks (the same pattern as Subcontracting) and not by a Workflow record, because *Effective* and *Superseded* are moved by the system on dates and by later revisions, which a Workflow record cannot do.

## Revision rules

- Revision 0 is the line as contracted; every amendment line is the next revision of its line (`previous_revision` links back). Revision numbers of amendments follow the order of approval.
- ADD creates a new row on the contract when the amendment takes effect (with the job type's rental items added to the materials). Until then it is not part of the contract and cannot be reported.
- MODIFY changes quantity, contract days, rotations, contract charge, excess charge and basis, contract charge billing. Blank revised fields keep the current value.
- CANCEL stops new jobs on the line. Jobs already reported, their reports and invoices stay as they are.
- A revision cannot take the capacity (quantity x rotations) below the jobs already reported.
- The effective date must be after the effective date of the line's previous revision. Another amendment waiting for approval or for its effective date that touches the same line blocks approval ("conflicting amendment").
- The amendment type is checked: Addition (ADD only), Cancellation (CANCEL only), Reduction (must lower quantity or rotations), Extension (must raise days or rotations), Rate Revision (rates only).
- An amendment used by a Job Completion Report cannot be cancelled. A later revision must be cancelled before an earlier one; cancelling it makes the earlier revision Effective again.
- Previously submitted Sales Invoices are never touched.

## Job Completion Report and billing

- A new JCR row takes the revision in force **on its erection date**. A different approved revision can be picked in *Contract Revision*, but only the one in force on that date is accepted.
- The row stores the revision it used. A submitted JCR keeps it when saved again (for example when a dismantle is recorded). JCRs made before this version have no revision and keep the terms as contracted.
- Billing reads the terms stored on the JCR row, so contract charge, excess charge, contract days and billing of each report follow its own revision. Two reports of one line can bill at different rates.
- Choosing an **Approved Amendment** on the JCR (or Create > Job Completion Report on the amendment) takes only the job lines that amendment changed or added.
- Pro forma: jobs not yet reported are priced from the revision in force.
- The contract's own total (`total_contract_amount`) stays the original figure. `hoc_revisions.contract_value()` gives the value with the revisions in force, and each amendment shows value before and after.

## Not included

- Contract Start / End Date, Minimum Hire Period, Additional Charges and Tax Category lines of the brief are not separate fields: the contract has no per-line dates (JCR rows carry erection dates), the minimum hire period is the contract days, and additional charges and tax come from the contract, which has no per-line equivalent to revise.
- The *Item* of the brief is the Job Type (a Job Type is an Item here).
- Material reservation, delivery and the Rental Contract are not re-issued: materials of an added line are added to the contract's materials and are reserved and dispatched with the existing documents. Quantity changes on existing lines do not change the materials table.
- The Hire Order Contract print, the Command Center contract page and Subcontract Work Orders still show the contract as signed. They do not read the revisions yet; the amendment documents, the revision history report and the JCR do.
- The brief supplied was cut off after the JCR section, so anything beyond it (for example extra reports or notifications) is not covered.

## Tests

`thinknxg_rental/tests/test_hoc_amendment.py` (22 tests): workflow and permissions, original line untouched, effective dates, revision chain and superseding, conflicts, amendment types, JCR revision stamping and persistence, billing amounts (contract and excess), add / cancel lines, capacity rule, pro forma, cancel rules, contract value.

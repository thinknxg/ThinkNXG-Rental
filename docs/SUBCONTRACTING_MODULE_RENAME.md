# Subcontracting module rename

The rental app's Frappe module `Subcontracting` is now `ThinkNXG Rental Subcontracting`.

## Why
ERPNext v16 has its own module called `Subcontracting` (Subcontracting Order, Receipt, BOM and their child tables). Frappe's module
namespace is flat: a Module Def is named after the module, and `scrub(module)` picks the app and Python package for every DocType in it.
Both apps declared `Subcontracting`; this app is loaded after ERPNext, so it won, and ERPNext's DocTypes were imported from
`thinknxg_rental.subcontracting.doctype.*`. Result: `No module named 'thinknxg_rental.subcontracting.doctype.subcontracting_receipt_supplied_item'`
while installing ERPNext into a bench that has this app.

## What changed
- `modules.txt`: `Subcontracting` -> `ThinkNXG Rental Subcontracting`
- package folder `thinknxg_rental/subcontracting` -> `thinknxg_rental/thinknxg_rental_subcontracting` (git rename, history kept)
- `"module"` in the 46 DocType / Report / Workspace JSON files
- Python / JS dotted paths `thinknxg_rental.subcontracting.*` -> `thinknxg_rental.thinknxg_rental_subcontracting.*` (hooks, JS client calls, tests, imports)
- patch `patches/v2_12/rename_subcontracting_module.py` (pre_model_sync)
- test `tests/test_module_names.py`

Not changed: DocType, Report and Workspace names, table names, fieldnames, roles, permissions, URLs (`/rental/admin/subcontracting/...`),
the `Subcontracting Settings` DocType, the `services/subcontracting*.py` helpers. No data is touched.

## Upgrade
```
cd apps/thinknxg_rental && git pull
bench --site <site> migrate
bench build --app thinknxg_rental
bench --site <site> clear-cache && bench restart
```
Take a backup first (`bench --site <site> backup`). The patch runs before the DocType sync, moves this app's records to the new module and
returns the shared `Subcontracting` Module Def to ERPNext. It is idempotent.

## Verify
1. `bench --site <site> console`: `from frappe.modules.utils import get_module_app; get_module_app("Subcontracting")` -> `erpnext`; `get_module_app("ThinkNXG Rental Subcontracting")` -> `thinknxg_rental`
2. `frappe.db.get_value("DocType", "Subcontract Work Order", "module")` -> `ThinkNXG Rental Subcontracting`; `... "Subcontracting Order"` -> `Subcontracting`
3. ERPNext: create a Subcontracting Order and Receipt (needs a subcontracted item and BOM).
4. Rental: open Subcontract Work Order, Progress, Settlement; the Subcontracting workspace; run Subcontract Cost Analysis.
5. Fresh bench: `bench new-site ... --install-app erpnext --install-app thinknxg_rental` completes.
6. `bench --site <site> run-tests --app thinknxg_rental --module thinknxg_rental.tests.test_module_names`

## Workspace rename
The workspace "Subcontracting" is now "Rental Subcontracting" (file `workspace/rental_subcontracting/rental_subcontracting.json`: name, label,
title and the page heading). Patch `patches/v2_12/rename_subcontracting_workspace.py` renames the existing page on a site (`rename_doc`, so
links follow and the page keeps its changes); if the sync already created the new page, the stale copy is removed. The sidebar section
"Subcontracting" and the Command Center are unchanged.

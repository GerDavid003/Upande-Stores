# Transit Driver & Vehicle + MR Pending Qty Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Require driver name + vehicle on Add to Transit stock entries (copied and locked on End Transit), show them on the Transit Tracker, and show requested / transferred / pending Material Request quantities on the direct Material Transfer Tracker.

**Architecture:** Two Custom Fields on Stock Entry (in the app's `custom/stock_entry.json`), enforced and copied by a new Stock Entry `validate` hook in `overrides/stock_entry.py`. The two existing Script Reports gain columns/filters; the direct report enriches its rows with Material Request Item figures by primary-key lookup.

**Tech Stack:** Frappe/ERPNext v16.51, Python, Script Reports, `IntegrationTestCase`.

**Spec:** `docs/superpowers/specs/2026-12-14-transit-driver-vehicle-and-mr-pending-design.md`

## Global Constraints

- App root: `/home/david/frappe/kaitet-bench/apps/upande_stores`; branch `feature/transit-driver-vehicle`; site `david.local`.
- Run tests from `/home/david/frappe/kaitet-bench`: `bench --site david.local run-tests --module <dotted.module>`.
- Field names exactly: `custom_driver_name` (Data, label "Driver Name"), `custom_vehicle` (Link → Vehicle, label "Vehicle Registration"). Both `"module": "Upande Stores"` so `uninstall.before_uninstall` removes them.
- `depends_on`: `eval:doc.add_to_transit || doc.outgoing_stock_entry`; `mandatory_depends_on`: `eval:doc.add_to_transit`; `read_only_depends_on`: `eval:doc.outgoing_stock_entry`; not `allow_on_submit`; `no_copy` 0.
- Parameterised SQL only. Keep report performance: no join over all Material Requests; MR data by `name IN %(...)s` lookup.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A Material Transfer *without* Add to Transit and no driver/vehicle must save fine (no regression on direct moves) — Task 1 test.
2. Driver name of only spaces counts as missing — Task 1 test.
3. A hand-built End Transit entry with different driver/vehicle is overwritten from the dispatch — Task 1 test.
4. Matched (no link) transit rows still render with blank driver/vehicle, and the vehicle filter excludes them — Task 2 test.
5. Direct report rows without a Material Request keep pending columns blank and are excluded by Pending Only — Task 3 test.

---

### Task 1: Driver & vehicle fields, validation and End Transit copy

**Files:**
- Modify: `upande_stores/upande_stores/custom/stock_entry.json` (add two entries to `custom_fields`, same shape as existing ones in `custom/material_request.json`)
- Modify: `upande_stores/overrides/stock_entry.py` (add `validate_transit_driver_vehicle`)
- Modify: `upande_stores/hooks.py` (Stock Entry `validate` becomes a list: existing `inherit_accounting_dimensions_from_material_request`, then `validate_transit_driver_vehicle`)
- Modify: `upande_stores/tests/transfer_tracker_fixtures.py`
- Test: `upande_stores/overrides/test_stock_entry_transit.py` (new)

**Interfaces:**
- Produces: `validate_transit_driver_vehicle(doc, method=None) -> None` in `upande_stores/overrides/stock_entry.py`.
- Produces (fixtures): `TEST_VEHICLE = "_TEST 001T"`, `TEST_DRIVER = "Test Driver"`, `make_test_vehicle(plate: str = TEST_VEHICLE) -> str` (creates the Vehicle if missing: make/model "Test", `last_odometer` 1, `uom` the first existing UOM such as "Litre", `fuel_type` "Diesel"; returns name). `transfer(...)` and `transfer_two_lines(...)`: when `add_to_transit` is truthy and the caller passed no `custom_driver_name`/`custom_vehicle`, default them to `TEST_DRIVER` / `make_test_vehicle()`. `_entry`/`transfer` gain `row_extra: dict | None = None`, merged into the item row (Task 3 uses it for `material_request`/`material_request_item`).

Field position: `insert_after: "add_to_transit"` for `custom_driver_name`, `insert_after: "custom_driver_name"` for `custom_vehicle`. `stock_entry.json` also carries a `field_order` Property Setter — add both fieldnames to its list right after `add_to_transit` so the form shows them there. After editing the JSON run `bench --site david.local migrate` (or `bench --site david.local execute frappe.modules.utils.sync_customizations --kwargs "{'app': 'upande_stores'}"`) and confirm both columns exist on `tabStock Entry`.

Behaviour of `validate_transit_driver_vehicle` (spec Part 1):
- Only when `doc.purpose == "Material Transfer"`.
- `custom_driver_name` is stripped of surrounding whitespace first.
- If `doc.outgoing_stock_entry`: set both fields from the outgoing entry's values (blank stays blank), then return.
- Elif `doc.add_to_transit` and either field empty: `frappe.throw(_("Driver Name and Vehicle Registration are required when Add to Transit is ticked"), title=_("Missing Transport Details"))`.

- [ ] **Step 1: Write failing tests** in `test_stock_entry_transit.py` (`IntegrationTestCase`; use fixtures `make_store_item`, `receive_stock`, `transfer`, `STORE_A`, `STORE_B`, `TRUCK`):
  - `test_add_to_transit_requires_driver_and_vehicle`: `transfer(..., add_to_transit=1, custom_driver_name="", custom_vehicle="", submit=False)` raises `frappe.ValidationError`; same with only driver set; same with driver `"   "` and a vehicle.
  - `test_plain_transfer_needs_nothing`: `transfer(item, STORE_A, STORE_B, 1)` with no driver/vehicle succeeds (docstatus 1).
  - `test_driver_name_is_stripped`: dispatch with `custom_driver_name="  John Doe "` saves as `"John Doe"`.
  - `test_end_transit_copies_from_dispatch`: dispatch with `TEST_DRIVER`/`TEST_VEHICLE`; `make_stock_in_entry(send.name)` from `erpnext.stock.doctype.stock_entry.stock_entry`, set `t_warehouse = STORE_B` on rows, insert → `custom_driver_name == TEST_DRIVER`, `custom_vehicle == TEST_VEHICLE`.
  - `test_end_transit_overwrites_different_values`: as above but set `custom_driver_name="Someone Else"` and a second vehicle (`make_test_vehicle("_TEST 002T")`) on the receipt before insert → values reset to the dispatch's.
  - `test_end_transit_of_blank_dispatch_stays_blank`: dispatch then `frappe.db.set_value("Stock Entry", send.name, {"custom_driver_name": "", "custom_vehicle": ""})` (simulating a pre-feature entry); receipt with values typed in → both blank after insert.
- [ ] **Step 2: Run** `bench --site david.local run-tests --module upande_stores.overrides.test_stock_entry_transit` — expect failures (fields/hook missing).
- [ ] **Step 3: Implement** the JSON fields, migrate, the hook function, the hooks.py list, and the fixture changes above.
- [ ] **Step 4: Run** the new module, then `upande_stores.upande_stores.report.material_transfer_transit_tracker.test_material_transfer_transit_tracker`, `upande_stores.upande_stores.report.material_transfer_tracker.test_material_transfer_tracker` and `upande_stores.overrides.test_stock_entry` — all OK.
- [ ] **Step 5: Commit** `feat(stock-entry): require driver and vehicle on transit entries`.

### Task 2: Transit Tracker — Driver / Vehicle columns and filter

**Files:**
- Modify: `upande_stores/upande_stores/report/material_transfer_transit_tracker/material_transfer_transit_tracker.py` (`get_columns`, `get_linked_rows`, `get_unlinked_rows`)
- Modify: `.../material_transfer_transit_tracker.js` (filter)
- Test: `.../test_material_transfer_transit_tracker.py`

**Interfaces:**
- Consumes: Task 1 fields and fixtures (`TEST_DRIVER`, `TEST_VEHICLE`, `make_test_vehicle`).
- Produces: row keys `driver_name`, `vehicle`; filter key `vehicle`.

Both row queries select `se.custom_driver_name AS driver_name, se.custom_vehicle AS vehicle` from the *sending* entry. Columns right after Transit Warehouse: `{"label": "Driver Name", "fieldname": "driver_name", "fieldtype": "Data", "width": 140}`, `{"label": "Vehicle Registration", "fieldname": "vehicle", "fieldtype": "Link", "options": "Vehicle", "width": 130}`. Filter `vehicle` (Link → Vehicle, label "Vehicle Registration"), applied as `se.custom_vehicle = %(vehicle)s` in both queries alongside the existing optional filters.

- [ ] **Step 1: Write failing tests:**
  - `test_linked_row_shows_driver_and_vehicle`: Add to Transit send with `custom_driver_name="Jane Driver"`, `custom_vehicle=TEST_VEHICLE` → its row has `driver_name == "Jane Driver"`, `vehicle == TEST_VEHICLE`.
  - `test_vehicle_filter`: two sends on `TEST_VEHICLE` and `make_test_vehicle("_TEST 002T")`; `run(vehicle="_TEST 002T")` returns only the second send's row.
  - `test_matched_row_blank_driver_and_vehicle`: plain transfer STORE_A → TRUCK (no Add to Transit) → its Matched row has empty `driver_name`/`vehicle`; `run(vehicle=TEST_VEHICLE)` excludes it.
- [ ] **Step 2: Run** the transit test module — new tests fail.
- [ ] **Step 3: Implement** columns, selects, filter (py + js).
- [ ] **Step 4: Run** the transit test module — all OK.
- [ ] **Step 5: Commit** `feat(reports): driver and vehicle on transit tracker`.

### Task 3: Direct report — Material Request pending quantities

**Files:**
- Modify: `upande_stores/upande_stores/report/material_transfer_tracker/material_transfer_tracker.py`
- Modify: `.../material_transfer_tracker.js` (Pending Only checkbox)
- Test: `.../test_material_transfer_tracker.py`

**Interfaces:**
- Consumes: Task 1 fixture `transfer(..., row_extra=...)`; `upande_stores.tests.test_helpers.make_material_request(items, material_request_type="Material Transfer")` (returns an inserted, unsubmitted MR — submit it; its default item is `_Test Item` in warehouse `Stores - KR`, pass `item_code`/`qty`/`uom`/`stock_uom`/`warehouse` to match a `make_store_item()` item and `STORE_B`).
- Produces: row keys `requested_qty`, `transferred_qty`, `pending_qty`, `mr_status`; filter key `pending_only`.

Approach: query also selects `d.material_request_item`. After the query, collect distinct non-empty `material_request_item` values, fetch `name, stock_qty, ordered_qty` from `tabMaterial Request Item` and `name, status` from `tabMaterial Request` with `name IN %(names)s`, then set per row: `requested_qty = stock_qty`, `transferred_qty = ordered_qty`, `pending_qty = max(flt(stock_qty) - flt(ordered_qty), 0)`, `mr_status`. Rows without an MR item keep these as `None` (blank). `pending_only`: keep rows with `pending_qty > 0` and `mr_status not in ("Stopped", "Closed", "Cancelled")` (filter in Python after enrichment). Columns after Requested By: Requested Qty, Transferred to Date, Pending Qty (Float, `disable_total: 1` each), MR Status (Data). Drop the helper `material_request_item` key from output or leave it unlisted in columns.

- [ ] **Step 1: Write failing tests:**
  - `test_partially_transferred_request_shows_pending`: MR line qty 10 for item → STORE_B, submit; `transfer(item, STORE_A, STORE_B, 6, row_extra={"material_request": mr.name, "material_request_item": mr.items[0].name})` → row: `requested_qty == 10`, `transferred_qty == 6`, `pending_qty == 4`, `mr_status` in ("Partially Ordered", "Partially Received", "Pending") — assert `== frappe.db.get_value("Material Request", mr.name, "status")`.
  - `test_fully_transferred_request_shows_zero`: second transfer of 4 → both rows show `pending_qty == 0`.
  - `test_row_without_request_is_blank`: plain transfer → `requested_qty`, `pending_qty` are `None`.
  - `test_pending_only`: with one partial-MR row and one no-MR row, `pending_only=1` returns only the partial row; after `frappe.db.set_value("Material Request", mr.name, "status", "Stopped")` it returns none.
- [ ] **Step 2: Run** the direct test module — new tests fail.
- [ ] **Step 3: Implement** enrichment, columns, filter (py + js).
- [ ] **Step 4: Run** the direct test module — all OK; then time a real run on Karen Roses, 2026-06-01 → 2026-12-14 (execute takes a `frappe._dict` of filters, so call it from `bench --site david.local console` or a temporary script) — completes in a few seconds, as before.
- [ ] **Step 5: Commit** `feat(reports): material request pending qty on transfer tracker`.

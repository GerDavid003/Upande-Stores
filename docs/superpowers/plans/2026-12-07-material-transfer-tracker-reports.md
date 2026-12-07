# Material Transfer Tracker Reports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two Script Reports in upande_stores — *Material Transfer Tracker* (direct store-to-store lines)
and *Material Transfer Transit Tracker* (one row per transit send, linked via ERPNext or matched FIFO,
with received/balance/days/status and a "View receipts" dialog).

**Architecture:** Pure logic (status, ageing, days, FIFO allocation, UOM conversion) lives in one shared
module with fast unit tests. Each report's `.py` does bounded, parameterised SQL and hands rows to the
shared logic. The transit report builds Linked rows from `Stock Entry Detail.ste_detail` and Unlinked rows
from Stock Ledger Entry on transit warehouses, then merges both.

**Tech Stack:** Frappe v16 / ERPNext v16.51 Script Reports (Python + JS), MariaDB,
`frappe.tests.IntegrationTestCase` / `UnitTestCase`.

**Spec:** `docs/superpowers/specs/2026-12-07-material-transfer-tracker-reports-design.md` — read it first;
columns, filters, statuses and FIFO rules are defined there and not repeated here.

## Global Constraints

- Site `david.local`; run tests with `bench --site david.local run-tests --module <dotted.module>`.
  If collection fails with the Price List bootstrap error, fall back to a temp `bench execute` script
  with savepoints (see memory note on manual verification).
- Tabs for indentation, matching the app.
- Report folders: `upande_stores/upande_stores/report/<snake_name>/` (module "Upande Stores");
  report names exactly `Material Transfer Tracker` and `Material Transfer Transit Tracker`;
  `ref_doctype: Stock Entry`, `report_type: Script Report`, `is_standard: Yes`, `add_total_row: 1`,
  roles Stock User, Stock Manager, System Manager. Model the JSON on
  `apps/upande_kaitet/upande_kaitet/upande_kaitet/report/material_transfer_transit_tracker/material_transfer_transit_tracker.json`
  with module changed.
- Flower roots, verbatim: `Cut Flowers`, `Roses`, `Flowers Purchased (Sprays & Carnations)` — exclude
  each and all descendants (nested set).
- Transit warehouse = `Warehouse.warehouse_type = 'Transit'`.
- No vehicle registration, no remarks; Material Request columns only on the direct report.
- No new custom fields, doctypes, indexes or patches. Do not reference `custom_end_transit_entry`.
- Parameterised SQL only (`%(name)s`); never format user input into SQL.
- Every query bounded by company + posting-date range, except FIFO history which is bounded by
  (transit warehouse, item) pairs taken from `tabBin`.
- Ageing labels exactly: `0-2`, `3-7`, `8-14`, `15+`.
- Statuses exactly: `Not Received`, `Partially Received`, `Fully Received`, `Over Received`,
  `Closed – Sold/Issued from Transit`; suffix ` (Draft Receipt Pending)` when draft receipts exist and
  balance > 0.
- Link Type values exactly: `Linked`, `Matched (no link)`.
- Work on branch `feature/material-transfer-trackers` created from the current HEAD of upande_stores.

## Review Focus

1. **Receipt entered in a different UOM than the send** (e.g. send 96 Piece(s) @0.25 kg, receive 24
   Kilogram) — received/balance in row UOM must still read 96/0 Piece(s). Test in Task 3.
2. **Two partial receipts on one linked line** — exactly one row, received = sum. Test in Task 3.
3. **Unlinked send loaded before From Date and received inside the range** — the older send must
   consume the outflow first; in-range send must not be credited with it. Test in Task 4.
4. **Cancelled receipts / cancelled sends** — never counted (`docstatus = 2`, `is_cancelled = 1`). Tests in
   Tasks 3 and 4.
5. **Same outgoing entry has two lines of the same item** — linked rows stay separate (keyed on
   `ste_detail`, not item_code). Test in Task 3.

---

### Task 1: Shared logic module

**Files:**
- Create: `upande_stores/upande_stores/report/__init__.py` (empty, if missing)
- Create: `upande_stores/upande_stores/report/transfer_tracker_utils.py`
- Test: `upande_stores/upande_stores/report/test_transfer_tracker_utils.py`

**Interfaces:**
- Produces (all in `upande_stores.upande_stores.report.transfer_tracker_utils`):
  - `FLOWER_ITEM_GROUP_ROOTS: tuple[str, ...]`
  - `get_flower_item_groups() -> list[str]` — roots that exist plus all descendants.
  - `get_transit_warehouses(company: str | None = None) -> list[str]`
  - `get_ageing_bucket(days: int) -> str`
  - `get_days_in_transit(posting_date, balance: float, last_outflow_date, as_of) -> int` — balance > 0 →
    `as_of - posting_date`; else `last_outflow_date - posting_date` (0 if no outflow date).
  - `get_status(sent: float, received: float, sold_issued: float = 0, draft: float = 0) -> str` — compare
    with `flt(..., 6)`; sold_issued > 0 and received + sold_issued >= sent and received < sent →
    `Closed – Sold/Issued from Transit`.
  - `to_row_uom(stock_qty: float, conversion_factor: float) -> float` — `stock_qty / (cf or 1)`.
  - `fifo_allocate(sends: list[dict], outflows: list[dict]) -> dict[str, list[dict]]` — both lists for one
    (warehouse, item) key, pre-sorted chronologically; `sends` items have `name` and `qty` (stock qty);
    `outflows` items have `qty` (positive stock qty) plus any passthrough fields. Returns
    `{send_name: [ {**outflow_fields, "qty": allocated_qty}, ... ]}`; an outflow may split across sends;
    leftover outflow qty after all sends are exhausted is dropped. An outflow is only allocated to sends
    whose `posting_datetime` <= the outflow's `posting_datetime`; if no such send has balance, that part
    is dropped.

- [ ] **Step 1: Create branch, commit the spec**

```bash
cd apps/upande_stores && git checkout -b feature/material-transfer-trackers
git add docs/superpowers/specs/2026-12-07-material-transfer-tracker-reports-design.md docs/superpowers/plans/2026-12-07-material-transfer-tracker-reports.md
git commit -m "docs: material transfer tracker reports design and plan"
```

- [ ] **Step 2: Write failing tests** (`class TestTransferTrackerUtils(UnitTestCase)`; use
  `IntegrationTestCase` only for the two DB-backed tests)

  - `test_ageing_buckets`: 0→`0-2`, 2→`0-2`, 3→`3-7`, 7→`3-7`, 8→`8-14`, 14→`8-14`, 15→`15+`.
  - `test_status`: (10,0)→`Not Received`; (10,4)→`Partially Received`; (10,10)→`Fully Received`;
    (10,11)→`Over Received`; (10,4,draft=3)→`Partially Received (Draft Receipt Pending)`;
    (10,10,draft=3)→`Fully Received`; (10,4,sold_issued=6)→`Closed – Sold/Issued from Transit`.
  - `test_days_in_transit`: posted 2026-12-01, balance 5, as_of 2026-12-07 → 6; balance 0, last outflow
    2026-12-03 → 2.
  - `test_to_row_uom`: (24, 0.25)→96; (5, 0)→5.
  - `test_fifo_split`: sends A(10, d1), B(5, d2); outflows X(12, d3) → A:[12→10], B:[2]; i.e.
    `sum(A)=10`, `sum(B)=2`.
  - `test_fifo_respects_time`: send A(10, d2); outflow X(4, d1) → nothing allocated.
  - `test_fifo_excess_dropped`: send A(3, d1); outflow X(5, d2) → A:[3].
  - `test_flower_groups` (Integration): result contains `Cut Flowers`, `Spray Roses`,
    `Standard Roses - Intermediate`, `Roses`; does not contain `Hardware Items` or
    `Roses Chemical Spray Products`.
  - `test_transit_warehouses` (Integration): `get_transit_warehouses("Karen Roses")` contains
    `Delivery Truck - KR`, not `General Store Karen - KR`.

- [ ] **Step 3: Run — expect ImportError failures**

Run: `bench --site david.local run-tests --module upande_stores.upande_stores.report.test_transfer_tracker_utils`

- [ ] **Step 4: Implement the module** (`get_flower_item_groups` via `frappe.utils.nestedset.get_descendants_of`)

- [ ] **Step 5: Run — expect all PASS**

- [ ] **Step 6: Commit** — `feat(reports): shared transfer tracker logic`

---

### Task 2: Material Transfer Tracker (direct report)

**Files:**
- Create: `upande_stores/upande_stores/report/material_transfer_tracker/{__init__.py, material_transfer_tracker.json, material_transfer_tracker.py, material_transfer_tracker.js}`
- Create: `upande_stores/upande_stores/tests/transfer_tracker_fixtures.py`
- Test: `upande_stores/upande_stores/report/material_transfer_tracker/test_material_transfer_tracker.py`

**Interfaces:**
- Consumes: `get_flower_item_groups`, `get_transit_warehouses` (Task 1).
- Produces:
  - `execute(filters: dict | None) -> tuple[list[dict], list[dict]]`
  - Fixture helpers (in `transfer_tracker_fixtures.py`, reused by Tasks 3–4):
    `make_store_item(stock_uom="Nos", uom_conversions: dict[str, float] | None = None, item_group="Hardware Items") -> str`;
    `make_rose_item() -> str` (first existing item in a `Standard Roses%` group, else skip);
    `receive_stock(item_code, warehouse, qty, posting_date=None) -> str`;
    `transfer(item_code, s_wh, t_wh, qty, uom=None, add_to_transit=0, posting_date=None, submit=True) -> frappe Document`.
    Constants `COMPANY="Karen Roses"`, `STORE_A="General Store Karen - KR"`,
    `STORE_B="General Store Kapkolia - KR"`, `TRUCK="Delivery Truck - KR"`. Posting dates set with
    `set_posting_time=1`.

SQL: drive from `tabStock Entry` (`purpose='Material Transfer'`, `add_to_transit=0`,
`IFNULL(outgoing_stock_entry,'')=''`, company, posting_date range, docstatus filter) join detail, join
`tabItem` for item_group; exclude `item_group IN %(flower_groups)s` and lines whose `s_warehouse` or
`t_warehouse` is in the transit list; left join `tabMaterial Request` for `owner AS requested_by`.
Farm/BU: `COALESCE(NULLIF(d.farm,''), se.farm)`, same for business_unit. Amount = `d.amount`;
valuation rate = `d.valuation_rate`. Order: posting_date desc, name, idx. Filters and columns per spec.
JS: filters per spec, company default `frappe.defaults.get_user_default("Company")`, from_date
`frappe.datetime.add_days(frappe.datetime.get_today(), -30)`, both dates `reqd: 1`.

- [ ] **Step 1: Write failing tests** (`IntegrationTestCase`, all docs created inside the test's rollback)
  - `test_direct_transfer_listed`: receive 10 into STORE_A, transfer 4 STORE_A→STORE_B; run report for
    COMPANY/today → one row for the item, `qty == 4`, `source_warehouse == STORE_A`,
    `target_warehouse == STORE_B`.
  - `test_rose_item_excluded`: transfer a rose item store→store (skip if none) → no row for it.
  - `test_truck_leg_excluded`: transfer STORE_A→TRUCK (plain) → no row.
  - `test_drafts_toggle`: draft transfer → absent by default, present with `include_drafts=1`,
    `status == "Draft"`.
  - `test_farm_falls_back_to_header`: line farm blank, header farm set → row farm == header farm (skip if
    no Farm exists, via `get_test_farm_and_business_unit`).
- [ ] **Step 2: Run — expect failures** (`--module upande_stores.upande_stores.report.material_transfer_tracker.test_material_transfer_tracker`)
- [ ] **Step 3: Write json, py, js**
- [ ] **Step 4: `bench --site david.local migrate`; run tests — expect PASS**
- [ ] **Step 5: Commit** — `feat(reports): Material Transfer Tracker`

---

### Task 3: Transit Tracker — Linked rows

**Files:**
- Create: `upande_stores/upande_stores/report/material_transfer_transit_tracker/{__init__.py, material_transfer_transit_tracker.json, material_transfer_transit_tracker.py}`
- Test: `upande_stores/upande_stores/report/material_transfer_transit_tracker/test_material_transfer_transit_tracker.py`

**Interfaces:**
- Consumes: Task 1 helpers; Task 2 fixtures; `erpnext.stock.doctype.stock_entry.stock_entry.make_stock_in_entry`
  to create receipts in tests.
- Produces (in the report module):
  - `execute(filters) -> tuple[list[dict], list[dict]]`
  - `get_linked_rows(filters: frappe._dict, flower_groups: list[str], transit_whs: list[str]) -> list[dict]`
  - `finalize_rows(rows: list[dict], as_of) -> list[dict]` — adds status, days, ageing, row-UOM qtys,
    value_in_transit, applies Status/Ageing/Outstanding Only filters. Each row dict carries
    `ste_detail` (outgoing line name, hidden column), `link_type`, `qty_sent`, `qty_received`,
    `qty_draft`, `qty_sold_issued`, `balance` (stock UOM), `conversion_factor`, `receipt_count`,
    `last_receipt_date`, `target_warehouses`.
  - `get_receipt_lines_linked(ste_details: list[str]) -> list[dict]` — receipt lines for those outgoing
    lines (`r.ste_detail IN`, parent `IFNULL(outgoing_stock_entry,'')!=''`, docstatus 0/1), fields:
    `ste_detail, receipt_entry, posting_date, docstatus, transfer_qty, t_warehouse, owner`. Used by both
    aggregation and the drill-down.

Linked sends query per spec (docstatus 1, add_to_transit 1, line t_warehouse in transit list, flower
exclusion, company + date range; "Outstanding Only" also includes older sends — implement as: when
`outstanding_only` is set, drop the from_date bound for linked sends and keep sends with
`per_transferred < 100`, then filter balance > 0 after aggregation). Aggregate receipt lines in Python
by `ste_detail`. Balance = `max(sent - received, 0)`. Value in transit = balance × outgoing
`valuation_rate`. No JS in this task.

- [ ] **Step 1: Write failing tests**
  - `test_two_partial_receipts_one_row`: send 10 STORE_A→TRUCK with add_to_transit; receipt 4 submitted,
    receipt 3 submitted (both via `make_stock_in_entry`, qty edited) → exactly 1 row, received 7,
    balance 3, status `Partially Received`, receipt_count 2, link_type `Linked`.
  - `test_draft_receipt_pending`: receipt 4 submitted, receipt 3 draft → received 4, qty_draft 3,
    status `Partially Received (Draft Receipt Pending)`.
  - `test_cancelled_receipt_ignored`: receipt 10 submitted then cancelled → received 0, `Not Received`.
  - `test_uom_mismatch`: item stock_uom `Kg` with `Nos` conversion 0.25; send 96 Nos; receipt line changed
    to uom `Kg` qty 12 → qty_sent 24, qty_received 12, `qty_received_uom == 48`, `balance_uom == 48`,
    `uom == "Nos"`.
  - `test_same_item_two_lines`: one send entry with two lines of the same item (6 and 4), receive line 1
    fully → two rows; first `Fully Received`, second `Not Received`.
  - `test_days_frozen_when_received`: send posted today-10, received fully today-7 → days 3, ageing `3-7`.
- [ ] **Step 2: Run — expect failures**
- [ ] **Step 3: Implement json + py (Linked only; `execute` returns linked rows through `finalize_rows`)**
- [ ] **Step 4: migrate; run tests — expect PASS**
- [ ] **Step 5: Commit** — `feat(reports): transit tracker linked rows`

---

### Task 4: Transit Tracker — Matched (no link) rows via FIFO

**Files:**
- Modify: `upande_stores/upande_stores/report/material_transfer_transit_tracker/material_transfer_transit_tracker.py`
- Test: same test file as Task 3

**Interfaces:**
- Consumes: `fifo_allocate` (Task 1), `finalize_rows` (Task 3).
- Produces:
  - `get_fifo_allocations(company: str, pairs: list[tuple[str, str]], transit_whs: list[str]) -> dict[str, list[dict]]`
    — keyed by send line name (`Stock Ledger Entry.voucher_detail_no`); allocation dicts carry
    `qty, kind ("Receipt" | "Sold / Issued"), voucher_type, voucher_no, posting_date, t_warehouse, owner`.
  - `get_unlinked_rows(filters, flower_groups, transit_whs) -> list[dict]` — same row shape as Task 3,
    `link_type = "Matched (no link)"`, `qty_draft = 0`.

Algorithm:
1. Pairs = `tabBin` rows with `warehouse IN transit_whs` (company's), item not a flower item.
2. Load SLE for those pairs (`item_code IN … AND warehouse IN …`, `is_cancelled=0`) over full history,
   ordered `posting_datetime, creation`; join Stock Entry / Stock Entry Detail via `voucher_no` /
   `voucher_detail_no` where voucher_type = 'Stock Entry'.
3. **Send** = `actual_qty > 0`, Stock Entry purpose Material Transfer, `add_to_transit = 0`, line
   `s_warehouse` not a transit warehouse. Other inflows are ignored.
4. **Outflow** = `actual_qty < 0`, excluding linked receipts (Stock Entry line whose `ste_detail` is
   set and whose parent `outgoing_stock_entry` is set). Kind = `Receipt` if Stock Entry purpose is
   Material Transfer, else `Sold / Issued` (Sales Invoice, Delivery Note, Material Issue, others).
5. `fifo_allocate` per pair; then build rows only for sends inside the filter's date range (or any
   date with balance > 0 when `outstanding_only`). Send row fields come from its Stock Entry line
   (uom, qty, conversion_factor, valuation_rate, farm/BU with header fallback, owner).
`execute` now returns `finalize_rows(linked + unlinked)` sorted posting_date desc, entry, idx.

- [ ] **Step 1: Write failing tests**
  - `test_fifo_two_sends_one_receipt`: plain send 10 (today-5), plain send 5 (today-4), plain
    TRUCK→STORE_B 12 (today-2) → first row received 10 `Fully Received`; second received 2, balance 3,
    `Partially Received`; both `Matched (no link)`; second row `target_warehouses == STORE_B`.
  - `test_older_send_consumed_first`: plain send 6 (today-40), plain send 4 (today-5), receipt 6
    (today-3); filter from_date today-10 → only the today-5 send shown, received 0, balance 4.
  - `test_material_issue_closes`: plain send 5, Material Issue 5 from TRUCK → `qty_sold_issued == 5`,
    status `Closed – Sold/Issued from Transit`.
  - `test_linked_receipt_not_double_counted`: linked send 10 + linked receipt 10, plus plain send 3 with no
    outflow → linked row `Fully Received`; matched row received 0, balance 3.
  - `test_cancelled_send_ignored`: plain send 5 then cancel → no matched row.
- [ ] **Step 2: Run — expect failures**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run whole transit test module — expect PASS (Task 3 tests still pass)**
- [ ] **Step 5: Commit** — `feat(reports): transit tracker FIFO matching for unlinked truck moves`

---

### Task 5: Transit Tracker — filters, formatting and "View receipts" drill-down

**Files:**
- Create: `upande_stores/upande_stores/report/material_transfer_transit_tracker/material_transfer_transit_tracker.js`
- Modify: `material_transfer_transit_tracker.py`
- Test: same transit test file

**Interfaces:**
- Consumes: `get_receipt_lines_linked` (Task 3), `get_fifo_allocations` (Task 4).
- Produces: `@frappe.whitelist() get_receipts(ste_detail: str, link_type: str) -> list[dict]` — checks
  `frappe.has_permission("Stock Entry", "read", throw=True)`; Linked → receipt lines for that line;
  Matched → rerun `get_fifo_allocations` for that line's (company, (truck, item)) pair and return its
  allocations. Each dict: `entry, voucher_type, posting_date, state ("Draft"/"Submitted"/"Matched (FIFO)"),
  qty (stock UOM), t_warehouse, owner, kind`.

JS: filters per spec (Company reqd, From/To reqd with default today-90, Link Type select, Status
MultiSelectList, Ageing select, warehouse/item/group/farm/BU links, Outstanding Only check).
`formatter`: colour Status (red Not Received, orange Partially, green Fully/Closed, blue Over) and
render the Receipts cell as a link `View (n)` whose click calls `get_receipts` and shows a
`frappe.ui.Dialog` with an HTML table (Entry as `/app/<doctype-slug>/<name>` link). Use event delegation
on the report wrapper, not inline `onclick` with interpolated values; escape values with
`frappe.utils.escape_html`.

- [ ] **Step 1: Failing tests**
  - `test_get_receipts_linked`: send 10, receipts 4 (submitted) + 3 (draft) → 2 dicts, states
    {"Submitted","Draft"}, qtys {4,3}.
  - `test_get_receipts_matched`: plain send 10, outflow 6 → 1 dict, state `Matched (FIFO)`, qty 6,
    kind `Receipt`.
  - `test_get_receipts_requires_permission`: as a user without Stock Entry read →
    `frappe.PermissionError`.
- [ ] **Step 2: Run — expect failures**
- [ ] **Step 3: Implement py + js; `bench build --app upande_stores`**
- [ ] **Step 4: Run tests — expect PASS**
- [ ] **Step 5: Commit** — `feat(reports): transit tracker filters and receipts drill-down`

---

### Task 6: Verification against real data

**Files:** none (temp script in scratchpad only)

- [ ] **Step 1:** `bench --site david.local migrate`; run both report test modules — all PASS.
- [ ] **Step 2:** via a temp `bench execute` script, run each report for company `Karen Roses`, then
  `Westwood Dairies Limited`, From 2026-06-01 To 2026-12-07. Check and record:
  - direct report has no rows whose item group is a flower group and none touching a transit warehouse;
    diesel tank moves (`Kaitet Ltd.`) appear when run for that company;
  - transit report: the one linked send that was 64.68% transferred shows `Partially Received` with
    received/sent ≈ 0.6468; linked rows count = linked outgoing lines in range;
  - WDL yoghurt rows show UOM `Piece(s)` with stock UOM `Kilogram` and consistent conversions;
  - runtime of each call < 15 s (print timings);
  - count submitted receipts (`outgoing_stock_entry` set) with an empty `ste_detail` line; if > 0,
    stop and report to the user before adding the spec's legacy `against_stock_entry` fallback.
- [ ] **Step 3:** Open both reports in the browser at `http://david.local:8000/app/query-report/…`,
  click a `View (n)` link, confirm the dialog lists receipts. Report findings to the user; no commit
  unless fixes were needed (then commit them with a `fix(reports): …` message).

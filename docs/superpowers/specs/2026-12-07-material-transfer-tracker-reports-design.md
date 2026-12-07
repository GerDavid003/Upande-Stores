# Material Transfer Tracker Reports — Design

Date: 2026-12-07
App: upande_stores (module "Upande Stores"), ERPNext v16.51

## Intent

Stores staff and management need to see stock moving between stores. Two kinds of moves happen through
Stock Entry (purpose = Material Transfer):

1. **Direct** — one entry moves stock store → store.
2. **Via transit** — an outgoing entry with *Add to Transit* moves stock store → transit warehouse
   (e.g. `Delivery Truck - KR`, `Goods In Transit - KR`); one or more *End Transit* entries later move
   it transit → final store, possibly in partial receipts.

The transit case is the painful one: nobody can easily see what is still sitting in a truck, for how
long, how much was received, and what balance is outstanding.

These reports were previously built in `upande_kaitet`, which is not used on the v16 instance; they are
rebuilt here, keeping the same names. The old transit report also mis-counts partial receipts (joins
receipts on item_code, duplicating rows); this design fixes that.

## Goals

- **Material Transfer Tracker** (Script Report): every direct store-to-store transfer line.
- **Material Transfer Transit Tracker** (Script Report): one row per outgoing transit line, with
  received / balance / days in transit / status, plus a "View receipts" drill-down.
- Rose / cut-flower movements are excluded from both reports.
- Quantities are shown in both the transfer UOM and the stock UOM (e.g. WDL yoghurt: 96 Piece(s) =
  24 Kilogram); all maths is done in stock UOM.
- Truck moves recorded as plain transfers (no *Add to Transit*) are tracked in the transit report by
  first-in-first-out matching (user decision, option A).

## Non-goals / anti-goals

- No vehicle registration, no remarks columns (user decision).
- No Material Request columns on the transit report — transit entries are created directly from
  Stock Entry (user decision). Material Request belongs only on the direct report.
- No new custom fields or doctypes. Do not depend on `custom_end_transit_entry` (it belongs to
  upande_kaitet and does not exist on v16).
- Anti-goal: double-counted rows when a transit line is received in several parts.
- Anti-goal: a report that times out — there are ~2M submitted Material Transfers (mostly packhouse/rose
  moves), so every query must be bounded by company + date range and use indexed joins.

## Shared rules

**Excluding roses / flowers** — exclude a line when its item's Item Group is, or is a descendant of,
any of: `Cut Flowers`, `Roses`, `Flowers Purchased (Sprays & Carnations)`. Use the Item Group nested set
(`lft`/`rgt`) so new sub-groups are covered automatically. The root list lives in one Python constant
shared by both reports. (Profiling since Sept 2026: after this exclusion, the remaining transfers are
chemical/general/packaging/fertilizer/stationery stores, diesel tanks and WDL dairy goods.)

**Accounting dimensions** — Farm and Business Unit come from the item row (`Stock Entry Detail.farm`,
`.business_unit`), falling back to the header (`Stock Entry.farm`, `.business_unit`) when blank.

**Transit warehouse** — a Warehouse with `warehouse_type = 'Transit'`.

**Units of measure** — every quantity column comes in a pair: row UOM (the UOM the line was entered
in) and stock UOM. All calculations (received, balance, matching) use stock qty (`transfer_qty`).
On the transit report, received/balance in the row UOM are derived from stock qty ÷ the *outgoing*
line's `conversion_factor`, so they read in the same unit as what was sent even if a receipt was
entered in a different UOM.

**Data volume (local copy, since Jan 2026)** — Delivery Truck - KR: ~1,100 in / ~950 out;
Delivery Truck - WDL: 85 in / 70 transfers out + 20 Sales Invoice issues. Of ~540 truck loadings since
June, 149 used Add to Transit and 391 were plain transfers.

## Report 1: Material Transfer Tracker (direct)

Row = one `Stock Entry Detail` line where:
- parent `purpose = 'Material Transfer'`, `add_to_transit = 0`, `outgoing_stock_entry` empty
  (not an End Transit receipt)
- neither `s_warehouse` nor `t_warehouse` is a Transit warehouse (truck legs belong to the transit
  report). Direct tank-to-tank diesel moves (e.g. Diesel Tank - Lokitela → Diesel Tank - Saboti) stay
  here (user decision).
- item not in the flower groups above
- `docstatus = 1` by default; an "Include Drafts" checkbox adds `docstatus = 0`.

Filters: Company (required, default user default), From Date / To Date (required, default last 30 days),
Source Warehouse, Target Warehouse, Item Code, Item Group, Farm, Business Unit, Stock Entry Type,
Material Request, Include Drafts.

Columns: Stock Entry (link), Posting Date, Stock Entry Type, Status (Draft/Submitted), Item Code,
Item Name, Item Group, UOM, Qty, Conversion Factor, Stock UOM, Stock Qty, Valuation Rate, Amount, Source Warehouse,
Target Warehouse, Farm, Business Unit, Company, Material Request (link), Requested By (MR owner),
Created By (entry owner).

## Report 2: Material Transfer Transit Tracker

Two kinds of transit sends feed the same rows, distinguished by a **Link Type** column:
- **Linked** — sent with *Add to Transit*; receipts are linked by ERPNext (`ste_detail`).
- **Matched (no link)** — a plain Material Transfer into a transit warehouse; receipts inferred FIFO.

### Linked sends

**Row = one line of an outgoing transit entry** (`Stock Entry` with `purpose = 'Material Transfer'`,
`add_to_transit = 1`, `docstatus = 1`, line's `t_warehouse` is a Transit warehouse), item not in the
flower groups. Draft outgoing entries are excluded — no stock has moved.

**Receipts** — receipt lines are `Stock Entry Detail` rows whose `ste_detail` = the outgoing line's
`name` and whose parent has `outgoing_stock_entry` = the outgoing entry (this is how ERPNext's
`make_stock_in_entry` maps End Transit entries). Aggregate per outgoing line, in stock UOM
(`transfer_qty`):
- Qty Received = sum over submitted receipts
- Qty in Draft Receipts = sum over draft receipts
- Balance = Qty Sent − Qty Received (never below 0; over-receipt shown via status)
- Receipt Count, Last Receipt Date, Target Warehouse(s) (distinct `t_warehouse` of receipts, comma-joined;
  blank while nothing received)

Legacy receipts with an empty `ste_detail` (if any): fall back to matching on
`against_stock_entry` + `item_code`, only when the outgoing entry has a single line for that item
(left to builder to verify against data).

### Unlinked sends (FIFO matching)

**Send** = a submitted Stock Entry line, purpose Material Transfer, `add_to_transit = 0`, whose
`t_warehouse` is a Transit warehouse and `s_warehouse` is not; item not in the flower groups.

**Outflow** = any stock leaving that transit warehouse that is *not* a linked receipt (i.e. not a
`ste_detail` receipt of a Linked send). Two kinds:
- *Receipt* — a Material Transfer out of the transit warehouse into a non-transit warehouse.
- *Sold / Issued* — Sales Invoice, Delivery Note, Material Issue or any other outflow from the truck
  (WDL sells straight from Delivery Truck - WDL). These consume the send but are not receipts.

**Matching** — per (company, transit warehouse, item_code), order sends and outflows by
posting date, posting time, creation; each outflow consumes the oldest send with remaining balance,
splitting across sends where needed. Work from the Stock Ledger Entry (indexed on warehouse + item,
`is_cancelled = 0`) rather than scanning Stock Entry Detail. Matching must start before From Date
so earlier sends still in the truck are consumed correctly: run FIFO over the full history of each
(truck, item) key, then show only sends whose posting date falls in the filter range (plus, with
"Outstanding Only", any older send still carrying a balance). Outflows with no send left to consume
(stock loaded before go-live, opening balances) are ignored.

For matched rows: Qty Received = matched receipt qty; **Qty Sold / Issued from Transit** = matched
sold/issued qty (new column, 0 for Linked rows); Balance = sent − received − sold/issued; Target
Warehouse(s) = targets of matched receipts; Last Receipt Date = latest matched outflow date. The
"View receipts" dialog lists matched outflows with their voucher type, labelled "Matched (FIFO)".
Draft receipts don't exist for this kind (no link to find them), so Qty in Draft Receipts = 0.

### Status, days, value (both kinds)

**Status**: Not Received (received = 0) / Partially Received (0 < received < sent) /
Fully Received (received = sent) / Over Received (received > sent); for matched rows where sold/issued
quantity closes the balance: "Closed – Sold/Issued from Transit". If draft receipts exist and the
balance > 0, append " (Draft Receipt Pending)".

**Days in Transit**: if balance > 0 → today − outgoing posting date; else last receipt date − outgoing
posting date. **Ageing**: 0–2, 3–7, 8–14, 15+ days.

**Value in Transit** = Balance × outgoing line `valuation_rate` (basic_rate).

Filters: Company (required), From Date / To Date on outgoing posting date (required, default last
90 days), Link Type, Status (multi-select), Ageing, Source Warehouse, Transit Warehouse, Target Warehouse,
Item Code, Item Group, Farm, Business Unit, "Outstanding Only" checkbox (balance > 0).

Columns: Outgoing Entry (link), Posting Date, Stock Entry Type, Link Type, Status, Days in Transit,
Ageing, Item Code, Item Name, Item Group, UOM, Qty Sent (UOM), Qty Received (UOM), Balance (UOM),
Conversion Factor, Stock UOM, Qty Sent, Qty Received, Qty in Draft Receipts,
Qty Sold / Issued from Transit, Balance, Valuation Rate, Value in Transit, Source Warehouse, Transit Warehouse,
Target Warehouse(s), Receipts (count — clickable), Last Receipt Date, Farm, Business Unit, Company,
Sent By (outgoing owner).

**"View receipts" drill-down**: clicking the Receipts cell opens a dialog listing every receipt line
for that outgoing line — Receipt Entry (link), Posting Date, Draft/Submitted, Qty (stock UOM),
Target Warehouse, Received By (owner) — fetched via a whitelisted method in the report's .py that
re-checks Stock Entry read permission.

Totals row on Qty Sent / Received / Balance / Value in Transit.

## Constraints

- Report docs: `upande_stores/upande_stores/report/<name>/` with `.json` (`ref_doctype: Stock Entry`,
  `report_type: Script Report`, roles Stock User / Stock Manager / System Manager), `.py`, `.js`.
- Parameterised SQL only; no string-built user input.
- Uninstall leaves nothing behind (reports are module-owned; removed with the module).

## Approaches considered (transit report)

- **A — one row per outgoing line, receipts aggregated via `ste_detail` (chosen)**: correct totals,
  full receipt detail (dates, drafts, targets), stable row count.
- B — use ERPNext's `transferred_qty` counter: simpler, but loses receipt dates/drafts/targets.
- C — tree of outgoing entries with nested receipts: most detail, poor for filtering/totals/export.

User chose A plus a "View receipts" drill-down.

Unlinked truck moves — options considered: A FIFO matching (chosen; balance per truck/item always
right, per-send pairing is an estimate), B list unmatched sends with a truck balance only (never wrong,
loses received/days per send), C only Add to Transit entries and change the process (clean, but past and
ongoing WDL moves invisible).

## Calls made by the designer (for the user to check)

- Sales Invoice / Delivery Note / Material Issue outflows from a truck count against unlinked sends as
  "Sold / Issued", not as receipts, so WDL sales from the truck close the balance.
- Unlinked truck-to-store receipts never show as draft (no link exists to find them).
- Outflows with no earlier send to match are ignored.

## Left to the builder

- Exact column widths, default sort (proposed: posting date desc, entry, idx).
- Whether to compute aggregates in SQL or Python (SQL subquery per `ste_detail` preferred).
- Verifying the legacy-receipt fallback is needed at all on real data.
- Whether FIFO runs in SQL window functions or Python (Python per key is fine at these volumes).
- Tests: a frappe test per report creating a small transfer/transit/partial-receipt scenario.

# Transit Driver & Vehicle + Material Request Pending Qty — Design

Date: 2026-12-14
App: upande_stores (module "Upande Stores"), ERPNext v16.51
Builds on: `2026-12-07-material-transfer-tracker-reports-design.md` (both reports already exist).

## Intent

1. **Who carried it.** When stock is loaded into a truck (Stock Entry with *Add to Transit*), staff must
   record the driver and the vehicle. The End Transit entry (truck → final store) carries the same
   driver and vehicle, so both legs show who moved the goods. The Material Transfer Transit Tracker
   shows them, so stores can see which truck and driver hold outstanding balances.
2. **What's still owed on a request.** On the Material Transfer Tracker (direct report), a transfer made
   against a Material Request shows how much was requested, how much has been transferred so far, and
   how much is still pending, so partially fulfilled requests stand out.

## Goals

- Two new header fields on Stock Entry: **Driver Name** (free text) and **Vehicle Registration**
  (link to ERPNext's `Vehicle` list; its name is the plate, e.g. `KAS 866Q`; 13 vehicles exist).
- Required when *Add to Transit* is ticked; copied onto the End Transit entry and locked there.
- Transit report: Driver Name and Vehicle Registration columns, plus a Vehicle filter.
- Direct report: Requested Qty, Transferred to Date, Pending Qty, MR Status columns, and a
  "Pending Only" filter.

## Non-goals / anti-goals

- No Driver doctype link (0 Driver records exist; drivers are often casual/hired) — user decision.
- Requests with **no** transfer yet are **not** shown — the direct report stays one row per stock entry
  line; "pending" means only the remaining balance on requests that have started (user decision).
- Driver/vehicle are not required on plain truck transfers without *Add to Transit*; those rows on the
  transit report ("Matched (no link)") show whatever was entered, usually blank.
- No backfill of existing transit entries — older rows show blank driver/vehicle.
- Anti-goal: End Transit entries showing a different truck/driver than the dispatch.
- Anti-goal: anything left behind on uninstall (fields must carry module "Upande Stores" so
  `uninstall.before_uninstall` removes them).

## Part 1 — Driver & Vehicle on Stock Entry

**Fields** (Custom Fields in `upande_stores/upande_stores/custom/stock_entry.json`, module "Upande Stores"):

| fieldname | label | type | options |
|---|---|---|---|
| `custom_driver_name` | Driver Name | Data | |
| `custom_vehicle` | Vehicle Registration | Link | Vehicle |

- Placed in the header after `add_to_transit` (exact position: builder).
- Shown when `doc.add_to_transit || doc.outgoing_stock_entry`.
- `mandatory_depends_on`: `eval:doc.add_to_transit`.
- `read_only_depends_on`: `eval:doc.outgoing_stock_entry`.
- Not `allow_on_submit`. Copied on amend (default behaviour).

**Server rules** (Stock Entry `validate`, in `upande_stores/overrides/stock_entry.py`; add to the
existing `validate` hook list):
- If `purpose == "Material Transfer"` and `add_to_transit`: throw unless both fields are set (don't
  rely on client-only mandatory — entries can come from API/imports). Strip whitespace on driver name.
  Applies on every save, drafts included, like any mandatory field; an existing Add to Transit draft
  must be filled in on its next save (designer's call). Existing tests/fixtures that create Add to
  Transit entries are updated to supply both values.
- If `outgoing_stock_entry` is set: overwrite both fields from the outgoing entry (so End Transit always
  matches the dispatch, whether made via the *End Transit* button, by hand, or via API).
  ERPNext's `make_stock_in_entry` maps header fields by name, so the form will usually already show
  them; the server rule is the guarantee. The copy always runs, even when the dispatch is blank
  (entries made before this feature) — the receipt then stays blank too (designer's call: keeps
  "receipt always matches dispatch" simple; only pre-feature transits are affected).

## Part 2 — Transit Tracker columns

`material_transfer_transit_tracker`:
- Columns **Driver Name** and **Vehicle Registration** (Link → Vehicle) after Transit Warehouse,
  read from the outgoing (sending) entry's header, for both Linked and Matched rows.
- Filter **Vehicle Registration** (Link → Vehicle).
- The "View receipts" dialog is unchanged (receipts always match the dispatch for Linked rows).

## Part 3 — Pending quantity on the direct report

`material_transfer_tracker`, for rows whose line has `material_request_item`:

- **Requested Qty** = Material Request Item `stock_qty` (stock UOM).
- **Transferred to Date** = Material Request Item `ordered_qty` (stock UOM) — the figure ERPNext
  itself maintains from submitted Stock Entry lines and uses for the MR's % / status. Current as of
  now, not as of the row's posting date.
- **Pending Qty** = max(Requested − Transferred, 0); a fully transferred line shows 0, not blank.
- Transit dispatches against the same request count as transferred (they are in `ordered_qty`), so a
  request partly delivered by truck and partly direct shows the correct remaining balance on its
  direct rows (designer's call — ERPNext's own rule).
- **MR Status** = Material Request `status`.
- Rows without a Material Request leave these blank.
- Several transfers against the same MR line each show the same (current) pending figure — it is a
  property of the request line, not of the transfer.
- **Pending Only** checkbox: keep rows where Pending Qty > 0 and MR status is not Stopped / Closed /
  Cancelled. Without it, rows for Stopped/Closed requests show as normal, with their MR Status.
- Quantities in stock UOM (the report already has a Stock UOM column). Totals disabled on these three
  columns (summing them across rows of the same MR line would double count).

**Checked on data:** End Transit receipt lines don't carry `material_request_item` (0 of 116 since
Jan 2026), so `ordered_qty` doesn't double count transit-fulfilled requests. A request fulfilled via a
truck counts as transferred at dispatch (ERPNext's own rule).

## Approaches considered (driver/vehicle)

- A — both free text: no setup, but plate spellings vary, so vehicle filtering is unreliable.
- **B — vehicle from the Vehicle list, driver free text (chosen)**: clean plates for filtering; new or
  hired trucks must be added to the Vehicle list first.
- C — both linked (Driver + Vehicle): cleanest, but needs Driver records (none exist) and blocks
  dispatch for every new driver.

## Constraints

- Parameterised SQL only; keep both reports' current performance (direct report MR data via a PK lookup
  on the page's `material_request_item` values, not a join over all MRs).
- Existing tests keep passing; new tests: mandatory on Add to Transit, copy-and-lock on End Transit
  (incl. a manually built receipt with different values being overwritten), transit report columns +
  vehicle filter, direct report pending figures for a partially transferred MR and Pending Only.

## Left to the builder

- Exact field position and column widths.
- Whether the copy onto End Transit also needs client JS (only if the form doesn't show the values
  before save).

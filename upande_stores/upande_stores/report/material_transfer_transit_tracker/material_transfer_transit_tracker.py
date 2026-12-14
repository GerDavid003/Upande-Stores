# Note: Matched (no link) rows are allocated first-in-first-out per transit warehouse and item;
# per-send pairing is an estimate, the per-truck balance is exact.
import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, today

from upande_stores.upande_stores.report.transfer_tracker_utils import (
	fifo_allocate,
	get_ageing_bucket,
	get_days_in_transit,
	get_flower_item_groups,
	get_item_group_with_descendants,
	get_status,
	get_transit_warehouses,
	to_row_uom,
)

LINKED = "Linked"
MATCHED = "Matched (no link)"
DRAFT_SUFFIX = " (Draft Receipt Pending)"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not (filters.company and filters.from_date and filters.to_date):
		frappe.throw(_("Company, From Date and To Date are required"))

	flower_groups = get_flower_item_groups()
	transit_whs = get_transit_warehouses(filters.company)

	rows = []
	link_type = filters.get("link_type")
	if link_type in (None, "", LINKED):
		rows.extend(get_linked_rows(filters, flower_groups, transit_whs))
	if link_type in (None, "", MATCHED):
		rows.extend(get_unlinked_rows(filters, flower_groups, transit_whs))
	rows.sort(key=lambda r: (r["outgoing_entry"], r.get("idx") or 0))
	rows.sort(key=lambda r: getdate(r["posting_date"]), reverse=True)

	return get_columns(), finalize_rows(rows, filters=filters)


def get_columns():
	return [
		{"label": _("Outgoing Entry"), "fieldname": "outgoing_entry", "fieldtype": "Link", "options": "Stock Entry", "width": 150},
		{"label": _("Posting Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": _("Stock Entry Type"), "fieldname": "stock_entry_type", "fieldtype": "Link", "options": "Stock Entry Type", "width": 140},
		{"label": _("Link Type"), "fieldname": "link_type", "fieldtype": "Data", "width": 120},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 190},
		{"label": _("Days in Transit"), "fieldname": "days_in_transit", "disable_total": 1, "fieldtype": "Int", "width": 90},
		{"label": _("Ageing"), "fieldname": "ageing", "fieldtype": "Data", "width": 70},
		{"label": _("Item Code"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 130},
		{"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 180},
		{"label": _("Item Group"), "fieldname": "item_group", "fieldtype": "Link", "options": "Item Group", "width": 130},
		{"label": _("UOM"), "fieldname": "uom", "fieldtype": "Link", "options": "UOM", "width": 80},
		{"label": _("Qty Sent (UOM)"), "fieldname": "qty_sent_uom", "disable_total": 1, "fieldtype": "Float", "width": 100},
		{"label": _("Qty Received (UOM)"), "fieldname": "qty_received_uom", "disable_total": 1, "fieldtype": "Float", "width": 110},
		{"label": _("Balance (UOM)"), "fieldname": "balance_uom", "disable_total": 1, "fieldtype": "Float", "width": 100},
		{"label": _("Conversion Factor"), "fieldname": "conversion_factor", "disable_total": 1, "fieldtype": "Float", "width": 100},
		{"label": _("Stock UOM"), "fieldname": "stock_uom", "fieldtype": "Link", "options": "UOM", "width": 80},
		{"label": _("Qty Sent"), "fieldname": "qty_sent", "fieldtype": "Float", "width": 90},
		{"label": _("Qty Received"), "fieldname": "qty_received", "fieldtype": "Float", "width": 90},
		{"label": _("Qty in Draft Receipts"), "fieldname": "qty_draft", "fieldtype": "Float", "width": 110},
		{"label": _("Qty Sold / Issued from Transit"), "fieldname": "qty_sold_issued", "fieldtype": "Float", "width": 130},
		{"label": _("Balance"), "fieldname": "balance", "fieldtype": "Float", "width": 90},
		{"label": _("Valuation Rate"), "fieldname": "valuation_rate", "disable_total": 1, "fieldtype": "Currency", "width": 110},
		{"label": _("Value in Transit"), "fieldname": "value_in_transit", "fieldtype": "Currency", "width": 120},
		{"label": _("Source Warehouse"), "fieldname": "source_warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 170},
		{"label": _("Transit Warehouse"), "fieldname": "transit_warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 170},
		{"label": _("Driver Name"), "fieldname": "driver_name", "fieldtype": "Data", "width": 140},
		{"label": _("Vehicle Registration"), "fieldname": "vehicle", "fieldtype": "Link", "options": "Vehicle", "width": 130},
		{"label": _("Target Warehouse(s)"), "fieldname": "target_warehouses", "fieldtype": "Data", "width": 180},
		{"label": _("Receipts"), "fieldname": "receipt_count", "disable_total": 1, "fieldtype": "Int", "width": 80},
		{"label": _("Last Receipt Date"), "fieldname": "last_receipt_date", "fieldtype": "Date", "width": 110},
		{"label": _("Farm"), "fieldname": "farm", "fieldtype": "Link", "options": "Farm", "width": 120},
		{"label": _("Business Unit"), "fieldname": "business_unit", "fieldtype": "Link", "options": "Business Unit", "width": 120},
		{"label": _("Company"), "fieldname": "company", "fieldtype": "Link", "options": "Company", "width": 130},
		{"label": _("Sent By"), "fieldname": "sent_by", "fieldtype": "Link", "options": "User", "width": 160},
		{"label": _("Outgoing Line"), "fieldname": "ste_detail", "fieldtype": "Data", "hidden": 1, "width": 0},
	]


def get_transit_pairs(transit_whs, flower_groups):
	"""(transit warehouse, item) pairs that have ever held stock, excluding flower items."""
	pairs = frappe.db.sql(
		"""
		SELECT b.warehouse, b.item_code
		FROM `tabBin` b
		INNER JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.warehouse IN %(transit)s
			AND i.item_group NOT IN %(flower_groups)s
		""",
		{"transit": tuple(transit_whs), "flower_groups": tuple(flower_groups) or ("",)},
	)
	return [tuple(p) for p in pairs]


def get_linked_send_lines(company, pairs, from_date, to_date):
	"""Stock Entry line names that put stock into a transit pair, found via the indexed SLE."""
	if not pairs:
		return []
	values = {
		"items": tuple(sorted({item for _wh, item in pairs})),
		"warehouses": tuple(sorted({wh for wh, _item in pairs})),
		"company": company,
		"to_date": to_date,
	}
	date_clause = ""
	if from_date:
		values["from_date"] = from_date
		date_clause = "AND sle.posting_date >= %(from_date)s"
	rows = frappe.db.sql(
		f"""
		SELECT sle.warehouse, sle.item_code, sle.voucher_detail_no
		FROM `tabStock Ledger Entry` sle
		WHERE sle.item_code IN %(items)s
			AND sle.warehouse IN %(warehouses)s
			AND sle.company = %(company)s
			AND sle.is_cancelled = 0
			AND sle.actual_qty > 0
			AND sle.voucher_type = 'Stock Entry'
			AND sle.posting_date <= %(to_date)s
			{date_clause}
		""",
		values,
	)
	wanted = set(pairs)
	return list({name for wh, item, name in rows if name and (wh, item) in wanted})


def get_linked_rows(filters, flower_groups, transit_whs):
	"""One row per line of a submitted Add-to-Transit outgoing entry, receipts aggregated by ste_detail."""
	if not transit_whs:
		return []

	outstanding_only = cint(filters.get("outstanding_only"))
	candidates = get_linked_send_lines(
		filters.company,
		get_transit_pairs(transit_whs, flower_groups),
		None if outstanding_only else filters.from_date,
		filters.to_date,
	)
	if not candidates:
		return []

	values = {
		"company": filters.company,
		"to_date": filters.to_date,
		"flower_groups": tuple(flower_groups) or ("",),
		"transit": tuple(transit_whs),
		"names": tuple(candidates),
	}
	conditions = []

	if outstanding_only:
		# Older sends may still carry a balance, so the From Date bound is dropped.
		# Safe: ERPNext caps per-line transferred qty and blocks over-receipt, so a fully
		# received header (100%) cannot hide a line that still has a balance.
		conditions.append("se.per_transferred < 100")
	else:
		values["from_date"] = filters.from_date
		conditions.append("se.posting_date >= %(from_date)s")

	for key, clause in (
		("source_warehouse", "d.s_warehouse = %(source_warehouse)s"),
		("transit_warehouse", "d.t_warehouse = %(transit_warehouse)s"),
		("vehicle", "se.custom_vehicle = %(vehicle)s"),
		("item_code", "d.item_code = %(item_code)s"),
		("item_group", "i.item_group IN %(item_groups)s"),
		("farm", "COALESCE(NULLIF(d.farm, ''), se.farm) = %(farm)s"),
		("business_unit", "COALESCE(NULLIF(d.business_unit, ''), se.business_unit) = %(business_unit)s"),
	):
		if filters.get(key):
			values[key] = filters[key]
			if key == "item_group":
				values["item_groups"] = tuple(get_item_group_with_descendants(filters[key])) or ("",)
			conditions.append(clause)

	where_extra = "".join(f" AND {c}" for c in conditions)

	sends = frappe.db.sql(
		f"""
		SELECT
			se.name AS outgoing_entry,
			d.name AS ste_detail,
			d.idx,
			se.posting_date,
			se.stock_entry_type,
			d.item_code,
			d.item_name,
			i.item_group,
			d.uom,
			d.conversion_factor,
			d.stock_uom,
			d.transfer_qty AS qty_sent,
			d.valuation_rate,
			d.s_warehouse AS source_warehouse,
			d.t_warehouse AS transit_warehouse,
			COALESCE(NULLIF(d.farm, ''), se.farm) AS farm,
			COALESCE(NULLIF(d.business_unit, ''), se.business_unit) AS business_unit,
			se.company,
			se.owner AS sent_by,
			se.custom_driver_name AS driver_name,
			se.custom_vehicle AS vehicle
		FROM `tabStock Entry Detail` d
		INNER JOIN `tabStock Entry` se ON se.name = d.parent
		INNER JOIN `tabItem` i ON i.name = d.item_code
		WHERE d.name IN %(names)s
			AND se.docstatus = 1
			AND se.company = %(company)s
			AND se.purpose = 'Material Transfer'
			AND se.add_to_transit = 1
			AND se.posting_date <= %(to_date)s
			AND d.t_warehouse IN %(transit)s
			AND i.item_group NOT IN %(flower_groups)s
			{where_extra}
		ORDER BY se.posting_date DESC, se.name, d.idx
		""",
		values,
		as_dict=True,
	)

	receipts_by_line = {}
	for receipt in get_receipt_lines_linked([s.ste_detail for s in sends]):
		receipts_by_line.setdefault(receipt.ste_detail, []).append(receipt)

	for send in sends:
		received = draft = 0
		entries, targets, last_date = set(), [], None
		for receipt in receipts_by_line.get(send.ste_detail, []):
			entries.add(receipt.receipt_entry)
			if receipt.docstatus == 1:
				received += flt(receipt.transfer_qty)
				if receipt.t_warehouse and receipt.t_warehouse not in targets:
					targets.append(receipt.t_warehouse)
				if not last_date or getdate(receipt.posting_date) > last_date:
					last_date = getdate(receipt.posting_date)
			else:
				draft += flt(receipt.transfer_qty)
		send.update(
			link_type=LINKED,
			qty_received=received,
			qty_draft=draft,
			qty_sold_issued=0,
			receipt_count=len(entries),
			last_receipt_date=last_date,
			target_warehouses=", ".join(sorted(targets)),
		)

	return sends


RECEIPT = "Receipt"
SOLD_ISSUED = "Sold / Issued"


def get_fifo_allocations(company, pairs, transit_whs):
	"""FIFO-match outflows to unlinked sends for (transit warehouse, item) pairs.

	Returns {send line name: [allocation, ...]}; allocations carry qty (stock UOM),
	kind, voucher_type, voucher_no, posting_date, t_warehouse and owner.
	"""
	allocations, _sends = _fifo_match(company, pairs, transit_whs)
	return allocations


def _fifo_match(company, pairs, transit_whs):
	"""Return (allocations, sends) where sends maps send line name -> its SLE info."""
	if not pairs or not transit_whs:
		return {}, {}

	items = sorted({item for _wh, item in pairs})
	warehouses = sorted({wh for wh, _item in pairs})
	wanted = set(pairs)
	transit_set = set(transit_whs)

	sles = frappe.db.sql(
		"""
		SELECT
			sle.name AS sle_name,
			sle.item_code,
			sle.warehouse,
			sle.actual_qty,
			sle.posting_datetime,
			sle.posting_date,
			sle.voucher_type,
			sle.voucher_no,
			sle.voucher_detail_no,
			se.purpose,
			se.add_to_transit,
			se.outgoing_stock_entry,
			se.owner AS entry_owner,
			d.s_warehouse,
			d.t_warehouse,
			d.ste_detail
		FROM `tabStock Ledger Entry` sle
		LEFT JOIN `tabStock Entry` se
			ON sle.voucher_type = 'Stock Entry' AND se.name = sle.voucher_no
		LEFT JOIN `tabStock Entry Detail` d
			ON sle.voucher_type = 'Stock Entry' AND d.name = sle.voucher_detail_no
		WHERE sle.item_code IN %(items)s
			AND sle.warehouse IN %(warehouses)s
			AND sle.company = %(company)s
			AND sle.is_cancelled = 0
		ORDER BY sle.posting_datetime, sle.creation
		""",
		{"items": tuple(items), "warehouses": tuple(warehouses), "company": company},
		as_dict=True,
	)

	sends_by_key, outflows_by_key, send_info = {}, {}, {}
	for sle in sles:
		key = (sle.warehouse, sle.item_code)
		if key not in wanted:
			continue
		is_transfer = sle.voucher_type == "Stock Entry" and sle.purpose == "Material Transfer"
		if flt(sle.actual_qty) > 0:
			if is_transfer and not cint(sle.add_to_transit) and sle.s_warehouse not in transit_set:
				sends_by_key.setdefault(key, []).append(
					{"name": sle.voucher_detail_no, "qty": flt(sle.actual_qty), "posting_datetime": sle.posting_datetime}
				)
				send_info[sle.voucher_detail_no] = sle
		elif flt(sle.actual_qty) < 0:
			if sle.ste_detail and sle.outgoing_stock_entry:
				continue  # linked receipt
			is_receipt = is_transfer and sle.t_warehouse not in transit_set
			outflows_by_key.setdefault(key, []).append(
				{
					"qty": -flt(sle.actual_qty),
					"posting_datetime": sle.posting_datetime,
					"kind": RECEIPT if is_receipt else SOLD_ISSUED,
					"voucher_type": sle.voucher_type,
					"voucher_no": sle.voucher_no,
					"posting_date": sle.posting_date,
					"t_warehouse": (sle.t_warehouse if is_receipt else None),
					"owner": sle.entry_owner,
				}
			)

	allocations = {}
	for key, sends in sends_by_key.items():
		allocations.update(fifo_allocate(sends, outflows_by_key.get(key, [])))
	return allocations, send_info


def get_unlinked_rows(filters, flower_groups, transit_whs):
	"""One row per plain Material Transfer line into a transit warehouse, receipts matched FIFO."""
	if not transit_whs:
		return []

	pairs = get_transit_pairs(transit_whs, flower_groups)
	allocations, send_info = _fifo_match(filters.company, pairs, transit_whs)
	if not send_info:
		return []

	outstanding_only = cint(filters.get("outstanding_only"))
	from_date, to_date = getdate(filters.from_date), getdate(filters.to_date)

	candidates = []
	for name, sle in send_info.items():
		posting_date = getdate(sle.posting_date)
		if posting_date > to_date:
			continue
		if not outstanding_only and posting_date < from_date:
			continue
		candidates.append(name)
	if not candidates:
		return []

	values = {"names": tuple(candidates)}
	conditions = []
	for key, clause in (
		("source_warehouse", "d.s_warehouse = %(source_warehouse)s"),
		("transit_warehouse", "d.t_warehouse = %(transit_warehouse)s"),
		("vehicle", "se.custom_vehicle = %(vehicle)s"),
		("item_code", "d.item_code = %(item_code)s"),
		("item_group", "i.item_group IN %(item_groups)s"),
		("farm", "COALESCE(NULLIF(d.farm, ''), se.farm) = %(farm)s"),
		("business_unit", "COALESCE(NULLIF(d.business_unit, ''), se.business_unit) = %(business_unit)s"),
	):
		if filters.get(key):
			values[key] = filters[key]
			if key == "item_group":
				values["item_groups"] = tuple(get_item_group_with_descendants(filters[key])) or ("",)
			conditions.append(clause)
	where_extra = "".join(f" AND {c}" for c in conditions)

	sends = frappe.db.sql(
		f"""
		SELECT
			se.name AS outgoing_entry,
			d.name AS ste_detail,
			d.idx,
			se.posting_date,
			se.stock_entry_type,
			d.item_code,
			d.item_name,
			i.item_group,
			d.uom,
			d.conversion_factor,
			d.stock_uom,
			d.transfer_qty AS qty_sent,
			d.valuation_rate,
			d.s_warehouse AS source_warehouse,
			d.t_warehouse AS transit_warehouse,
			COALESCE(NULLIF(d.farm, ''), se.farm) AS farm,
			COALESCE(NULLIF(d.business_unit, ''), se.business_unit) AS business_unit,
			se.company,
			se.owner AS sent_by,
			se.custom_driver_name AS driver_name,
			se.custom_vehicle AS vehicle
		FROM `tabStock Entry Detail` d
		INNER JOIN `tabStock Entry` se ON se.name = d.parent
		INNER JOIN `tabItem` i ON i.name = d.item_code
		WHERE d.name IN %(names)s
			{where_extra}
		ORDER BY se.posting_date DESC, se.name, d.idx
		""",
		values,
		as_dict=True,
	)

	for send in sends:
		allocs = allocations.get(send.ste_detail, [])
		receipts = [a for a in allocs if a["kind"] == RECEIPT]
		received = flt(sum(a["qty"] for a in receipts), 6)
		sold_issued = flt(sum(a["qty"] for a in allocs if a["kind"] == SOLD_ISSUED), 6)
		targets = sorted({a["t_warehouse"] for a in receipts if a["t_warehouse"]})
		last_date = max((getdate(a["posting_date"]) for a in allocs), default=None)
		send.update(
			link_type=MATCHED,
			qty_received=received,
			qty_draft=0,
			qty_sold_issued=sold_issued,
			receipt_count=len({a["voucher_no"] for a in allocs}),
			last_receipt_date=last_date,
			target_warehouses=", ".join(targets),
		)

	return sends


def get_receipt_lines_linked(ste_details):
	"""Receipt lines (draft or submitted) linked via ste_detail to the given outgoing lines."""
	if not ste_details:
		return []
	return frappe.db.sql(
		"""
		SELECT
			r.ste_detail,
			rse.name AS receipt_entry,
			rse.posting_date,
			rse.docstatus,
			r.transfer_qty,
			r.t_warehouse,
			rse.owner
		FROM `tabStock Entry Detail` r
		INNER JOIN `tabStock Entry` rse ON rse.name = r.parent
		WHERE r.ste_detail IN %(ste_details)s
			AND IFNULL(rse.outgoing_stock_entry, '') != ''
			AND rse.docstatus IN (0, 1)
		ORDER BY rse.posting_date, rse.creation
		""",
		{"ste_details": tuple(ste_details)},
		as_dict=True,
	)


def _as_list(value):
	if not value:
		return []
	if isinstance(value, str):
		return [v.strip() for v in value.replace("\n", ",").split(",") if v.strip()]
	return list(value)


def finalize_rows(rows, as_of=None, filters=None):
	"""Add status, days, ageing, row-UOM quantities and value; apply Status/Ageing/Outstanding filters."""
	filters = frappe._dict(filters or {})
	as_of = as_of or today()
	statuses = _as_list(filters.get("status"))
	ageing = filters.get("ageing")
	outstanding_only = cint(filters.get("outstanding_only"))
	target = filters.get("target_warehouse")

	result = []
	for row in rows:
		sent = flt(row["qty_sent"])
		received = flt(row.get("qty_received"))
		sold_issued = flt(row.get("qty_sold_issued"))
		draft = flt(row.get("qty_draft"))

		balance = max(sent - received - sold_issued, 0)
		if balance <= 0:
			draft_for_status = 0
		else:
			draft_for_status = draft

		row["balance"] = balance
		row["status"] = get_status(sent, received, sold_issued, draft_for_status)
		row["days_in_transit"] = get_days_in_transit(
			row["posting_date"], balance, row.get("last_receipt_date"), as_of
		)
		row["ageing"] = get_ageing_bucket(row["days_in_transit"])

		factor = row.get("conversion_factor")
		row["qty_sent_uom"] = to_row_uom(sent, factor)
		row["qty_received_uom"] = to_row_uom(received, factor)
		row["balance_uom"] = to_row_uom(balance, factor)
		row["value_in_transit"] = balance * flt(row.get("valuation_rate"))

		if outstanding_only and balance <= 0:
			continue
		if statuses and row["status"].removesuffix(DRAFT_SUFFIX) not in statuses:
			continue
		if ageing and row["ageing"] != ageing:
			continue
		if target and target not in _as_list(row.get("target_warehouses")):
			continue
		result.append(row)

	return result


@frappe.whitelist()
def get_receipts(ste_detail, link_type):
	"""Receipts (linked) or FIFO-matched outflows (unlinked) for one outgoing line."""
	frappe.has_permission("Stock Entry", "read", throw=True)

	parent = frappe.db.get_value(
		"Stock Entry Detail", {"name": ste_detail, "parenttype": "Stock Entry"}, "parent"
	)
	if not parent:
		return []
	frappe.has_permission("Stock Entry", "read", doc=parent, throw=True)

	if link_type == LINKED:
		out = []
		for r in get_receipt_lines_linked([ste_detail]):
			out.append(
				{
					"entry": r.receipt_entry,
					"voucher_type": "Stock Entry",
					"posting_date": r.posting_date,
					"state": "Submitted" if r.docstatus == 1 else "Draft",
					"qty": flt(r.transfer_qty),
					"t_warehouse": r.t_warehouse,
					"owner": r.owner,
					"kind": RECEIPT,
				}
			)
		return out

	if link_type != MATCHED:
		frappe.throw(_("Invalid Link Type"))

	line = frappe.db.sql(
		"""
		SELECT se.company, d.t_warehouse, d.item_code
		FROM `tabStock Entry Detail` d
		INNER JOIN `tabStock Entry` se ON se.name = d.parent
		WHERE d.name = %(name)s AND d.parenttype = 'Stock Entry'
		""",
		{"name": ste_detail},
		as_dict=True,
	)
	if not line:
		return []
	line = line[0]
	allocations = get_fifo_allocations(
		line.company, [(line.t_warehouse, line.item_code)], get_transit_warehouses(line.company)
	)
	return [
		{
			"entry": a["voucher_no"],
			"voucher_type": a["voucher_type"],
			"posting_date": a["posting_date"],
			"state": "Matched (FIFO)",
			"qty": flt(a["qty"]),
			"t_warehouse": a.get("t_warehouse"),
			"owner": a.get("owner"),
			"kind": a["kind"],
		}
		for a in allocations.get(ste_detail, [])
	]

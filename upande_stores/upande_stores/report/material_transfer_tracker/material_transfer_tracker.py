import frappe
from frappe import _
from frappe.utils import flt

from upande_stores.upande_stores.report.transfer_tracker_utils import (
	get_flower_item_groups,
	get_item_group_with_descendants,
	get_transit_warehouses,
)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns():
	return [
		{"label": _("Stock Entry"), "fieldname": "stock_entry", "fieldtype": "Link", "options": "Stock Entry", "width": 150},
		{"label": _("Posting Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": _("Stock Entry Type"), "fieldname": "stock_entry_type", "fieldtype": "Link", "options": "Stock Entry Type", "width": 140},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 90},
		{"label": _("Item Code"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 130},
		{"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 180},
		{"label": _("Item Group"), "fieldname": "item_group", "fieldtype": "Link", "options": "Item Group", "width": 130},
		{"label": _("UOM"), "fieldname": "uom", "fieldtype": "Link", "options": "UOM", "width": 80},
		{"label": _("Qty"), "fieldname": "qty", "disable_total": 1, "fieldtype": "Float", "width": 90},
		{"label": _("Conversion Factor"), "fieldname": "conversion_factor", "disable_total": 1, "fieldtype": "Float", "width": 100},
		{"label": _("Stock UOM"), "fieldname": "stock_uom", "fieldtype": "Link", "options": "UOM", "width": 80},
		{"label": _("Stock Qty"), "fieldname": "stock_qty", "fieldtype": "Float", "width": 90},
		{"label": _("Valuation Rate"), "fieldname": "valuation_rate", "disable_total": 1, "fieldtype": "Currency", "width": 110},
		{"label": _("Amount"), "fieldname": "amount", "fieldtype": "Currency", "width": 110},
		{"label": _("Source Warehouse"), "fieldname": "source_warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 170},
		{"label": _("Target Warehouse"), "fieldname": "target_warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 170},
		{"label": _("Farm"), "fieldname": "farm", "fieldtype": "Link", "options": "Farm", "width": 120},
		{"label": _("Business Unit"), "fieldname": "business_unit", "fieldtype": "Link", "options": "Business Unit", "width": 120},
		{"label": _("Company"), "fieldname": "company", "fieldtype": "Link", "options": "Company", "width": 130},
		{"label": _("Material Request"), "fieldname": "material_request", "fieldtype": "Link", "options": "Material Request", "width": 140},
		{"label": _("Requested By"), "fieldname": "requested_by", "fieldtype": "Link", "options": "User", "width": 160},
		{"label": _("Requested Qty"), "fieldname": "requested_qty", "disable_total": 1, "fieldtype": "Float", "width": 100},
		{"label": _("Transferred to Date"), "fieldname": "transferred_qty", "disable_total": 1, "fieldtype": "Float", "width": 120},
		{"label": _("Pending Qty"), "fieldname": "pending_qty", "disable_total": 1, "fieldtype": "Float", "width": 100},
		{"label": _("MR Status"), "fieldname": "mr_status", "fieldtype": "Data", "width": 120},
		{"label": _("Created By"), "fieldname": "created_by", "fieldtype": "Link", "options": "User", "width": 160},
	]


def get_data(filters):
	if not (filters.company and filters.from_date and filters.to_date):
		frappe.throw(_("Company, From Date and To Date are required"))

	values = {
		"company": filters.company,
		# Always pin the type so the (stock_entry_type, docstatus, posting_date) index is used.
		"stock_entry_type": filters.get("stock_entry_type") or "Material Transfer",
		"from_date": filters.from_date,
		"to_date": filters.to_date,
		"flower_groups": tuple(get_flower_item_groups()) or ("",),
		"transit": tuple(get_transit_warehouses(filters.company)) or ("",),
	}
	conditions = []

	docstatus_condition = "se.docstatus IN (0, 1)" if filters.get("include_drafts") else "se.docstatus = 1"

	for key, clause in (
		("source_warehouse", "d.s_warehouse = %(source_warehouse)s"),
		("target_warehouse", "d.t_warehouse = %(target_warehouse)s"),
		("item_code", "d.item_code = %(item_code)s"),
		("item_group", "i.item_group IN %(item_groups)s"),
		("material_request", "d.material_request = %(material_request)s"),
		("farm", "COALESCE(NULLIF(d.farm, ''), se.farm) = %(farm)s"),
		("business_unit", "COALESCE(NULLIF(d.business_unit, ''), se.business_unit) = %(business_unit)s"),
	):
		if filters.get(key):
			values[key] = filters[key]
			if key == "item_group":
				values["item_groups"] = tuple(get_item_group_with_descendants(filters[key])) or ("",)
			conditions.append(clause)

	extra_conditions = "".join(f"AND {c}\n\t\t\t" for c in conditions)

	rows = frappe.db.sql(
		f"""
		SELECT
			se.name AS stock_entry,
			se.posting_date,
			se.stock_entry_type,
			IF(se.docstatus = 0, 'Draft', 'Submitted') AS status,
			d.item_code,
			d.item_name,
			i.item_group,
			d.uom,
			d.qty,
			d.conversion_factor,
			d.stock_uom,
			d.transfer_qty AS stock_qty,
			d.valuation_rate,
			d.amount,
			d.s_warehouse AS source_warehouse,
			d.t_warehouse AS target_warehouse,
			COALESCE(NULLIF(d.farm, ''), se.farm) AS farm,
			COALESCE(NULLIF(d.business_unit, ''), se.business_unit) AS business_unit,
			se.company,
			d.material_request,
			d.material_request_item,
			mr.owner AS requested_by,
			se.owner AS created_by
		FROM `tabStock Entry` se
		INNER JOIN `tabStock Entry Detail` d ON d.parent = se.name
		INNER JOIN `tabItem` i ON i.name = d.item_code
		LEFT JOIN `tabMaterial Request` mr ON mr.name = d.material_request
		WHERE se.stock_entry_type = %(stock_entry_type)s
			AND {docstatus_condition}
			AND se.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND se.company = %(company)s
			AND se.purpose = 'Material Transfer'
			AND se.add_to_transit = 0
			AND IFNULL(se.outgoing_stock_entry, '') = ''
			AND i.item_group NOT IN %(flower_groups)s
			AND IFNULL(d.s_warehouse, '') NOT IN %(transit)s
			AND IFNULL(d.t_warehouse, '') NOT IN %(transit)s
			{extra_conditions}
		ORDER BY se.posting_date DESC, se.name, d.idx
		""",
		values,
		as_dict=True,
	)
	add_material_request_progress(rows)
	if filters.get("pending_only"):
		rows = [
			r for r in rows if flt(r.pending_qty) > 0 and r.mr_status not in ("Stopped", "Closed", "Cancelled")
		]
	return rows


def add_material_request_progress(rows):
	"""Requested / transferred-to-date / pending (stock UOM) of each row's Material Request line.

	Transferred to Date is ERPNext's own `ordered_qty` on the request line: the sum of submitted
	Stock Entry lines against it, transit dispatches included (End Transit receipts carry no request
	link, so nothing counts twice). It is the request line's current state, so every transfer against
	the same line shows the same figures.
	"""
	mr_items = tuple({r.material_request_item for r in rows if r.material_request_item})
	if not mr_items:
		return
	lines = {
		m.name: m
		for m in frappe.db.sql(
			"""
			SELECT mri.name, mri.stock_qty, mri.ordered_qty, mr.status
			FROM `tabMaterial Request Item` mri
			INNER JOIN `tabMaterial Request` mr ON mr.name = mri.parent
			WHERE mri.name IN %(names)s
			""",
			{"names": mr_items},
			as_dict=True,
		)
	}
	for row in rows:
		line = lines.get(row.material_request_item)
		if not line:
			continue
		row.update(
			requested_qty=flt(line.stock_qty),
			transferred_qty=flt(line.ordered_qty),
			pending_qty=max(flt(line.stock_qty) - flt(line.ordered_qty), 0),
			mr_status=line.status,
		)

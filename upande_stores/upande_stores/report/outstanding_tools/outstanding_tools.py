import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce

from upande_stores.upande_stores.doctype.tools_management.tools_management import get_dimension_fieldnames


def execute(filters=None):
	filters = frappe._dict(filters or {})
	return get_columns(), get_data(filters)


def get_columns():
	columns = [
		{"label": _("Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": _("Tools Management"), "fieldname": "tools_management", "fieldtype": "Link", "options": "Tools Management", "width": 150},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 120},
		{"label": _("Supervisor"), "fieldname": "supervisor_name", "fieldtype": "Data", "width": 150},
		{"label": _("Issued At"), "fieldname": "issued_at", "fieldtype": "Datetime", "width": 150},
		{"label": _("Issued To"), "fieldname": "recipient_type", "fieldtype": "Data", "width": 120},
		{"label": _("Recipient"), "fieldname": "recipient_name", "fieldtype": "Data", "width": 160},
		{"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 120},
		{"label": _("Contact"), "fieldname": "contact", "fieldtype": "Link", "options": "Contact", "width": 110},
		{"label": _("ID / Passport No."), "fieldname": "borrower_id_number", "fieldtype": "Data", "width": 120},
		{"label": _("Phone"), "fieldname": "borrower_phone", "fieldtype": "Data", "width": 110},
		{"label": _("Tool"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 120},
		{"label": _("Tool Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 150},
		{"label": _("Serial No"), "fieldname": "serial_no", "fieldtype": "Link", "options": "Serial No", "width": 130},
		{"label": _("UOM"), "fieldname": "uom", "fieldtype": "Link", "options": "UOM", "width": 70},
		{"label": _("Warehouse"), "fieldname": "warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 140},
		{"label": _("Issued"), "fieldname": "qty_issued", "fieldtype": "Float", "width": 80},
		{"label": _("Returned"), "fieldname": "qty_returned", "fieldtype": "Float", "width": 90},
		{"label": _("Damaged"), "fieldname": "qty_damaged", "fieldtype": "Float", "width": 90},
		{"label": _("Lost"), "fieldname": "qty_lost", "fieldtype": "Float", "width": 80},
		{"label": _("Not Returned"), "fieldname": "not_returned", "fieldtype": "Float", "width": 110},
		{"label": _("Unaccounted"), "fieldname": "unaccounted", "fieldtype": "Float", "width": 110},
	]
	for fieldname in get_dimension_fieldnames():
		df = frappe.get_meta("Tools Management Item").get_field(fieldname)
		if df:
			columns.append(
				{"label": _(df.label), "fieldname": fieldname, "fieldtype": "Link", "options": df.options, "width": 130}
			)
	columns.append({"label": _("Remarks"), "fieldname": "remarks", "fieldtype": "Small Text", "width": 200})
	return columns


def get_data(filters):
	ti = frappe.qb.DocType("Tools Management")
	tii = frappe.qb.DocType("Tools Management Item")
	returned = Coalesce(tii.qty_returned, 0)
	not_returned = tii.qty_issued - returned
	unaccounted = not_returned - Coalesce(tii.qty_damaged, 0) - Coalesce(tii.qty_lost, 0)

	# Dimensions come from each row, which may differ from the form's defaults.
	dimensions = [f for f in get_dimension_fieldnames() if frappe.get_meta("Tools Management Item").has_field(f)]
	query = (
		frappe.qb.from_(tii)
		.join(ti)
		.on(ti.name == tii.parent)
		.select(
			ti.posting_date,
			ti.name.as_("tools_management"),
			ti.status,
			tii.supervisor_name,
			tii.issued_at,
			ti.warehouse,
			ti.remarks,
			tii.recipient_type,
			tii.recipient_name,
			tii.employee,
			tii.contact,
			tii.borrower_id_number,
			tii.borrower_phone,
			tii.item_code,
			tii.item_name,
			tii.serial_no,
			tii.uom,
			tii.qty_issued,
			returned.as_("qty_returned"),
			Coalesce(tii.qty_damaged, 0).as_("qty_damaged"),
			Coalesce(tii.qty_lost, 0).as_("qty_lost"),
			not_returned.as_("not_returned"),
			unaccounted.as_("unaccounted"),
			*[tii[f] for f in dimensions],
		)
		# Rows still waiting for a scan were never handed over, so they are not out.
		.where((ti.docstatus == 1) & (ti.status != "Closed") & tii.issued_at.isnotnull() & (not_returned > 0))
		.orderby(ti.posting_date)
		.orderby(ti.name)
		.orderby(tii.issued_at)
	)

	if filters.company:
		query = query.where(ti.company == filters.company)
	if filters.from_date:
		query = query.where(ti.posting_date >= filters.from_date)
	if filters.to_date:
		query = query.where(ti.posting_date <= filters.to_date)
	if filters.warehouse:
		query = query.where(ti.warehouse == filters.warehouse)
	if filters.supervisor:
		query = query.where(tii.supervisor == filters.supervisor)
	if filters.employee:
		query = query.where(tii.employee == filters.employee)
	if filters.recipient_type:
		query = query.where(tii.recipient_type == filters.recipient_type)
	if filters.contact:
		query = query.where(tii.contact == filters.contact)
	if filters.item_code:
		query = query.where(tii.item_code == filters.item_code)
	for f in dimensions:
		if values := filters.get(f):
			query = query.where(tii[f].isin(values if isinstance(values, list) else [values]))

	return query.run(as_dict=True)

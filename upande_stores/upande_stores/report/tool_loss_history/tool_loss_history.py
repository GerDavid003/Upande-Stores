import frappe
from frappe import _

from upande_stores.upande_stores.doctype.tools_management.tools_management import get_dimension_fieldnames


def execute(filters=None):
	filters = frappe._dict(filters or {})
	dimensions = [f for f in get_dimension_fieldnames() if frappe.get_meta("Stock Entry Detail").has_field(f)]
	return get_columns(dimensions), get_data(filters, dimensions)


def get_columns(dimensions):
	columns = [
		{"label": _("Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
		{"label": _("Stock Entry"), "fieldname": "stock_entry", "fieldtype": "Link", "options": "Stock Entry", "width": 160},
		{"label": _("Tools Management"), "fieldname": "tools_management", "fieldtype": "Link", "options": "Tools Management", "width": 150},
		{"label": _("Issued To"), "fieldname": "tool_recipient_type", "fieldtype": "Data", "width": 120},
		{"label": _("Recipient"), "fieldname": "tool_recipient", "fieldtype": "Data", "width": 160},
		{"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 120},
		{"label": _("Tool"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 120},
		{"label": _("Tool Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 150},
		{"label": _("Serial No"), "fieldname": "serial_no", "fieldtype": "Link", "options": "Serial No", "width": 130},
		{"label": _("Loss Type"), "fieldname": "tool_loss_type", "fieldtype": "Data", "width": 100},
		{"label": _("Qty"), "fieldname": "qty", "fieldtype": "Float", "width": 80},
		{"label": _("Valuation Rate"), "fieldname": "valuation_rate", "fieldtype": "Currency", "width": 120},
		{"label": _("Amount"), "fieldname": "amount", "fieldtype": "Currency", "width": 120},
		{"label": _("Warehouse"), "fieldname": "warehouse", "fieldtype": "Link", "options": "Warehouse", "width": 140},
	]
	for fieldname in dimensions:
		df = frappe.get_meta("Stock Entry Detail").get_field(fieldname)
		columns.append(
			{"label": _(df.label), "fieldname": fieldname, "fieldtype": "Link", "options": df.options, "width": 130}
		)
	return columns


def get_data(filters, dimensions):
	se = frappe.qb.DocType("Stock Entry")
	sed = frappe.qb.DocType("Stock Entry Detail")
	query = (
		frappe.qb.from_(sed)
		.join(se)
		.on(se.name == sed.parent)
		.select(
			se.posting_date,
			se.name.as_("stock_entry"),
			se.tools_management,
			sed.tool_recipient_type,
			sed.tool_recipient,
			sed.employee,
			sed.item_code,
			sed.item_name,
			sed.serial_no,
			sed.tool_loss_type,
			sed.qty,
			sed.valuation_rate,
			sed.amount,
			sed.s_warehouse.as_("warehouse"),
			*[sed[f] for f in dimensions],
		)
		.where((se.docstatus == 1) & se.tools_management.isnotnull() & (se.tools_management != ""))
		.orderby(se.posting_date)
		.orderby(se.name)
		.orderby(sed.idx)
	)

	if filters.company:
		query = query.where(se.company == filters.company)
	if filters.from_date:
		query = query.where(se.posting_date >= filters.from_date)
	if filters.to_date:
		query = query.where(se.posting_date <= filters.to_date)
	if filters.employee:
		query = query.where(sed.employee == filters.employee)
	if filters.item_code:
		query = query.where(sed.item_code == filters.item_code)
	if filters.recipient_type:
		query = query.where(sed.tool_recipient_type == filters.recipient_type)
	if filters.tool_loss_type:
		query = query.where(sed.tool_loss_type == filters.tool_loss_type)
	for f in dimensions:
		if values := filters.get(f):
			query = query.where(sed[f].isin(values if isinstance(values, list) else [values]))

	return query.run(as_dict=True)

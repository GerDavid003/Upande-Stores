"""Carry the Material Request Item's cost center onto the Stock Entry.

The cost center is filled when the Stock Entry is built from the Material
Request, so it is already on the unsaved form and the user can change it
before the first save. Nothing here overwrites a cost center already on a row.
"""

import frappe
from erpnext.stock.doctype.material_request.material_request import (
	make_stock_entry as _make_stock_entry,
)


@frappe.whitelist()
def make_stock_entry(source_name: str, target_doc: str | dict | None = None):
	# "Get Items From > Material Request" passes the form's current doc; rows
	# already on it may carry a cost center the user picked, so leave them be.
	existing_rows = set()
	if target_doc:
		parsed = frappe.parse_json(target_doc) if isinstance(target_doc, str) else target_doc
		existing_rows = {row.get("name") for row in parsed.get("items") or [] if row.get("name")}

	doc = _make_stock_entry(source_name, target_doc)
	set_cost_center_from_material_request(
		doc, overwrite=True, skip_rows=existing_rows
	)
	return doc


def before_insert(doc, method=None):
	# Stock Entries made without the mapper (API, imports, other code): fill only
	# rows left blank, so a cost center the user chose is never replaced.
	set_cost_center_from_material_request(doc, overwrite=False)


def set_cost_center_from_material_request(doc, overwrite, skip_rows=()):
	rows = [
		row
		for row in doc.get("items") or []
		if row.get("material_request_item")
		and row.get("name") not in skip_rows
		and (overwrite or not row.get("cost_center"))
	]
	if not rows:
		return

	cost_centers = dict(
		frappe.get_all(
			"Material Request Item",
			filters={"name": ("in", list({row.material_request_item for row in rows}))},
			fields=["name", "cost_center"],
			as_list=True,
		)
	)
	for row in rows:
		if cost_centers.get(row.material_request_item):
			row.cost_center = cost_centers[row.material_request_item]

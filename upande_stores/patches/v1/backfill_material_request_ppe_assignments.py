import frappe

CHILD = "Material Request PPE Assignment"
TABLE = "custom_ppe_assignments"


def execute():
	"""Fill Material Request.custom_ppe_assignments for PPE MRs raised before
	the table existed, from the two fields on Employee PPE Assignment that
	point back at them (replacement_material_request for issue MRs,
	replacement_purchase_request for purchase MRs). Rows already present are
	skipped, so this is safe to re-run.

	Also drops the hand-made custom Connections rows that the code now
	supplies (Material Request -> Employee PPE Assignment via the dashboard
	hook, Employee PPE Assignment -> PPE Inspection via the doctype JSON), so
	the Connections tabs don't list them twice.

	Runs post_model_sync, so the child table exists. The Material Request
	custom field itself syncs after patches, but a Table field has no column
	on the parent, so the rows can be written before it lands."""
	_backfill()
	_drop_superseded_custom_links()


def _backfill():
	if not frappe.db.table_exists(CHILD):
		return

	wanted = {}  # mr -> [assignment rows], in assignment order
	for field in ("replacement_material_request", "replacement_purchase_request"):
		for row in frappe.get_all(
			"Employee PPE Assignment",
			filters={field: ["is", "set"]},
			fields=["name", "employee", "item_code", field],
			order_by="creation asc",
		):
			wanted.setdefault(row[field], []).append(row)

	if not wanted:
		return

	existing_mrs = set(
		frappe.get_all("Material Request", filters={"name": ["in", list(wanted)]}, pluck="name")
	)
	existing_rows = {
		(r.parent, r.employee_ppe_assignment): r.idx
		for r in frappe.get_all(
			CHILD,
			filters={
				"parenttype": "Material Request",
				"parentfield": TABLE,
				"parent": ["in", list(existing_mrs)],
			},
			fields=["parent", "employee_ppe_assignment", "idx"],
		)
	}

	for mr, assignments in wanted.items():
		if mr not in existing_mrs:
			continue
		idx = max((i for (p, _a), i in existing_rows.items() if p == mr), default=0)
		for a in assignments:
			if (mr, a.name) in existing_rows:
				continue
			idx += 1
			frappe.get_doc(
				{
					"doctype": CHILD,
					"parent": mr,
					"parenttype": "Material Request",
					"parentfield": TABLE,
					"idx": idx,
					"employee_ppe_assignment": a.name,
					"employee": a.employee,
					"item_code": a.item_code,
				}
			).db_insert()
			existing_rows[(mr, a.name)] = idx


def _drop_superseded_custom_links():
	for parent, link_doctype in (
		("Material Request", "Employee PPE Assignment"),
		("Employee PPE Assignment", "PPE Inspection"),
	):
		frappe.db.delete(
			"DocType Link",
			{"parent": parent, "parenttype": "Customize Form", "link_doctype": link_doctype, "custom": 1},
		)
		frappe.clear_cache(doctype=parent)

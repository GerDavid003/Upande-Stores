import json

import frappe
from erpnext.setup.doctype.item_group.item_group import get_item_group_defaults
from erpnext.stock.doctype.item.item import get_item_defaults
from frappe import _
from frappe.utils import add_months, today


def _default_warehouse(item_code, company):
	"""The warehouse a Material Request Item row for `item_code`/`company`
	should use, mirroring core ERPNext's own resolution order (see
	erpnext.stock.get_item_details.get_item_warehouse_): the Item's own
	default warehouse for this company, falling back to its Item Group's,
	falling back to Stock Settings' global default. Material Request Item's
	own warehouse field is mandatory for any stock item -- these bulk-created
	rows never went through the Desk form's client-side item-defaults fetch,
	so nothing else would ever populate it.
	"""
	item_defaults = get_item_defaults(item_code, company) or {}
	if item_defaults.get("default_warehouse"):
		return item_defaults["default_warehouse"]

	item_group_defaults = get_item_group_defaults(item_code, company) or {}
	if item_group_defaults.get("default_warehouse"):
		return item_group_defaults["default_warehouse"]

	return frappe.get_single_value("Stock Settings", "default_warehouse")


def _default_cost_center(item_code, company):
	"""Same resolution order as `_default_warehouse`, for the buying cost
	center: the Item's own default for this company, falling back to its
	Item Group's. Used only when there's no Employee PPE Assignment to pull
	`cost_center` from directly (onboarding's initial issuance has no prior
	assignment), or as a last resort when an assignment's own `cost_center`
	is blank.
	"""
	item_defaults = get_item_defaults(item_code, company) or {}
	if item_defaults.get("buying_cost_center"):
		return item_defaults["buying_cost_center"]

	item_group_defaults = get_item_group_defaults(item_code, company) or {}
	return item_group_defaults.get("buying_cost_center")


def _matching_ppe_policies(company, department, designation):
	"""Active PPE Policies for this exact company where department/designation
	are either unset on the policy (wildcard) or match exactly."""
	policies = frappe.get_all(
		"PPE Policy",
		filters={"active": 1, "company": company},
		fields=["name", "department", "designation"],
	)
	matched = []
	for policy in policies:
		dept_match = (not policy.department) or (policy.department == (department or ""))
		desig_match = (not policy.designation) or (policy.designation == (designation or ""))
		if dept_match and desig_match:
			matched.append(policy.name)
	return matched


@frappe.whitelist()
def get_ppe_requirements_for_onboarding(employee):
	if not frappe.has_permission("PPE Policy", "read"):
		frappe.throw(
			_("Not permitted to read PPE Policy data."), frappe.PermissionError
		)

	emp = frappe.db.get_value(
		"Employee", employee, ["company", "department", "designation"], as_dict=True
	)
	if not emp:
		frappe.throw(_("Employee {0} not found.").format(employee))
	if not emp.company:
		frappe.throw(_("Employee {0} has no Company set.").format(employee))

	policy_names = _matching_ppe_policies(emp.company, emp.department, emp.designation)

	merged = {}
	for policy_name in policy_names:
		policy = frappe.get_doc("PPE Policy", policy_name)
		for row in policy.items:
			if row.item_code in merged:
				merged[row.item_code]["quantity"] += row.quantity
			else:
				merged[row.item_code] = {
					"item_code": row.item_code,
					"item_name": row.item_name or row.item_code,
					"quantity": row.quantity,
				}
	return [row for row in merged.values() if row["quantity"] > 0]


@frappe.whitelist()
def create_ppe_onboarding_material_request(onboarding, employee, items):
	if not frappe.has_permission("Employee Onboarding", "write", doc=onboarding):
		frappe.throw(
			_("Not permitted to write to Employee Onboarding {0}.").format(onboarding),
			frappe.PermissionError,
		)

	onboarding_employee = frappe.db.get_value("Employee Onboarding", onboarding, "employee")
	if not onboarding_employee:
		frappe.throw(_("Employee Onboarding {0} not found.").format(onboarding))
	if onboarding_employee != employee:
		frappe.throw(_("Employee does not match the Employee Onboarding record."))

	existing_mr = frappe.db.get_value(
		"Employee Onboarding", onboarding, "custom_ppe_material_request"
	)
	if existing_mr:
		frappe.throw(
			_("A PPE Material Request ({0}) already exists for this onboarding.").format(existing_mr)
		)

	if isinstance(items, str):
		items = json.loads(items)
	if not items:
		frappe.throw(_("Items list is empty."))

	emp = frappe.db.get_value(
		"Employee", employee, ["company", "custom_farm", "custom_business_unit"], as_dict=True
	)
	if not emp or not emp.company:
		frappe.throw(_("Employee {0} has no Company set.").format(employee))

	mr = frappe.get_doc(
		{
			"doctype": "Material Request",
			"material_request_type": "Material Issue",
			"schedule_date": today(),
			"company": emp.company,
			"custom_farm": emp.custom_farm or "",
			"custom_business_unit": emp.custom_business_unit or "",
			"custom_ppe_issuance": 1,
		}
	)
	for item in items:
		mr.append(
			"items",
			{
				"item_code": item["item_code"],
				"qty": item["quantity"],
				"employee": employee,
				"schedule_date": today(),
				"description": "PPE Issuance",
				"custom_purpose": "PPE Issuing",
				"warehouse": _default_warehouse(item["item_code"], emp.company),
				"cost_center": _default_cost_center(item["item_code"], emp.company),
			},
		)
	mr.insert()

	frappe.db.set_value("Employee Onboarding", onboarding, "custom_ppe_material_request", mr.name)
	return mr.name


def _assignment_eligible_for_replacement(assignment):
	if assignment.status == "Replaced":
		# Already superseded by a real replacement assignment -- a stale
		# last_inspection_status of "Worn Out"/"Lost" from before it was
		# replaced must not make it look eligible again.
		return False
	return assignment.status in ("Inactive", "Expired", "Returned") or assignment.last_inspection_status in (
		"Worn Out",
		"Lost",
	)


def _load_assignments(assignments):
	if isinstance(assignments, str):
		assignments = json.loads(assignments)
	if not assignments:
		frappe.throw(_("No assignments selected."))

	docs = []
	for name in assignments:
		doc = frappe.get_doc("Employee PPE Assignment", name)
		if not frappe.has_permission("Employee PPE Assignment", "write", doc=doc):
			frappe.throw(
				_("Not permitted to write to Employee PPE Assignment {0}.").format(doc.name),
				frappe.PermissionError,
			)
		docs.append(doc)
	return docs


def _record_assignments(mr, assignments):
	"""List the assignments on the MR itself. Item rows merge (by employee+item
	for issues, by item for purchases) so they can't say which assignments they
	cover; the Material Request Connections tab reads this table instead."""
	for assignment in assignments:
		mr.append(
			"custom_ppe_assignments",
			{
				"employee_ppe_assignment": assignment.name,
				"employee": assignment.employee,
				"item_code": assignment.item_code,
			},
		)


def _check_same_scope(assignments):
	first = assignments[0]
	for assignment in assignments[1:]:
		if assignment.company != first.company:
			frappe.throw(
				_("All assignments must have the same Company. {0} has a different Company.").format(
					assignment.name
				)
			)
		if assignment.farm != first.farm:
			frappe.throw(
				_("All assignments must have the same Farm. {0} has a different Farm.").format(assignment.name)
			)
		if assignment.business_unit != first.business_unit:
			frappe.throw(
				_(
					"All assignments must have the same Business Unit. {0} has a different Business Unit."
				).format(assignment.name)
			)
	return first


@frappe.whitelist()
def create_bulk_ppe_material_request(assignments):
	docs = _load_assignments(assignments)
	first = _check_same_scope(docs)

	# Merge by (employee, item_code), not item_code alone -- employee now
	# lives on the item row directly, so a row can only ever belong to one
	# employee. Two assignments for the same employee and same item still
	# merge into one row with the summed quantity; different employees
	# needing the same item get separate rows. cost_center is fetched from
	# the assignment being replaced (falling back to the item/item group
	# default when the assignment itself has none set) -- the last
	# assignment seen for a merged key wins, same as qty accumulates.
	merged_items = {}
	for assignment in docs:
		if assignment.replacement_requested:
			frappe.throw(_("{0} has already been requested for replacement.").format(assignment.name))
		if not _assignment_eligible_for_replacement(assignment):
			frappe.throw(_("{0} is not eligible for replacement.").format(assignment.name))
		key = (assignment.employee, assignment.item_code)
		row = merged_items.setdefault(key, {"qty": 0, "cost_center": None})
		row["qty"] += assignment.quantity or 1
		row["cost_center"] = assignment.cost_center or row["cost_center"]

	mr = frappe.get_doc(
		{
			"doctype": "Material Request",
			"material_request_type": "Material Issue",
			"schedule_date": today(),
			"company": first.company,
			"custom_farm": first.farm,
			"custom_business_unit": first.business_unit,
			"custom_ppe_issuance": 1,
		}
	)
	for (employee, item_code), row in merged_items.items():
		mr.append(
			"items",
			{
				"item_code": item_code,
				"qty": row["qty"],
				"employee": employee,
				"schedule_date": today(),
				"description": "PPE Issuance",
				"custom_purpose": "PPE Issuing",
				"warehouse": _default_warehouse(item_code, first.company),
				"cost_center": row["cost_center"] or _default_cost_center(item_code, first.company),
			},
		)
	_record_assignments(mr, docs)
	mr.insert()

	for assignment in docs:
		frappe.db.set_value(
			"Employee PPE Assignment",
			assignment.name,
			{"replacement_requested": 1, "replacement_material_request": mr.name},
		)
	return mr.name


@frappe.whitelist()
def mark_ppe_assignment_returned(assignment):
	doc = frappe.get_doc("Employee PPE Assignment", assignment)
	if not frappe.has_permission("Employee PPE Assignment", "write", doc=doc):
		frappe.throw(
			_("Not permitted to write to Employee PPE Assignment {0}.").format(doc.name),
			frappe.PermissionError,
		)
	if doc.status in ("Returned", "Replaced"):
		frappe.throw(_("{0} is already {1} and cannot be marked as Returned.").format(doc.name, doc.status))

	doc.status = "Returned"
	doc.returned_date = today()
	doc.save(ignore_permissions=True)
	return doc.status


@frappe.whitelist()
def create_bulk_ppe_purchase_request(assignments):
	docs = _load_assignments(assignments)
	first = _check_same_scope(docs)

	merged_items = {}
	for assignment in docs:
		if not assignment.replacement_material_request:
			frappe.throw(
				_("{0} does not have a replacement material request. Please create one first.").format(
					assignment.name
				)
			)
		if assignment.replacement_purchase_request:
			frappe.throw(
				_("{0} already has a purchase request: {1}").format(
					assignment.name, assignment.replacement_purchase_request
				)
			)
		row = merged_items.setdefault(assignment.item_code, {"qty": 0, "cost_center": None})
		row["qty"] += assignment.quantity or 1
		row["cost_center"] = assignment.cost_center or row["cost_center"]

	mr = frappe.get_doc(
		{
			"doctype": "Material Request",
			"material_request_type": "Purchase",
			"schedule_date": add_months(today(), 1),
			"company": first.company,
			"custom_farm": first.farm,
			"custom_business_unit": first.business_unit,
		}
	)
	for item_code, row in merged_items.items():
		mr.append(
			"items",
			{
				"item_code": item_code,
				"qty": row["qty"],
				"schedule_date": add_months(today(), 1),
				"description": "PPE Purchase",
				"custom_purpose": "PPE Issuing",
				"warehouse": _default_warehouse(item_code, first.company),
				"cost_center": row["cost_center"] or _default_cost_center(item_code, first.company),
			},
		)
	_record_assignments(mr, docs)
	mr.insert()

	for assignment in docs:
		frappe.db.set_value(
			"Employee PPE Assignment", assignment.name, "replacement_purchase_request", mr.name
		)
	return mr.name

import frappe
from frappe import _

from upande_stores.tasks import compute_next_inspection_due


def _resolve_material_request(doc):
	"""The Material Request this Stock Entry was created against, if any --
	the first item row with a non-empty material_request. Confirmed with the
	requester that a Stock Entry in this flow is always created against
	exactly one Material Request via its "Create" button."""
	for row in doc.items:
		if row.material_request:
			return row.material_request
	return None


def _find_allocation_row(material_request, employee, item_code, material_request_item=None):
	"""Match the Material Request Item row a Stock Entry item row fulfils.

	Preferred: the row's own material_request_item link, when set --
	populated whenever the Stock Entry was created via Material Request's
	"Create" button (the standard flow), and points at the exact allocation
	row unambiguously. This is the only path that can tell apart two rows
	sharing the same (employee, item_code) with different cost_center --
	validate_employee_allocations allows that combination specifically
	because this lookup resolves it correctly; employee+item_code alone
	could not.

	Falls back to (material_request, item_code, employee) -- the row
	allocated to exactly this employee -- for Stock Entries not created
	through that mapped flow (no material_request_item set on the row).
	If no such row exists either, falls back further to a row with the
	same item_code and a blank employee (no per-employee attribution at
	all; only reachable for non-Material-Issue request types, since
	Material Issue requires employee on every row).

	Locks the matched row for update so concurrent submits/cancels against
	the same allocation serialize instead of racing on a stale read.
	"""
	fields = ["name", "employee", "qty", "qty_issued", "issued_via_stock_entry"]

	if material_request_item:
		row = frappe.db.get_value(
			"Material Request Item",
			{"name": material_request_item, "parent": material_request, "parenttype": "Material Request"},
			fields,
			as_dict=True,
			for_update=True,
		)
		if row:
			return row

	row = frappe.db.get_value(
		"Material Request Item",
		{
			"parent": material_request,
			"parenttype": "Material Request",
			"item_code": item_code,
			"employee": employee,
		},
		fields,
		as_dict=True,
		for_update=True,
	)
	if row:
		return row
	return frappe.db.get_value(
		"Material Request Item",
		{
			"parent": material_request,
			"parenttype": "Material Request",
			"item_code": item_code,
			# An unset Link field lands in the DB as NULL, not "" -- match
			# both so this fallback finds a genuinely-blank-employee row
			# regardless of which representation is stored.
			"employee": ["in", ["", None]],
		},
		fields,
		as_dict=True,
		for_update=True,
	)


def lock_issued_employee(doc, method=None):
	"""Stock Entry on_submit: for each of this Stock Entry's item rows, find
	the Material Request Item row it fulfils and record the issuance
	against it directly on that row.

	Row has employee matching doc.bio_employee: qty_issued accumulates
	across Stock Entries; the row only locks (drops out of upande_ta's
	bio_employee query, via issued_via_stock_entry) once qty_issued reaches
	qty, so a partial issuance leaves the employee selectable for a
	follow-up entry. Throws if this allocation was already fully satisfied
	before this Stock Entry. Does not cap how much a single Stock Entry may
	issue against an allocation -- overshooting the remaining quantity
	simply locks the row as satisfied; validating that is out of scope.

	Row has no employee at all (blank -- only possible for non-Material-
	Issue request types): not tracked, no-op.

	No-ops if there's no Material Request context or no bio_employee set.
	Throws if every Material Request Item row with this item_code has some
	other, specific employee set -- i.e. doc.bio_employee was never
	allocated this item_code under this Material Request -- rather than
	silently skipping the row: issuing an allocated item to the wrong
	person (or to someone with no allocation at all) must be blocked
	outright, not merely left untracked.
	"""
	material_request = _resolve_material_request(doc)
	if not material_request or not doc.get("bio_employee"):
		return

	for row in doc.items:
		if not row.item_code:
			continue

		allocation = _find_allocation_row(
			material_request, doc.bio_employee, row.item_code, row.get("material_request_item")
		)
		if not allocation:
			frappe.throw(
				_("{0} is not allocated Item {1} under Material Request {2}.").format(
					frappe.bold(doc.bio_employee), frappe.bold(row.item_code), frappe.bold(material_request)
				)
			)

		if allocation.employee:
			if allocation.qty_issued >= allocation.qty:
				frappe.throw(
					_("Employee {0} has already been fully issued {1} under Material Request {2}.").format(
						frappe.bold(doc.bio_employee), frappe.bold(row.item_code), frappe.bold(material_request)
					)
				)
			new_qty_issued = allocation.qty_issued + (row.qty or 0)
			updates = {"qty_issued": new_qty_issued}
			if new_qty_issued >= allocation.qty:
				updates["issued_via_stock_entry"] = doc.name
			frappe.db.set_value("Material Request Item", allocation.name, updates)
		else:
			existing = allocation.issued_via_stock_entry
			if existing and existing != doc.name:
				frappe.throw(
					_(
						"Employee {0} has already been issued items under Material Request {1} via Stock Entry {2}."
					).format(frappe.bold(doc.bio_employee), frappe.bold(material_request), frappe.bold(existing))
				)
			frappe.db.set_value("Material Request Item", allocation.name, "issued_via_stock_entry", doc.name)


def unlock_issued_employee(doc, method=None):
	"""Stock Entry on_cancel: inverse of lock_issued_employee, per item row.

	Row has employee set: qty_issued decrements by this row's quantity
	(never below 0); issued_via_stock_entry is cleared (reopened) whenever
	qty_issued drops below qty as a result -- regardless of which Stock
	Entry is currently recorded there, since cancelling any contributing
	entry can drop the running total below the threshold.

	Row has no employee: clears the lock only if it currently equals this
	Stock Entry's name.

	Deliberately still no-ops (does NOT throw) when no Material Request
	Item row matches at all -- do not "fix" this to mirror
	lock_issued_employee's throw. Cancel must remain able to unwind a Stock
	Entry that was wrongly submitted before lock_issued_employee's throw
	existed, where no row matches the issued (employee, item_code) pair. If
	cancel also threw on no-match, such a mis-issued, already-submitted
	Stock Entry could never be cancelled.
	"""
	material_request = _resolve_material_request(doc)
	if not material_request or not doc.get("bio_employee"):
		return

	for row in doc.items:
		if not row.item_code:
			continue

		allocation = _find_allocation_row(
			material_request, doc.bio_employee, row.item_code, row.get("material_request_item")
		)
		if not allocation:
			continue

		if allocation.employee:
			new_qty_issued = max(0, allocation.qty_issued - (row.qty or 0))
			updates = {"qty_issued": new_qty_issued}
			if new_qty_issued < allocation.qty:
				updates["issued_via_stock_entry"] = None
			frappe.db.set_value("Material Request Item", allocation.name, updates)
		elif allocation.issued_via_stock_entry == doc.name:
			frappe.db.set_value("Material Request Item", allocation.name, "issued_via_stock_entry", None)


def create_ppe_assignments(doc, method=None):
	"""Stock Entry on_submit: for every custom_is_ppe item issued to
	doc.bio_employee, create an Employee PPE Assignment. No-ops for anything
	that isn't a Material Issue against a bio_employee -- mirrors
	lock_issued_employee's own scoping."""
	if doc.stock_entry_type != "Material Issue" or not doc.get("bio_employee"):
		return

	employee = doc.bio_employee
	employee_name = frappe.db.get_value("Employee", employee, "employee_name")

	for row in doc.items:
		if not row.item_code or not row.qty or row.qty <= 0:
			continue

		is_ppe, lifespan = frappe.db.get_value(
			"Item", row.item_code, ["custom_is_ppe", "custom_ppe_lifespan"]
		)
		if not is_ppe:
			continue
		if not lifespan or lifespan <= 0:
			frappe.throw(_("PPE Lifespan (Months) not set for item {0}").format(row.item_code))

		# Plain existence check -- NOT for_update=True. That was tried as a
		# hardened read mirroring lock_issued_employee's, but proven (against two
		# real concurrent processes) not to actually close the race: `SELECT ...
		# FOR UPDATE` locks nothing when zero rows match, which is exactly the
		# first-issuance case this was meant to protect. Keeping the misleading
		# for_update gave the appearance of a fix without the substance, so it's
		# reverted here. Known, accepted gap: two people issuing the exact same
		# item to the exact same employee at the exact same instant could both
		# pass this check and both insert. This is a manual, button-driven
		# action, so that window is rare enough in practice that a real fix
		# (e.g. locking a stable anchor row instead of a query that may match
		# zero rows) isn't worth the added complexity.
		if frappe.db.exists(
			"Employee PPE Assignment",
			{"employee": employee, "item_code": row.item_code, "status": "Active"},
		):
			frappe.throw(
				_("{0} is already actively assigned to {1}").format(row.item_code, employee_name)
			)

		new_assignment = frappe.get_doc(
			{
				"doctype": "Employee PPE Assignment",
				"employee": employee,
				"employee_name": employee_name,
				"item_code": row.item_code,
				"quantity": row.qty,
				"issue_date": doc.posting_date,
				"lifespan_months": lifespan,
				"next_inspection_due": compute_next_inspection_due(doc.company, None, doc.posting_date),
				"stock_entry": doc.name,
				"company": doc.company,
				"farm": row.get("farm"),
				"business_unit": row.get("business_unit"),
				"cost_center": row.get("cost_center"),
				"status": "Active",
			}
		).insert(ignore_permissions=True)

		# Close out whichever prior assignment this one supersedes: the most
		# recent non-Active assignment for the same employee/item that isn't
		# already pointing at a later replacement (so re-issuing the same item
		# a third time links to the second assignment, not the first). Not
		# scoped to the formal bulk-replacement-request flow (unlike the
		# duplicate-active guard above, which only blocks a second *Active*
		# assignment) -- any Stock Entry that issues this item to this
		# employee again should surface the link, including a plain ad-hoc
		# Material Issue with no Material Request involved at all. Its status
		# moves to "Replaced" regardless of what it was before (Inactive,
		# Expired, Returned) -- that prior status no longer matters once a
		# real replacement has actually been issued.
		old_name = frappe.db.get_value(
			"Employee PPE Assignment",
			{
				"employee": employee,
				"item_code": row.item_code,
				"name": ["!=", new_assignment.name],
				"status": ["!=", "Active"],
				"replacement_assignment": ["in", ["", None]],
			},
			"name",
			order_by="issue_date desc, creation desc",
		)
		if old_name:
			# .save(), not frappe.db.set_value: Employee PPE History is kept in
			# sync by Employee PPE Assignment's own on_update hook, which a raw
			# set_value bypasses entirely -- the History row would otherwise
			# never see the status move to "Replaced".
			old_assignment = frappe.get_doc("Employee PPE Assignment", old_name)
			old_assignment.replacement_assignment = new_assignment.name
			old_assignment.status = "Replaced"
			old_assignment.save(ignore_permissions=True)


def inherit_accounting_dimensions_from_material_request(doc, method=None):
	"""Stock Entry validate: a row created from a Material Request Item
	should carry that item's cost center, farm, and business unit -- not
	whatever Stock Entry itself defaulted to. Runs on every save, not just
	insert, so it self-heals if something resets a row's value afterward."""
	for row in doc.items:
		if not row.material_request_item:
			continue
		mr_item = frappe.db.get_value(
			"Material Request Item",
			row.material_request_item,
			["cost_center", "farm", "business_unit"],
			as_dict=True,
		)
		if not mr_item:
			continue
		if mr_item.cost_center:
			row.cost_center = mr_item.cost_center
		if mr_item.farm:
			row.farm = mr_item.farm
		if mr_item.business_unit:
			row.business_unit = mr_item.business_unit


def delete_ppe_assignments(doc, method=None):
	"""Stock Entry on_cancel: inverse of create_ppe_assignments. Fully delete
	every Employee PPE Assignment this exact Stock Entry created (keyed by the
	assignment's stock_entry field), rather than merely deactivating them, so a
	later re-issue of the same item to the same employee isn't blocked by
	create_ppe_assignments' duplicate-active guard. Employee PPE Assignment's
	own on_trash handles clearing every inbound link that would otherwise
	block the delete (a prior assignment's replacement_assignment, a PPE
	Inspection Item's employee_ppe_assignment) and cleaning up the linked
	Employee PPE History row -- this function just triggers the delete.

	Each assignment is deleted in its own try/except: a delete that's blocked
	for one assignment (e.g. some other, unhandled inbound link) must not stop
	the rest of this Stock Entry's assignments from being cleaned up, and must
	not abort the on_cancel hook -- the Stock Entry cancel itself must still go
	through. Failures are logged via frappe.log_error rather than swallowed."""
	assignment_names = frappe.get_all(
		"Employee PPE Assignment", filters={"stock_entry": doc.name}, pluck="name"
	)
	for name in assignment_names:
		try:
			frappe.delete_doc("Employee PPE Assignment", name, ignore_permissions=True)
		except Exception:
			frappe.log_error(
				title=f"delete_ppe_assignments: failed to delete {name} for Stock Entry {doc.name}",
				message=frappe.get_traceback(),
			)


def validate_transit_driver_vehicle(doc, method=None):
	"""Driver Name and Vehicle Registration travel with goods sent via a transit warehouse.

	Required on an Add to Transit entry. On an End Transit entry they are always copied from the
	outgoing (dispatch) entry, so the receipt shows the same driver and truck -- even when the
	dispatch predates these fields and they are blank.
	"""
	if doc.purpose != "Material Transfer":
		return

	doc.custom_driver_name = (doc.get("custom_driver_name") or "").strip()

	if doc.outgoing_stock_entry:
		driver, vehicle = frappe.db.get_value(
			"Stock Entry", doc.outgoing_stock_entry, ["custom_driver_name", "custom_vehicle"]
		) or (None, None)
		doc.custom_driver_name = driver or ""
		doc.custom_vehicle = vehicle or None
		return

	if doc.add_to_transit and not (doc.custom_driver_name and doc.get("custom_vehicle")):
		frappe.throw(
			_("Driver Name and Vehicle Registration are required when Add to Transit is ticked"),
			title=_("Missing Transport Details"),
		)

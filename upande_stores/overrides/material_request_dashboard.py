import frappe
from frappe import _

# An Employee PPE Assignment points at its issue MR through
# replacement_material_request and at its purchase MR through
# replacement_purchase_request, and a connection can follow only one field per
# doctype. So the MR lists its own assignments (custom_ppe_assignments, filled
# by upande_stores.api.ppe) and the Connections tab reads them from there.
PPE_ASSIGNMENT_LINK = ["custom_ppe_assignments", "employee_ppe_assignment"]


def get_dashboard_data(data):
	data = frappe._dict(data)

	internal_links = data.get("internal_links") or {}
	internal_links["Employee PPE Assignment"] = list(PPE_ASSIGNMENT_LINK)
	data["internal_links"] = internal_links

	transactions = data.get("transactions") or []
	if not any("Employee PPE Assignment" in group.get("items", []) for group in transactions):
		transactions.append({"label": _("PPE"), "items": ["Employee PPE Assignment"]})
	data["transactions"] = transactions

	return data

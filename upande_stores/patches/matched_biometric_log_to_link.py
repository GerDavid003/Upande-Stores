import frappe


def execute():
	"""Turn Stock Entry.matched_biometric_log from Data into a Link to Biometric Logs.

	Custom Field validation refuses a Data -> Link change, which stops migrate when
	after_migrate re-syncs the field. Both are varchar(140) in the database, so the
	Custom Field record is updated directly and no column change is needed.
	"""
	name = "Stock Entry-matched_biometric_log"
	if frappe.db.get_value("Custom Field", name, "fieldtype") != "Data":
		return

	frappe.db.set_value(
		"Custom Field",
		name,
		{"fieldtype": "Link", "options": "Biometric Logs"},
		update_modified=False,
	)
	frappe.clear_cache(doctype="Stock Entry")

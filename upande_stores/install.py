import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def after_install():
	setup_custom_fields()
	setup_accounting_dimensions()


def after_migrate():
	setup_custom_fields()
	setup_accounting_dimensions()


def setup_custom_fields():
	custom_fields = get_custom_fields()
	for fields in custom_fields.values():
		for df in fields:
			df.setdefault("module", "Upande Stores")

	# Saving a custom field makes Frappe re-check every Connection on that doctype,
	# including ones other apps or site customisations added (e.g. Stock Entry ->
	# Employee PPE Assignment from upande_ppe). If that app isn't installed yet, the
	# check fails and blocks this install. Migrate already skips the check; do the
	# same here so upande_stores installs on its own, in any order.
	in_fixtures = frappe.flags.in_fixtures
	frappe.flags.in_fixtures = True
	try:
		create_custom_fields(custom_fields, update=True)
	finally:
		frappe.flags.in_fixtures = in_fixtures



def setup_accounting_dimensions():
	"""Add the instance's existing accounting dimensions to our doctypes.

	Dimensions created later are added by ERPNext itself, because the doctypes are
	listed in the accounting_dimension_doctypes hook.
	"""
	from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import (
		create_accounting_dimensions_for_doctype,
	)

	for doctype in frappe.get_hooks("accounting_dimension_doctypes", app_name="upande_stores"):
		create_accounting_dimensions_for_doctype(doctype)


def get_custom_fields():
	return {
		"Stock Entry Type": [
			{
				"fieldname": "requires_biometric_verification",
				"fieldtype": "Check",
				"label": "Requires Biometric Verification",
				"insert_after": "is_standard",
			},
			{
				"fieldname": "disabled",
				"fieldtype": "Check",
				"label": "Disabled",
				"insert_after": "requires_biometric_verification",
			},
		],
		"Stock Entry": [
			# Own section, placed just above the Items section (items_section).
			# Only shown when the selected Stock Entry Type requires biometrics.
			{
				"fieldname": "biometric_verification_section",
				"fieldtype": "Section Break",
				"label": "Biometric Verification",
				"insert_after": "last_scanned_warehouse",
				"depends_on": "eval:doc.requires_biometric",
				"collapsible": 0,
				"collapsible_depends_on": "",
			},
			{
				"fieldname": "requires_biometric",
				"fieldtype": "Check",
				"label": "Requires Biometric",
				"insert_after": "biometric_verification_section",
				"fetch_from": "stock_entry_type.requires_biometric_verification",
				"read_only": 1,
			},
			{
				"fieldname": "bio_employee",
				"fieldtype": "Link",
				"label": "Employee (Receiving)",
				"options": "Employee",
				"insert_after": "requires_biometric",
				"depends_on": "requires_biometric",
				"mandatory_depends_on": "requires_biometric",
			},
			{
				"fieldname": "bio_employee_name",
				"fieldtype": "Data",
				"label": "Employee Name",
				"fetch_from": "bio_employee.employee_name",
				"insert_after": "bio_employee",
				"depends_on": "requires_biometric",
				"read_only": 1,
			},
			{
				"fieldname": "biometric_column_break",
				"fieldtype": "Column Break",
				"insert_after": "bio_employee_name",
			},
			{
				"fieldname": "biometric_status",
				"fieldtype": "Select",
				"label": "Biometric Status",
				"options": "Pending\nVerified\nFailed",
				"default": "Pending",
				"insert_after": "biometric_column_break",
				"depends_on": "requires_biometric",
				"read_only": 1,
				"no_copy": 1,
				"in_standard_filter": 1,
			},
			{
				"fieldname": "biometric_verified_at",
				"fieldtype": "Datetime",
				"label": "Biometric Verified At",
				"insert_after": "biometric_status",
				"depends_on": "requires_biometric",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "matched_biometric_log",
				"fieldtype": "Link",
				"label": "Matched Biometric Log",
				"options": "Biometric Logs",
				"insert_after": "biometric_verified_at",
				"depends_on": "requires_biometric",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "tools_management",
				"fieldtype": "Link",
				"label": "Tools Management",
				"options": "Tools Management",
				"insert_after": "stock_entry_type",
				"depends_on": "tools_management",
				"read_only": 1,
				"no_copy": 1,
				"search_index": 1,
			},
		],
		# Same fieldname on both item tables so ERPNext's Material Request -> Stock Entry
		# mapper copies the employee across automatically.
		"Material Request Item": [
			{
				"fieldname": "employee",
				"fieldtype": "Link",
				"label": "Employee",
				"options": "Employee",
				"insert_after": "item_name",
				"in_list_view": 1,
			},
			{
				"fieldname": "employee_name",
				"fieldtype": "Data",
				"label": "Employee Name",
				"fetch_from": "employee.employee_name",
				"insert_after": "employee",
				"read_only": 1,
			},
		],
		"Stock Entry Detail": [
			{
				"fieldname": "employee",
				"fieldtype": "Link",
				"label": "Employee",
				"options": "Employee",
				"insert_after": "item_name",
				"in_list_view": 1,
				# Lines pulled from a Material Request keep the requested employee
				"read_only_depends_on": "eval:doc.material_request_item",
			},
			{
				"fieldname": "employee_name",
				"fieldtype": "Data",
				"label": "Employee Name",
				"fetch_from": "employee.employee_name",
				"insert_after": "employee",
				"read_only": 1,
			},
			{
				"fieldname": "tool_loss_type",
				"fieldtype": "Select",
				"label": "Tool Loss Type",
				"options": "\nDamaged\nLost",
				"insert_after": "employee_name",
				"depends_on": "tool_loss_type",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "tool_recipient_type",
				"fieldtype": "Select",
				"label": "Tool Issued To",
				"options": "\nEmployee\nVisitor\nTemporary Worker",
				"insert_after": "tool_loss_type",
				"depends_on": "tool_loss_type",
				"read_only": 1,
				"no_copy": 1,
			},
			{
				"fieldname": "tool_recipient",
				"fieldtype": "Data",
				"label": "Tool Recipient",
				"insert_after": "tool_recipient_type",
				"depends_on": "tool_loss_type",
				"read_only": 1,
				"no_copy": 1,
			},
		],
		# Visitors and temporary workers borrow tools as Contacts; only contacts
		# with an ID number can be picked on Tools Management.
		"Contact": [
			{
				"fieldname": "id_number",
				"fieldtype": "Data",
				"label": "ID / Passport No.",
				"insert_after": "mobile_no",
				"in_standard_filter": 1,
			},
		],
		"Stock Settings": [
			{
				"fieldname": "employee_issuance_tab",
				"fieldtype": "Tab Break",
				"label": "Employee Issuance",
				"insert_after": "stock_auth_role",
			},
			{
				"fieldname": "employee_material_request_section",
				"fieldtype": "Section Break",
				"label": "Material Request",
				"insert_after": "employee_issuance_tab",
			},
			{
				"fieldname": "employee_mandatory_in_material_request",
				"fieldtype": "Check",
				"label": "Employee Mandatory on Material Request Items",
				"insert_after": "employee_material_request_section",
			},
			{
				"fieldname": "employee_mandatory_purposes",
				"fieldtype": "Small Text",
				"label": "Purposes Requiring Employee",
				"description": "Comma-separated Material Request purposes, e.g. Material Issue, Material Transfer. "
				"Leave blank to make the employee mandatory for every purpose.",
				"insert_after": "employee_mandatory_in_material_request",
				"depends_on": "employee_mandatory_in_material_request",
			},
			{
				"fieldname": "employee_stock_entry_section",
				"fieldtype": "Section Break",
				"label": "Stock Entry",
				"insert_after": "employee_mandatory_purposes",
			},
			{
				"fieldname": "allow_collection_on_behalf",
				"fieldtype": "Check",
				"label": "Allow Collecting Items on Behalf of Another Employee",
				"description": "If unchecked, a Stock Entry that requires biometric verification can only "
				"issue lines requested for the employee who signs for it.",
				"insert_after": "employee_stock_entry_section",
			},
			{
				"fieldname": "returnable_tools_section",
				"fieldtype": "Section Break",
				"label": "Returnable Tools",
				"insert_after": "allow_collection_on_behalf",
			},
			{
				"fieldname": "returnable_tool_item_groups",
				"fieldtype": "Table MultiSelect",
				"label": "Returnable Tool Item Groups",
				"options": "Returnable Tool Item Group",
				"description": "Only items in these groups (or groups beneath them) can be issued on Tools Management.",
				"insert_after": "returnable_tools_section",
			},
			{
				"fieldname": "default_tool_store_warehouse",
				"fieldtype": "Link",
				"label": "Default Tool Store Warehouse",
				"options": "Warehouse",
				"insert_after": "returnable_tool_item_groups",
			},
			{
				"fieldname": "returnable_tools_column_break",
				"fieldtype": "Column Break",
				"insert_after": "default_tool_store_warehouse",
			},
			{
				"fieldname": "tool_loss_stock_entry_type",
				"fieldtype": "Link",
				"label": "Tool Loss Stock Entry Type",
				"options": "Stock Entry Type",
				"description": "A Material Issue type, used for the Stock Entry that writes off damaged and lost tools.",
				"insert_after": "returnable_tools_column_break",
			},
			{
				"fieldname": "tool_loss_expense_account",
				"fieldtype": "Link",
				"label": "Tool Loss Expense Account",
				"options": "Account",
				"insert_after": "tool_loss_stock_entry_type",
			},
			*get_hrms_settings_fields(),
		],
	}


def get_hrms_settings_fields():
	# Salary Component only exists with HRMS installed.
	if "hrms" not in frappe.get_installed_apps():
		return []

	return [
		{
			"fieldname": "tool_loss_salary_component",
			"fieldtype": "Link",
			"label": "Tool Loss Salary Component",
			"options": "Salary Component",
			"description": "Deduction component used when a Tools Management row is marked Deduct Loss from Salary.",
			"insert_after": "tool_loss_expense_account",
		},
	]

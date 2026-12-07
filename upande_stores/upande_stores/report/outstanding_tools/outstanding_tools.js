frappe.query_reports["Outstanding Tools"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date" },
		{ fieldname: "warehouse", label: __("Warehouse"), fieldtype: "Link", options: "Warehouse" },
		{ fieldname: "supervisor", label: __("Supervisor"), fieldtype: "Link", options: "Employee" },
		{
			fieldname: "recipient_type",
			label: __("Issued To"),
			fieldtype: "Select",
			options: "\nEmployee\nVisitor\nTemporary Worker",
		},
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{ fieldname: "contact", label: __("Contact"), fieldtype: "Link", options: "Contact" },
		{ fieldname: "item_code", label: __("Tool"), fieldtype: "Link", options: "Item" },
		{
			fieldname: "cost_center",
			label: __("Cost Center"),
			fieldtype: "MultiSelectList",
			get_data: (txt) => frappe.db.get_link_options("Cost Center", txt),
		},
		{
			fieldname: "project",
			label: __("Project"),
			fieldtype: "MultiSelectList",
			get_data: (txt) => frappe.db.get_link_options("Project", txt),
		},
	],
};

erpnext.utils.add_dimensions("Outstanding Tools", 11);

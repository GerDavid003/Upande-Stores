frappe.query_reports["Tool Loss History"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
		},
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "item_code", label: __("Tool"), fieldtype: "Link", options: "Item" },
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{
			fieldname: "recipient_type",
			label: __("Issued To"),
			fieldtype: "Select",
			options: "\nEmployee\nVisitor\nTemporary Worker",
		},
		{ fieldname: "tool_loss_type", label: __("Loss Type"), fieldtype: "Select", options: "\nDamaged\nLost" },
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

erpnext.utils.add_dimensions("Tool Loss History", 9);

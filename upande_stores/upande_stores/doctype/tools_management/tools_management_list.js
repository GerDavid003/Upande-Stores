frappe.listview_settings["Tools Management"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = {
			Draft: "red",
			Issued: "orange",
			"Partially Returned": "yellow",
			Returned: "blue",
			"On Hold": "purple",
			Closed: "green",
			Cancelled: "gray",
		};
		return [__(doc.status), colors[doc.status] || "gray", `status,=,${doc.status}`];
	},

	onload(listview) {
		// One Tools Management per warehouse per day: open today's, or start it.
		listview.page.add_inner_button(__("Today's Tools"), () => {
			const dialog = new frappe.ui.Dialog({
				title: __("Today's Tools"),
				fields: [{ fieldname: "warehouse", fieldtype: "Link", options: "Warehouse", label: __("Warehouse"), reqd: 1 }],
				primary_action_label: __("Open"),
				primary_action({ warehouse }) {
					dialog.hide();
					frappe
						.call("upande_stores.upande_stores.doctype.tools_management.tools_management.get_todays_tools_management", { warehouse })
						.then(({ message }) => {
							if (message.name) {
								frappe.set_route("Form", "Tools Management", message.name);
							} else {
								frappe.new_doc("Tools Management", { warehouse, posting_date: frappe.datetime.get_today() });
							}
						});
				},
			});
			frappe
				.call("upande_stores.upande_stores.doctype.tools_management.tools_management.get_default_tool_warehouse")
				.then(({ message }) => message && dialog.set_value("warehouse", message));
			dialog.show();
		});
	},
};

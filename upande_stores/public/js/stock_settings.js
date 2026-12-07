frappe.ui.form.on("Stock Settings", {
	setup(frm) {
		frm.set_query("tool_loss_stock_entry_type", () => ({
			filters: { purpose: "Material Issue" },
		}));
		frm.set_query("tool_loss_expense_account", () => ({
			filters: { root_type: "Expense", is_group: 0 },
		}));
		frm.set_query("default_tool_store_warehouse", () => ({
			filters: { is_group: 0 },
		}));
		if (frm.fields_dict.tool_loss_salary_component) {
			frm.set_query("tool_loss_salary_component", () => ({
				filters: { type: "Deduction" },
			}));
		}
	},
});

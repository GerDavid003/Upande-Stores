// Row fields that can still change once the day is closed.
const CLOSED_DAY_ROW_FIELDS = ["charge_paid", "charge_receipt"];
const TOOLS_MANAGEMENT_METHOD = "upande_stores.upande_stores.doctype.tools_management.tools_management";

frappe.ui.form.on("Tools Management", {
	setup(frm) {
		frm.set_query("item_code", "items", () => ({
			query: `${TOOLS_MANAGEMENT_METHOD}.tool_item_query`,
		}));
		frm.set_query("warehouse", () => ({
			filters: { company: frm.doc.company, is_group: 0 },
		}));
		frm.set_query("supervisor", () => ({
			filters: { company: frm.doc.company, status: "Active" },
		}));
		frm.set_query("employee", "items", () => ({
			filters: { company: frm.doc.company, status: "Active" },
		}));
		// Only contacts with an ID / Passport No. can borrow tools.
		frm.set_query("contact", "items", () => ({
			filters: { id_number: ["is", "set"] },
		}));
		frm.set_query("cost_center", () => ({
			filters: { company: frm.doc.company, is_group: 0 },
		}));
		// Serialised tools: only serials of this tool that are in the store.
		frm.set_query("serial_no", "items", (doc, cdt, cdn) => {
			const row = locals[cdt][cdn];
			return { filters: { item_code: row.item_code, warehouse: doc.warehouse, status: "Active" } };
		});
		frm.set_query("cost_center", "items", () => ({
			filters: { company: frm.doc.company, is_group: 0 },
		}));
		watch_header_dimensions(frm);
	},

	onload(frm) {
		if (frm.is_new() && !frm.doc.warehouse) {
			frappe.call(`${TOOLS_MANAGEMENT_METHOD}.get_default_tool_warehouse`).then((r) => {
				if (r.message && !frm.doc.warehouse) {
					frm.set_value("warehouse", r.message);
				}
			});
		}
	},

	onload_post_render(frm) {
		// A scan on the reader verifies rows server-side; reload so the storekeeper sees it.
		frappe.realtime.off("tools_management_scan_verified");
		frappe.realtime.on("tools_management_scan_verified", (data) => {
			if (data.tools_management !== frm.doc.name || frm.is_dirty()) return;
			frm.reload_doc().then(() => {
				frappe.show_alert({ message: __("Scan verified for {0}", [data.employee]), indicator: "green" });
			});
		});
	},

	refresh(frm) {
		add_biometric_help(frm);
		frm.dashboard.clear_headline();
		const submitted = frm.doc.docstatus === 1;
		const on_hold = submitted && frm.doc.status === "On Hold";
		const closed_day = submitted && frm.doc.status === "Closed";
		const open = submitted && !on_hold && !closed_day;
		const has_pending = (frm.doc.items || []).some((row) => row.bio_status !== "Verified");

		show_status_banner(frm);
		add_recovery_buttons(frm);
		if (frm.doc.requires_biometric && !frm.is_new() && (frm.doc.docstatus === 0 || (open && has_pending))) {
			frm.add_custom_button(__("Check Scans"), () => {
				frappe
					.call(`${TOOLS_MANAGEMENT_METHOD}.check_biometric_scans`, { tools_management: frm.doc.name })
					.then(() => frm.reload_doc());
			});
			show_verification_summary(frm);
		}

		// The form is the day's register: late arrivals are added as new rows on the
		// submitted form. Rows already issued stay locked (and cannot be removed).
		const grid = frm.get_field("items").grid;
		// On hold: returns can still be entered, but no new tools go out.
		const closed = ["Closed", "Cancelled"].includes(frm.doc.status);
		grid.cannot_add_rows = closed || on_hold;
		grid.cannot_delete_rows = closed || on_hold;
		frm.set_df_property("items", "read_only", frm.doc.docstatus === 2 ? 1 : 0);
		// A closed day only takes borrower payments; everything else on the rows is final.
		frappe.get_meta("Tools Management Item").fields.forEach((df) => {
			if (df.allow_on_submit && !CLOSED_DAY_ROW_FIELDS.includes(df.fieldname)) {
				grid.update_docfield_property(df.fieldname, "read_only", closed_day ? 1 : df.read_only || 0);
			}
		});
		grid.refresh();

		// Recovery rows come from Close Day only.
		const recovery_grid = frm.get_field("recoveries").grid;
		recovery_grid.cannot_add_rows = true;
		recovery_grid.cannot_delete_rows = true;
		recovery_grid.refresh();

		if (open || on_hold) {
			frm.add_custom_button(__("Record Returns"), () => record_returns(frm));
			frm.add_custom_button(__("Close Day"), () => close_day(frm)).addClass("btn-primary");
		}
		if (open) {
			frm.add_custom_button(__("Put on Hold"), () => hold_day(frm), __("Status"));
		}
		if (on_hold) {
			frm.add_custom_button(__("Resume"), () => run_status_action(frm, "resume"), __("Status"));
		}
		if (closed_day && frappe.model.can_cancel("Tools Management")) {
			frm.add_custom_button(__("Re-open"), () => reopen_day(frm), __("Status"));
		}

		if (frm.doc.loss_stock_entry) {
			frm.add_custom_button(
				__("Loss Stock Entry"),
				() => frappe.set_route("Form", "Stock Entry", frm.doc.loss_stock_entry),
				__("View")
			);
		}
		if (frm.doc.docstatus === 1) {
			frm.add_custom_button(
				__("Outstanding Tools"),
				() => frappe.set_route("query-report", "Outstanding Tools", { company: frm.doc.company }),
				__("View")
			);
		}
	},

	warehouse(frm) {
		(frm.doc.items || []).forEach((row) => set_tool_stock(frm, row.doctype, row.name));
	},

	items_add(frm, cdt, cdn) {
		if (frm.doc.supervisor) {
			frappe.model.set_value(cdt, cdn, "supervisor", frm.doc.supervisor);
		}
		get_dimension_fields(frm).forEach((fieldname) => {
			if (frm.doc[fieldname]) {
				frappe.model.set_value(cdt, cdn, fieldname, frm.doc[fieldname]);
			}
		});
	},
});

frappe.ui.form.on("Tools Management Recovery", {
	decision(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.decision === "Recover") {
			if (!row.amount_to_recover) frappe.model.set_value(cdt, cdn, "amount_to_recover", row.loss_value);
			if (!row.agreed_on) frappe.model.set_value(cdt, cdn, "agreed_on", frappe.datetime.get_today());
		}
		update_payment_plan(cdt, cdn);
	},
	amount_to_recover: (frm, cdt, cdn) => update_payment_plan(cdt, cdn),
	installments: (frm, cdt, cdn) => update_payment_plan(cdt, cdn),
	first_payroll_date: (frm, cdt, cdn) => update_payment_plan(cdt, cdn),
});

function update_payment_plan(cdt, cdn) {
	const row = locals[cdt][cdn];
	const n = Math.max(cint(row.installments), 1);
	const recover = row.decision === "Recover";
	frappe.model.set_value(cdt, cdn, "installment_amount", recover ? flt((row.amount_to_recover || 0) / n, 2) : 0);
	frappe.model.set_value(
		cdt,
		cdn,
		"last_payroll_date",
		recover && row.first_payroll_date ? frappe.datetime.add_months(row.first_payroll_date, n - 1) : null
	);
}

frappe.ui.form.on("Tools Management Item", {
	item_code(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		frappe.model.set_value(cdt, cdn, "serial_no", null);
		if (row.item_code) {
			frappe.db.get_value("Item", row.item_code, ["stock_uom", "has_serial_no"]).then(({ message }) => {
				frappe.model.set_value(cdt, cdn, "stock_uom", message.stock_uom);
				frappe.model.set_value(cdt, cdn, "uom", message.stock_uom);
				frappe.model.set_value(cdt, cdn, "has_serial_no", message.has_serial_no);
				// A serialised tool goes out one per row.
				if (message.has_serial_no) frappe.model.set_value(cdt, cdn, "qty_issued", 1);
			});
		}
		set_tool_stock(frm, cdt, cdn);
	},

	uom(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.item_code || !row.uom) return;
		if (row.uom === row.stock_uom) {
			frappe.model.set_value(cdt, cdn, "conversion_factor", 1);
			return;
		}
		frappe
			.call(`${TOOLS_MANAGEMENT_METHOD}.get_uom_conversion`, { item_code: row.item_code, uom: row.uom })
			.then(({ message }) => {
				if (!message) {
					frappe.msgprint(
						__("{0} has no conversion from {1} to its stock UOM {2}.", [row.item_code, row.uom, row.stock_uom])
					);
					frappe.model.set_value(cdt, cdn, "uom", row.stock_uom);
					return;
				}
				frappe.model.set_value(cdt, cdn, "conversion_factor", message);
			});
	},

	conversion_factor(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		frappe.model.set_value(cdt, cdn, "stock_qty", (row.qty_issued || 0) * (row.conversion_factor || 1));
	},

	qty_issued(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		frappe.model.set_value(cdt, cdn, "stock_qty", (row.qty_issued || 0) * (row.conversion_factor || 1));
	},

	recipient_type(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.recipient_type === "Employee") {
			["contact", "borrower_name", "borrower_id_number", "borrower_phone"].forEach((f) =>
				frappe.model.set_value(cdt, cdn, f, null)
			);
			frappe.model.set_value(cdt, cdn, "charge_borrower", 0);
		} else {
			frappe.model.set_value(cdt, cdn, "employee", null);
			frappe.model.set_value(cdt, cdn, "deduct_from_salary", 0);
		}
	},
});

const BIOMETRIC_APPROVAL_HELP = [
	["Each Employee", "Every employee scans on the reader for their own tools. Their row is verified by their own scan."],
	["Supervisor", "The supervisor on each row scans to sign for the tools on that row. Workers do not scan."],
	["Not Applicable", "No scan is needed. Tools count as issued when the form is submitted, or when a row is added later."],
];

function add_biometric_help(frm) {
	const field = frm.fields_dict.biometric_approval;
	if (!field || field.$wrapper.find(".biometric-approval-help").length) return;

	$(`<a class="biometric-approval-help small text-muted" style="margin-left: var(--margin-sm); cursor: pointer;">
			${__("What do these mean?")}
		</a>`)
		.appendTo(field.$wrapper.find(".control-label"))
		.on("click", (e) => {
			e.preventDefault();
			show_biometric_help(frm);
		});
}

function show_biometric_help(frm) {
	const options = BIOMETRIC_APPROVAL_HELP.map(([option, text]) => {
		const current = option === frm.doc.biometric_approval;
		return `<div class="${current ? "text-primary" : ""}" style="margin-bottom: var(--margin-md);">
			<div class="bold">${__(option)}${current ? ` <span class="small">(${__("selected")})</span>` : ""}</div>
			<div class="text-muted">${__(text)}</div>
		</div>`;
	}).join("");

	frappe.msgprint({
		title: __("Biometric Approval"),
		indicator: "blue",
		message: `${options}
			<hr>
			<p class="small text-muted">
				${__("Visitors and temporary workers cannot scan, so their row's supervisor always signs for them.")}
			</p>
			<p class="small text-muted">
				${__("A scan counts if it is made within the verification window set in Biometric Setting.")}
			</p>
			<p class="small text-muted">${__("Changing the method on a draft clears any scans already taken.")}</p>`,
	});
}

// Accounting dimensions: every Link field in the header's Accounting Dimensions
// section (Cost Center, Project and any custom dimension ERPNext added).
function get_dimension_fields(frm) {
	const fields = [];
	let inside = false;
	for (const df of frm.meta.fields) {
		if (df.fieldtype === "Section Break") {
			inside = df.fieldname === "accounting_dimensions_section";
			continue;
		}
		if (inside && df.fieldtype === "Link") fields.push(df.fieldname);
	}
	return fields;
}

let header_dimensions_watched = false;

function watch_header_dimensions(frm) {
	if (header_dimensions_watched) return;
	header_dimensions_watched = true;

	get_dimension_fields(frm).forEach((fieldname) => {
		frappe.ui.form.on("Tools Management", fieldname, (frm) => {
			// Rows already handed out keep the dimensions they were issued under.
			(frm.doc.items || [])
				.filter((row) => !row.issued_at)
				.forEach((row) => frappe.model.set_value(row.doctype, row.name, fieldname, frm.doc[fieldname]));
		});
	});
}

function show_verification_summary(frm) {
	const pending = (frm.doc.items || []).filter((row) => row.bio_status !== "Verified");
	if (!pending.length) {
		frm.dashboard.set_headline_alert(__("All tools verified by biometric scan. Ready to submit."), "green");
		return;
	}
	const who = {
		"Each Employee": __("each employee scans for their own tools"),
		Supervisor: __("each row's supervisor scans"),
	}[frm.doc.biometric_approval];
	frm.dashboard.set_headline_alert(
		__("{0} of {1} rows waiting for a biometric scan ({2}; the supervisor scans for visitors and temporary workers). Rows verify on their own as scans arrive.", [
			pending.length,
			frm.doc.items.length,
			who,
		]),
		"orange"
	);
}

function set_tool_stock(frm, cdt, cdn) {
	const row = locals[cdt][cdn];
	// Only rows still being entered: new rows on a draft or on the submitted day's form.
	if (!row.item_code || !frm.doc.warehouse || row.issued_at || frm.doc.docstatus === 2) {
		return;
	}

	frappe
		.call(`${TOOLS_MANAGEMENT_METHOD}.get_tool_stock`, {
			item_code: row.item_code,
			warehouse: frm.doc.warehouse,
			tools_management: frm.is_new() ? null : frm.doc.name,
		})
		.then((r) => {
			if (!r.message) return;
			frappe.model.set_value(cdt, cdn, "actual_qty", r.message.actual_qty);
			frappe.model.set_value(cdt, cdn, "available_qty", r.message.available_qty);
		});
}

// Record Returns: one dialog for the store counter. Search for the person (or
// tool) handing items back, enter what came back good, damaged or lost, and the
// amounts are added to the matching rows.
function record_returns(frm) {
	const entries = (frm.doc.items || [])
		.filter((row) => row.issued_at && remaining(row) > 0)
		.map((row) => ({
			row_name: row.name,
			holder: row.recipient_name || row.employee_name || row.borrower_name || "",
			holder_type: row.recipient_type,
			employee: row.employee || "",
			id_number: row.borrower_id_number || "",
			tool: row.item_name || row.item_code,
			item_code: row.item_code,
			serial_no: row.serial_no || "",
			uom: row.uom,
			outstanding: remaining(row),
			qty_returned: 0,
			qty_damaged: 0,
			qty_lost: 0,
		}));
	if (!entries.length) {
		frappe.msgprint(__("Every tool is already accounted for."));
		return;
	}

	const dialog = new frappe.ui.Dialog({
		title: __("Record Returns"),
		size: "extra-large",
		fields: [
			{
				fieldname: "search",
				fieldtype: "Data",
				label: __("Search"),
				placeholder: __("Employee, borrower name, ID number, tool or serial"),
			},
			{ fieldtype: "Column Break" },
			{
				fieldname: "fill_returned",
				fieldtype: "Button",
				label: __("Mark Shown as Returned Good"),
				click: () => {
					shown().forEach((entry) => {
						entry.qty_returned = entry.outstanding;
						entry.qty_damaged = entry.qty_lost = 0;
					});
					refresh_table();
				},
			},
			{ fieldtype: "Section Break" },
			{
				fieldname: "returns",
				fieldtype: "Table",
				label: __("Tools Out"),
				cannot_add_rows: true,
				cannot_delete_rows: true,
				in_place_edit: true,
				data: entries,
				fields: [
					{ fieldname: "row_name", fieldtype: "Data", hidden: 1 },
					{ fieldname: "holder", fieldtype: "Data", label: __("Holder"), in_list_view: 1, read_only: 1, columns: 2 },
					{ fieldname: "tool", fieldtype: "Data", label: __("Tool"), in_list_view: 1, read_only: 1, columns: 2 },
					{ fieldname: "serial_no", fieldtype: "Data", label: __("Serial No"), in_list_view: 1, read_only: 1, columns: 1 },
					{ fieldname: "outstanding", fieldtype: "Float", label: __("Out"), in_list_view: 1, read_only: 1, columns: 1 },
					{ fieldname: "qty_returned", fieldtype: "Float", label: __("Returned Good"), in_list_view: 1, columns: 1 },
					{ fieldname: "qty_damaged", fieldtype: "Float", label: __("Damaged"), in_list_view: 1, columns: 1 },
					{ fieldname: "qty_lost", fieldtype: "Float", label: __("Lost"), in_list_view: 1, columns: 1 },
				],
			},
		],
		primary_action_label: __("Record Returns"),
		primary_action() {
			apply_returns(frm, dialog, entries);
		},
	});

	const table = dialog.fields_dict.returns;
	let term = "";
	const matches = (entry) =>
		!term ||
		[entry.holder, entry.employee, entry.id_number, entry.tool, entry.item_code, entry.serial_no, entry.holder_type]
			.join(" ")
			.toLowerCase()
			.includes(term);
	const shown = () => entries.filter(matches);
	const refresh_table = () => {
		// Filtering swaps which entries the grid shows; edits live on the entry objects.
		table.df.data = shown();
		table.grid.refresh();
	};

	dialog.fields_dict.search.$input.on(
		"input",
		frappe.utils.debounce(() => {
			term = (dialog.get_value("search") || "").trim().toLowerCase();
			refresh_table();
		}, 200)
	);
	dialog.show();
	dialog.fields_dict.search.$input.focus();
}

function apply_returns(frm, dialog, entries) {
	const entered = entries.filter((e) => flt(e.qty_returned) || flt(e.qty_damaged) || flt(e.qty_lost));
	if (!entered.length) {
		frappe.msgprint(__("Enter at least one returned, damaged or lost quantity."));
		return;
	}

	const problems = [];
	entered.forEach((e) => {
		const qtys = [e.qty_returned, e.qty_damaged, e.qty_lost].map(flt);
		if (qtys.some((q) => q < 0)) {
			problems.push(__("{0} ({1}): quantities cannot be negative.", [e.tool, e.holder]));
		} else if (qtys.reduce((a, b) => a + b, 0) > e.outstanding) {
			problems.push(__("{0} ({1}): only {2} {3} still out.", [e.tool, e.holder, e.outstanding, e.uom]));
		}
	});
	if (problems.length) {
		frappe.msgprint({ title: __("Check the Quantities"), message: problems.join("<br>"), indicator: "red" });
		return;
	}

	entered.forEach((e) => {
		const row = locals["Tools Management Item"][e.row_name];
		["qty_returned", "qty_damaged", "qty_lost"].forEach((field) => {
			if (flt(e[field])) {
				frappe.model.set_value(row.doctype, row.name, field, flt(row[field]) + flt(e[field]));
			}
		});
	});
	dialog.hide();
	frm.save("Update").then(() => {
		frappe.show_alert({ message: __("Returns recorded on {0} row(s)", [entered.length]), indicator: "green" });
	});
}

function close_day(frm) {
	const losses = (frm.doc.items || []).filter((row) => (row.qty_damaged || 0) + (row.qty_lost || 0) > 0);
	const message = losses.length
		? __("A Stock Entry will write off the damaged and lost tools on {0} row(s). The form is then locked until someone re-opens it.", [losses.length])
		: __("Every tool is back, so nothing is posted to stock. The form is then locked until someone re-opens it.");

	const dialog = new frappe.ui.Dialog({
		title: __("Close Day"),
		fields: [
			{ fieldtype: "HTML", options: `<p>${message}</p>` },
			{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason for Closing (optional)") },
		],
		primary_action_label: __("Close Day"),
		primary_action({ reason }) {
			dialog.hide();
			run_status_action(frm, "close_day", { reason });
		},
	});
	dialog.show();
}

function hold_day(frm) {
	frappe.prompt(
		{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason for Hold"), reqd: 1 },
		({ reason }) => run_status_action(frm, "hold", { reason }),
		__("Put on Hold"),
		__("Put on Hold")
	);
}

function reopen_day(frm) {
	const message = frm.doc.loss_stock_entry
		? __("Re-open the day? Loss Stock Entry {0} will be cancelled and salary recoveries still pending with HR cleared. They are made again when the day is closed.", [frm.doc.loss_stock_entry])
		: __("Re-open the day so tools can be issued and returned again?");
	frappe.confirm(message, () => run_status_action(frm, "reopen"));
}

// Saves pending edits first, then runs the server action and reloads.
function run_status_action(frm, method, args) {
	const run = () => frm.call(method, args).then(() => frm.reload_doc());
	frm.is_dirty() ? frm.save("Update").then(run) : run();
}

function show_status_banner(frm) {
	if (frm.doc.docstatus !== 1) return;
	const banner = {
		"On Hold": [__("On hold"), frm.doc.hold_reason, frm.doc.held_at, "orange"],
		Closed: [__("Closed"), frm.doc.close_reason, frm.doc.closed_at, "blue"],
	}[frm.doc.status];
	if (!banner) return;

	const [label, reason, at, color] = banner;
	const lines = [];
	if (reason) {
		const when = at ? ` <span class="text-muted">(${frappe.datetime.str_to_user(at)})</span>` : "";
		lines.push(`<b>${label}</b>${when}: ${frappe.utils.escape_html(reason)}`);
	}
	const pending = (frm.doc.recoveries || []).filter((d) => d.status === "Pending HR").length;
	if (pending) {
		lines.push(__("Salary recovery pending HR for {0} employee(s). See the Salary Recovery tab.", [pending]));
	}
	if (lines.length) {
		frm.dashboard.set_headline_alert(lines.join("<br>"), pending ? "orange" : color);
	}
}

function add_recovery_buttons(frm) {
	const can_decide = frm.doc.status === "Closed" && frm.perm[1] && frm.perm[1].write;
	if (!can_decide || !(frm.doc.recoveries || []).length) return;

	const group = __("Salary Recovery");
	if (frm.doc.recoveries.some((d) => d.status === "Pending HR")) {
		frm.add_custom_button(
			__("Apply HR Decisions"),
			() => {
				const ready = frm.doc.recoveries.filter((d) => d.status === "Pending HR" && d.decision);
				if (!ready.length) {
					frappe.msgprint(__("Choose Recover or Waive on a pending recovery first (open the row on the Salary Recovery tab)."));
					return;
				}
				const lines = ready
					.map((d) =>
						d.decision === "Recover"
							? __("{0}: recover {1} in {2} installment(s) from {3}", [
									d.employee_name,
									format_currency(d.amount_to_recover),
									d.installments || 1,
									d.first_payroll_date ? frappe.datetime.str_to_user(d.first_payroll_date) : "?",
							  ])
							: __("{0}: waive", [d.employee_name])
					)
					.join("<br>");
				frappe.confirm(
					__("Apply these decisions? Recoveries create the salary deductions now.") + "<br><br>" + lines,
					() => run_status_action(frm, "apply_recovery_decisions")
				);
			},
			group
		);
	}

	const decided = frm.doc.recoveries.filter((d) => d.status !== "Pending HR");
	if (decided.length) {
		frm.add_custom_button(
			__("Cancel HR Decision"),
			() => {
				frappe.prompt(
					{
						fieldname: "employee",
						fieldtype: "Select",
						label: __("Employee"),
						reqd: 1,
						options: decided.map((d) => ({ value: d.employee, label: `${d.employee_name} (${__(d.status)})` })),
					},
					({ employee }) => run_status_action(frm, "cancel_recovery_decision", { employee }),
					__("Cancel HR Decision"),
					__("Cancel Decision")
				);
			},
			group
		);
	}
}

function remaining(row) {
	return (row.qty_issued || 0) - (row.qty_returned || 0) - (row.qty_damaged || 0) - (row.qty_lost || 0);
}

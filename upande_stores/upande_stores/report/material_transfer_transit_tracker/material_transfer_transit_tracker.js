const TRANSIT_STATUS_COLOURS = {
	"Not Received": "red",
	"Partially Received": "orange",
	"Fully Received": "green",
	"Closed – Sold/Issued from Transit": "green",
	"Over Received": "blue",
};

function transit_status_colour(status) {
	const base = (status || "").replace(" (Draft Receipt Pending)", "");
	return TRANSIT_STATUS_COLOURS[base];
}

function show_transit_receipts(ste_detail, link_type) {
	frappe.call({
		method: "upande_stores.upande_stores.report.material_transfer_transit_tracker.material_transfer_transit_tracker.get_receipts",
		args: { ste_detail: ste_detail, link_type: link_type },
		callback: function (r) {
			const esc = frappe.utils.escape_html;
			const rows = r.message || [];
			let body;
			if (!rows.length) {
				body = `<p class="text-muted">${esc(__("No receipts found."))}</p>`;
			} else {
				const lines = rows
					.map((d) => {
						const url = `/app/${frappe.router.slug(d.voucher_type)}/${encodeURIComponent(d.entry)}`;
						return `<tr>
							<td><a href="${url}" target="_blank">${esc(d.entry)}</a></td>
							<td>${esc(d.voucher_type || "")}</td>
							<td>${esc(frappe.datetime.str_to_user(d.posting_date) || "")}</td>
							<td>${esc(__(d.state || ""))}</td>
							<td>${esc(__(d.kind || ""))}</td>
							<td class="text-right">${esc(String(d.qty))}</td>
							<td>${esc(d.t_warehouse || "")}</td>
							<td>${esc(d.owner || "")}</td>
						</tr>`;
					})
					.join("");
				body = `<table class="table table-bordered table-sm">
					<thead><tr>
						<th>${esc(__("Entry"))}</th><th>${esc(__("Type"))}</th><th>${esc(__("Date"))}</th>
						<th>${esc(__("State"))}</th><th>${esc(__("Kind"))}</th><th>${esc(__("Qty (Stock UOM)"))}</th>
						<th>${esc(__("Target Warehouse"))}</th><th>${esc(__("User"))}</th>
					</tr></thead>
					<tbody>${lines}</tbody>
				</table>`;
			}
			const dialog = new frappe.ui.Dialog({ title: __("Receipts"), size: "large" });
			dialog.$body.html(body);
			dialog.show();
		},
	});
}

frappe.query_reports["Material Transfer Transit Tracker"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -90),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "link_type",
			label: __("Link Type"),
			fieldtype: "Select",
			options: ["", "Linked", "Matched (no link)"],
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "MultiSelectList",
			get_data: function (txt) {
				return [
					"Not Received",
					"Partially Received",
					"Fully Received",
					"Over Received",
					"Closed – Sold/Issued from Transit",
				]
					.filter((s) => !txt || s.toLowerCase().includes(txt.toLowerCase()))
					.map((s) => ({ value: s, description: "" }));
			},
		},
		{
			fieldname: "ageing",
			label: __("Ageing"),
			fieldtype: "Select",
			options: ["", "0-2", "3-7", "8-14", "15+"],
		},
		{ fieldname: "source_warehouse", label: __("Source Warehouse"), fieldtype: "Link", options: "Warehouse" },
		{ fieldname: "transit_warehouse", label: __("Transit Warehouse"), fieldtype: "Link", options: "Warehouse" },
		{ fieldname: "vehicle", label: __("Vehicle Registration"), fieldtype: "Link", options: "Vehicle" },
		{ fieldname: "target_warehouse", label: __("Target Warehouse"), fieldtype: "Link", options: "Warehouse" },
		{ fieldname: "item_code", label: __("Item Code"), fieldtype: "Link", options: "Item" },
		{ fieldname: "item_group", label: __("Item Group"), fieldtype: "Link", options: "Item Group" },
		{ fieldname: "farm", label: __("Farm"), fieldtype: "Link", options: "Farm" },
		{ fieldname: "business_unit", label: __("Business Unit"), fieldtype: "Link", options: "Business Unit" },
		{ fieldname: "outstanding_only", label: __("Outstanding Only"), fieldtype: "Check", default: 0 },
	],

	onload: function (report) {
		$(report.page.wrapper)
			.off("click.transit_receipts")
			.on("click.transit_receipts", ".transit-view-receipts", function (e) {
				e.preventDefault();
				show_transit_receipts($(this).attr("data-ste-detail"), $(this).attr("data-link-type"));
			});
	},

	formatter: function (value, row, column, data, default_formatter) {
		if (column.fieldname === "receipt_count" && data && data.ste_detail) {
			const esc = frappe.utils.escape_html;
			return `<a href="#" class="transit-view-receipts" data-ste-detail="${esc(data.ste_detail)}" data-link-type="${esc(data.link_type || "")}">${esc(__("View"))} (${esc(String(data.receipt_count || 0))})</a>`;
		}
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "status" && data) {
			const colour = transit_status_colour(data.status);
			if (colour) {
				value = `<span style="color: var(--${colour}-600, ${colour}); font-weight: 600;">${value}</span>`;
			}
		}
		return value;
	},
};

"""Tools Management: daily custody record for returnable hand tools.

One Tools Management per warehouse per day. Submitting hands out the morning's tools; no
stock moves. Tools for late arrivals are added to the submitted form, and returns,
damage and losses are entered against each row, each row recording when it was
issued and returned. Close Day needs every tool accounted for (returned + damaged
+ lost == issued). Damaged and lost tools then go out of stock through one Material Issue Stock Entry and, where asked, sent
to HR on the Salary Recovery tab for the responsible employee.

Tools can go to employees or to visitors / temporary workers, either picked from
an existing Contact (one with an ID / Passport No.) or typed in on the row. Every
row names who holds the tools. Losses on an employee's row can be sent to HR for
recovery from salary (Salary Recovery tab); on a visitor's or temporary worker's row they can be recorded as a charge
to collect, which can be marked paid even after the day is closed.

Each Tools Management record sets its Biometric Approval, chosen by the user: Each
Employee scans for their own row, or the row's Supervisor scans, or Not Applicable.
Visitors and temporary workers cannot scan, so the supervisor always signs for
them.

Rows carry a UOM and conversion factor. Availability is checked in the stock UOM,
and the loss Stock Entry gets the same UOM so ERPNext's UOM checks pass.

Serialised tools (Item "Has Serial No") are issued one per row with their ERPNext
Serial No, which must be in the warehouse and not out on another row. The loss
Stock Entry writes off that exact serial.

A submitted day can be put On Hold (no new tools issued, returns still recorded)
and resumed, and a Closed day can be re-opened, which cancels its loss Stock
Entry and clears salary recoveries HR has not yet decided.

Salary recovery: Close Day adds one row per employee to the Salary Recovery tab,
Pending HR. Nothing reaches payroll until HR, after agreeing with the employee,
records Recover (amount, monthly installments, signed agreement) or Waive and
applies the decision. Recover creates one Additional Salary per installment,
each a one-off in its own payroll month: HRMS allows only one recurring
Additional Salary per employee and component at a time, and an employee can
have several plans running. Hold and Close take a reason, shown on the form.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder.functions import Coalesce, Sum
from frappe.utils import add_months, add_to_date, cint, cstr, flt, get_datetime, getdate, now_datetime, nowdate

APPROVAL_NONE = "Not Applicable"
APPROVAL_EMPLOYEE = "Each Employee"
APPROVAL_SUPERVISOR = "Supervisor"

STATUS_ON_HOLD = "On Hold"
STATUS_CLOSED = "Closed"
# Records whose tools can no longer be issued or scanned.
STOPPED_STATUSES = (STATUS_ON_HOLD, STATUS_CLOSED)

QTY_FIELDS = ("qty_returned", "qty_damaged", "qty_lost")
# A verified row is reset if any of these change: the scan vouched for them.
VERIFIED_FIELDS = (
	"recipient_type",
	"employee",
	"contact",
	"borrower_name",
	"supervisor",
	"item_code",
	"serial_no",
	"qty_issued",
)
DEFAULT_VERIFY_WINDOW_MINUTES = 1
# The only fields that can change on a closed day.
CHARGE_PAYMENT_FIELDS = ("charge_paid", "charge_receipt")
RECOVERY_PENDING = "Pending HR"
RECOVER = "Recover"
WAIVE = "Waive"
# HR can still add remarks to a decided recovery.
RECOVERY_NOTE_FIELDS = ("hr_remarks",)


class ToolsManagement(Document):
	"""One Tools Management per warehouse per day.

	Rows are the day's custody register: tools issued in the morning are on it at
	submit, and late arrivals are added to the submitted form during the day. A row
	counts as issued once it has an Issued At time: at submit for the first batch,
	on save for rows added later, or, with biometric verification, at the scan.
	Returns are entered against issued rows, and Close Day ends the day.
	"""

	def onload(self):
		if self.docstatus == 0:
			self.set_stock_quantities()

	def before_validate(self):
		if not self.warehouse:
			self.warehouse = get_default_tool_warehouse()

	def validate(self):
		self.validate_one_per_warehouse_day()
		self.prepare_rows(self.items)
		if self.docstatus == 0:
			self.set_biometric_requirement()
		self.validate_supervisors(self.items)
		self.validate_return_qty()
		self.validate_whole_numbers()
		if self.docstatus == 0:
			self.set_stock_quantities()
			self.reset_changed_verifications()
			self.verify_from_recent_scans()
		self.validate_available_qty(self.items)
		self.set_biometric_status()
		self.set_status()

	def before_submit(self):
		self.validate_biometric_verified()
		now = now_datetime()
		for d in self.items:
			d.issued_at = d.verified_at or now
		self.set_status()

	def before_update_after_submit(self):
		before = self.get_doc_before_save()
		# Status only moves through Close Day, Hold, Resume and Re-open.
		if not self.flags.status_action:
			self.status = before.status
			if before.status == STATUS_CLOSED:
				if self.only_post_close_fields_changed(before):
					self.validate_recoveries(before)
					return
				frappe.throw(
					_("Tools Management {0} is closed. Re-open it to make changes.").format(self.name),
					title=_("Closed"),
				)

		before_rows = {d.name: d for d in before.items}
		new_rows = [d for d in self.items if d.name not in before_rows]
		current = {d.name for d in self.items}
		removed = [d for name, d in before_rows.items() if name not in current]
		if issued_removed := [str(d.idx) for d in removed if d.issued_at]:
			frappe.throw(
				_("Row(s) {0} were already issued and cannot be removed. Record them as returned, damaged or lost instead.").format(
					", ".join(issued_removed)
				)
			)

		if new_rows and self.status == STATUS_ON_HOLD:
			frappe.throw(
				_("Tools Management {0} is on hold, so no tools can be issued. Resume it first.").format(self.name),
				title=_("On Hold"),
			)

		self.prepare_rows(new_rows)
		self.validate_supervisors(new_rows)
		self.validate_available_qty(new_rows, after_submit=True)
		if self.status not in STOPPED_STATUSES:
			self.verify_from_recent_scans()
			self.issue_ready_rows(new_rows)
		self.validate_return_qty()
		self.validate_whole_numbers()
		self.set_returned_at()
		self.set_biometric_status()
		self.set_status()

	def on_update_after_submit(self):
		# Action flags allow one save only; a later save of the same object is checked normally.
		self.flags.status_action = self.flags.new_status = self.flags.recovery_action = None

	def before_cancel(self):
		self.check_no_recovery_decided()
		self.ignore_linked_doctypes = ("Stock Entry", "Additional Salary")

	def on_cancel(self):
		self.cancel_loss_entries()
		self.db_set("status", "Cancelled")

	@frappe.whitelist()
	def close_day(self, reason: str | None = None):
		"""Close the day's register: every issued tool must be accounted for."""
		self.check_permission("submit")
		if self.docstatus != 1 or self.status == STATUS_CLOSED:
			frappe.throw(_("Only a submitted day that is still open can be closed."))

		problems = []
		for d in self.items:
			label = f"{d.item_name or d.item_code} ({d.recipient_name or _('unassigned')})"
			if not d.issued_at:
				problems.append(
					_("Row {0} {1}: never issued (waiting for a scan). Remove the row or get it scanned.").format(d.idx, label)
				)
			elif accounted_qty(d) < flt(d.qty_issued):
				problems.append(
					_("Row {0} {1}: {2} not yet returned. Enter them as returned, damaged or lost.").format(
						d.idx, label, flt(d.qty_issued) - accounted_qty(d)
					)
				)
		if problems:
			frappe.throw("<br>".join(problems), title=_("Tools Still Out"))

		self.set_status_action(STATUS_CLOSED)
		self.closed_at = now_datetime()
		self.close_reason = (reason or "").strip() or None
		self.save()
		self.close()
		self.add_status_comment(_("Closed"), self.close_reason)

	@frappe.whitelist()
	def reopen(self):
		"""Undo Close Day: cancel the loss Stock Entry and clear salary recoveries HR has not decided."""
		# Re-opening reverses stock postings, so it needs cancel rights.
		self.check_permission("cancel")
		if self.docstatus != 1 or self.status != STATUS_CLOSED:
			frappe.throw(_("Only a closed day can be re-opened."))

		self.check_no_recovery_decided()
		self.recoveries = []
		self.salary_recovery_applicable = 0
		self.cancel_loss_entries()
		self.set_status_action()
		self.loss_stock_entry = None
		self.closed_at = None
		for d in self.items:
			d.loss_value = None
		self.save()
		self.add_status_comment(_("Re-opened"))

	@frappe.whitelist()
	def hold(self, reason: str):
		"""Stop issuing on this day. Returns can still be recorded."""
		self.check_permission("write")
		if self.docstatus != 1 or self.status in STOPPED_STATUSES:
			frappe.throw(_("Only a submitted day that is still open can be put on hold."))
		reason = (reason or "").strip()
		if not reason:
			frappe.throw(_("Give a reason for putting the day on hold."))

		self.set_status_action(STATUS_ON_HOLD)
		self.hold_reason = reason
		self.held_at = now_datetime()
		self.save()
		self.add_status_comment(_("Put on hold"), reason)

	@frappe.whitelist()
	def resume(self):
		self.check_permission("write")
		if self.docstatus != 1 or self.status != STATUS_ON_HOLD:
			frappe.throw(_("Only a day that is on hold can be resumed."))

		self.set_status_action()
		self.save()
		self.add_status_comment(_("Resumed"))

	def only_post_close_fields_changed(self, before):
		"""A closed day still takes borrower payments and HR's salary recovery work."""
		if [d.name for d in self.items] != [d.name for d in before.items]:
			return False
		if sorted(d.name for d in self.recoveries) != sorted(d.name for d in before.recoveries):
			return False
		for doc, old in [(self, before), *zip(self.items, before.items)]:
			for df in doc.meta.fields:
				if (
					df.allow_on_submit
					and df.fieldname not in CHARGE_PAYMENT_FIELDS
					and df.fieldtype not in frappe.model.table_fields
					and not same_value(df, doc.get(df.fieldname), old.get(df.fieldname))
				):
					return False
		return True

	def set_status_action(self, new_status=None):
		"""Let the next save change the status: to new_status, or recomputed if None."""
		self.flags.status_action = True
		self.flags.new_status = new_status

	def add_status_comment(self, action, reason=None):
		self.add_comment("Info", f"{action}: {reason}" if reason else action)

	# ── rows ─────────────────────────────────────────────────────────────────

	def validate_one_per_warehouse_day(self):
		existing = frappe.db.get_value(
			"Tools Management",
			{
				"warehouse": self.warehouse,
				"posting_date": self.posting_date,
				"docstatus": ("<", 2),
				"name": ("!=", self.name or ""),
			},
			"name",
		)
		if existing:
			frappe.throw(
				_("{0} already has a Tools Management record for {1}: {2}. Add the tools to it instead.").format(
					frappe.bold(self.warehouse),
					frappe.format(self.posting_date, "Date"),
					frappe.utils.get_link_to_form("Tools Management", existing),
				),
				title=_("One Record per Warehouse per Day"),
			)

	def prepare_rows(self, rows):
		"""Defaults and checks for rows that can still be edited."""
		for d in rows:
			if not d.supervisor and self.supervisor:
				d.supervisor = self.supervisor
				d.supervisor_name = self.supervisor_name
		self.set_row_dimensions(rows)
		self.validate_tool_items(rows)
		self.validate_recipients(rows)
		self.set_uom(rows)
		for d in rows:
			if flt(d.qty_issued) <= 0:
				frappe.throw(_("Row {0}: Qty Issued must be greater than zero.").format(d.idx))
		self.validate_serial_nos(rows)

	def validate_serial_nos(self, rows):
		"""A serialised tool goes out one per row, with a serial that is in the store."""
		for d in rows:
			d.has_serial_no = cint(frappe.get_cached_value("Item", d.item_code, "has_serial_no"))
			if not d.has_serial_no:
				d.serial_no = None
				continue
			if not d.serial_no:
				frappe.throw(
					_("Row {0}: {1} has serial numbers. Pick the Serial No of the tool being issued.").format(
						d.idx, frappe.bold(d.item_code)
					),
					title=_("Serial No Required"),
				)
			if flt(d.stock_qty) != 1:
				frappe.throw(
					_("Row {0}: {1} has serial numbers, so each row issues one tool. Set Qty Issued to 1 {2} and add a row per serial.").format(
						d.idx, frappe.bold(d.item_code), d.stock_uom
					),
					title=_("One Serial per Row"),
				)

			serial = frappe.db.get_value(
				"Serial No", d.serial_no, ["item_code", "warehouse", "status"], as_dict=True
			)
			if not serial or serial.item_code != d.item_code:
				frappe.throw(
					_("Row {0}: Serial No {1} is not a {2}.").format(
						d.idx, frappe.bold(d.serial_no), frappe.bold(d.item_code)
					)
				)
			if serial.status != "Active" or serial.warehouse != self.warehouse:
				frappe.throw(
					_("Row {0}: Serial No {1} is not in stock in {2}.").format(
						d.idx, frappe.bold(d.serial_no), frappe.bold(self.warehouse)
					)
				)

			# Out on this form: another row with the same serial not yet returned.
			for other in self.items:
				if other is not d and other.serial_no == d.serial_no and is_out(other):
					frappe.throw(
						_("Row {0}: Serial No {1} is already out on row {2}.").format(
							d.idx, frappe.bold(d.serial_no), other.idx
						),
						title=_("Serial No Already Issued"),
					)

		serials = [d.serial_no for d in rows if d.serial_no]
		if not serials:
			return
		ti = frappe.qb.DocType("Tools Management")
		tii = frappe.qb.DocType("Tools Management Item")
		out = (
			frappe.qb.from_(tii)
			.join(ti)
			.on(ti.name == tii.parent)
			.select(tii.serial_no, ti.name)
			.where(
				(ti.docstatus == 1)
				& (ti.status != STATUS_CLOSED)
				& (ti.name != (self.name or ""))
				& tii.serial_no.isin(serials)
				& (Coalesce(tii.qty_returned, 0) < tii.qty_issued)
			)
			.limit(1)
			.run(as_dict=True)
		)
		if out:
			frappe.throw(
				_("Serial No {0} is still out on {1}. Record its return there first.").format(
					frappe.bold(out[0].serial_no), frappe.utils.get_link_to_form("Tools Management", out[0].name)
				),
				title=_("Serial No Already Issued"),
			)

	def set_uom(self, rows):
		for d in rows:
			d.stock_uom = frappe.get_cached_value("Item", d.item_code, "stock_uom")
			d.uom = d.uom or d.stock_uom
			if d.uom == d.stock_uom:
				d.conversion_factor = 1
			else:
				d.conversion_factor = get_uom_conversion(d.item_code, d.uom)
				if not d.conversion_factor:
					frappe.throw(
						_("Row {0}: {1} has no conversion from {2} to its stock UOM {3}. Add it in the Item's UOMs table or use {3}.").format(
							d.idx, frappe.bold(d.item_code), frappe.bold(d.uom), frappe.bold(d.stock_uom)
						),
						title=_("Missing UOM Conversion"),
					)
			d.stock_qty = flt(d.qty_issued) * flt(d.conversion_factor)

	def validate_whole_numbers(self):
		"""ERPNext refuses fractions in a whole-number UOM; catch it here, not at Close Day."""
		uoms = {d.uom for d in self.items} | {d.stock_uom for d in self.items}
		whole = set(
			frappe.get_all("UOM", filters={"name": ("in", list(uoms - {None})), "must_be_whole_number": 1}, pluck="name")
		)
		for d in self.items:
			checks = [(d.uom, f, flt(d.get(f))) for f in ("qty_issued", *QTY_FIELDS)]
			checks += [
				(d.stock_uom, f, flt(d.get(f)) * flt(d.conversion_factor)) for f in ("qty_issued", "qty_damaged", "qty_lost")
			]
			for uom, fieldname, qty in checks:
				if uom in whole and qty and abs(qty - round(qty)) > 1e-9:
					frappe.throw(
						_("Row {0}: {1} is {2} {3}, but {3} must be a whole number.").format(
							d.idx, frappe.bold(d.meta.get_label(fieldname)), qty, uom
						)
						if uom == d.uom
						else _("Row {0}: {1} converts to {2} {3}, but {3} must be a whole number.").format(
							d.idx, frappe.bold(d.meta.get_label(fieldname)), qty, uom
						),
						title=_("Whole Number Required"),
					)

	def set_row_dimensions(self, rows):
		"""Rows default to the header's dimensions; each row can override them."""
		dimensions = [f for f in get_dimension_fieldnames() if frappe.get_meta("Tools Management Item").has_field(f)]
		for d in rows:
			for f in dimensions:
				if not d.get(f) and self.get(f):
					d.set(f, self.get(f))

		for label, cost_center in [(_("Accounting Dimensions"), self.cost_center)] + [
			(_("Row {0}").format(d.idx), d.cost_center) for d in rows
		]:
			if cost_center and frappe.get_cached_value("Cost Center", cost_center, "company") != self.company:
				frappe.throw(
					_("{0}: Cost Center {1} does not belong to {2}.").format(label, frappe.bold(cost_center), self.company)
				)

	def validate_tool_items(self, rows):
		if not rows:
			return
		allowed = get_returnable_item_groups()
		if not allowed:
			frappe.throw(
				_("Set the Returnable Tool Item Groups in Stock Settings before issuing tools."),
				title=_("Returnable Tools Not Configured"),
			)

		groups = dict(
			frappe.get_all(
				"Item",
				filters={"name": ("in", list({d.item_code for d in rows}))},
				fields=["name", "item_group"],
				as_list=True,
			)
		)
		for d in rows:
			if groups.get(d.item_code) not in allowed:
				frappe.throw(
					_("Row {0}: {1} is not a returnable tool. Its Item Group {2} is not in the Returnable Tool Item Groups in Stock Settings.").format(
						d.idx, frappe.bold(d.item_code), frappe.bold(groups.get(d.item_code))
					),
					title=_("Not a Returnable Tool"),
				)

	def validate_recipients(self, rows):
		for d in rows:
			if d.recipient_type == "Employee":
				if not d.employee:
					frappe.throw(
						_("Row {0}: Select the employee who is taking the tools.").format(d.idx),
						title=_("Tool Holder Required"),
					)
				d.contact = d.borrower_name = d.borrower_id_number = d.borrower_phone = None
				d.charge_borrower = 0
				d.recipient_name = d.employee_name or frappe.get_cached_value("Employee", d.employee, "employee_name")
				continue

			d.employee = d.employee_name = None
			d.deduct_from_salary = 0
			if d.contact:
				contact = frappe.db.get_value(
					"Contact", d.contact, ["full_name", "id_number", "mobile_no", "phone"], as_dict=True
				)
				if not contact.id_number:
					frappe.throw(
						_("Row {0}: Contact {1} has no ID / Passport No. Add it on the Contact first.").format(
							d.idx, frappe.bold(contact.full_name or d.contact)
						)
					)
				d.borrower_name = contact.full_name
				d.borrower_id_number = contact.id_number
				d.borrower_phone = contact.mobile_no or contact.phone
			if not d.borrower_name:
				frappe.throw(
					_("Row {0}: Pick the {1} from Contacts or type their name.").format(
						d.idx, _(d.recipient_type).lower()
					)
				)
			d.recipient_name = d.borrower_name

	def validate_return_qty(self):
		for d in self.items:
			accounted = accounted_qty(d)
			if accounted and not d.issued_at:
				frappe.throw(
					_("Row {0}: {1} has not been issued yet, so nothing can be returned against it.").format(
						d.idx, frappe.bold(d.item_code)
					)
				)
			if accounted > flt(d.qty_issued):
				frappe.throw(
					_("Row {0}: Returned + Damaged + Lost ({1}) cannot be more than the {2} issued of {3}.").format(
						d.idx, accounted, flt(d.qty_issued), frappe.bold(d.item_code)
					),
					title=_("Too Many Returned"),
				)
			if cint(d.deduct_from_salary) and (d.recipient_type != "Employee" or not d.employee):
				frappe.throw(
					_("Row {0}: Only an employee's salary can carry the loss of {1}. Set the Employee or untick Deduct Loss from Salary.").format(
						d.idx, frappe.bold(d.item_code)
					)
				)
			if cint(d.charge_borrower) and d.recipient_type == "Employee":
				frappe.throw(
					_("Row {0}: An employee's loss is recovered through Deduct Loss from Salary, not a borrower charge.").format(
						d.idx
					)
				)

	def set_returned_at(self):
		"""Returned At is when the row was fully accounted for; it can be corrected by hand."""
		now = now_datetime()
		for d in self.items:
			if not d.issued_at or accounted_qty(d) < flt(d.qty_issued):
				d.returned_at = None
				continue
			if not d.returned_at:
				d.returned_at = now
			if get_datetime(d.returned_at) < get_datetime(d.issued_at):
				frappe.throw(
					_("Row {0}: Returned At cannot be before Issued At ({1}).").format(
						d.idx, frappe.format(d.issued_at, "Datetime")
					)
				)

	def issue_ready_rows(self, new_rows):
		"""After submit, a row is issued on save, or once verified when scans are required."""
		now = now_datetime()
		new = {d.name for d in new_rows}
		for d in self.items:
			if d.issued_at:
				continue
			if self.requires_biometric:
				if d.bio_status == "Verified":
					d.issued_at = d.verified_at or now
			elif d.name in new:
				d.issued_at = now

	def set_stock_quantities(self):
		stock = get_tool_stock_map({d.item_code for d in self.items}, self.warehouse, self.name)
		for d in self.items:
			d.actual_qty, d.available_qty = stock.get(d.item_code, (0, 0))

	def validate_available_qty(self, rows, after_submit=False):
		if self.docstatus == 2 or not rows:
			return

		requested = {}  # in stock UOM
		for d in rows:
			requested[d.item_code] = requested.get(d.item_code, 0) + flt(d.qty_issued) * flt(d.conversion_factor or 1)

		# Other open Tools Management records are subtracted in get_tool_stock_map. After submit,
		# this form's own earlier rows are out too.
		own_out = {}
		if after_submit:
			checking = {id(d) for d in rows}
			for d in self.items:
				if id(d) not in checking:
					own_out[d.item_code] = own_out.get(d.item_code, 0) + (
						flt(d.qty_issued) - flt(d.qty_returned)
					) * flt(d.conversion_factor or 1)

		stock = get_tool_stock_map(requested, self.warehouse, self.name)
		short = []
		for item_code, qty in requested.items():
			available = stock.get(item_code, (0, 0))[1] - own_out.get(item_code, 0)
			if qty > available:
				short.append(
					_("{0}: issuing {1}, only {2} available (in {3})").format(
						frappe.bold(item_code), qty, available, frappe.get_cached_value("Item", item_code, "stock_uom")
					)
				)
			for d in rows:
				if d.item_code == item_code:
					d.available_qty = available
		if short:
			frappe.throw(
				_("Not enough tools in {0}:").format(frappe.bold(self.warehouse)) + "<br>" + "<br>".join(short),
				title=_("Insufficient Tools"),
			)

	def set_status(self):
		if self.docstatus == 0:
			self.status = "Draft"
		elif self.docstatus == 2:
			self.status = "Cancelled"
		elif self.flags.new_status:
			self.status = self.flags.new_status
		elif self.status in STOPPED_STATUSES and not self.flags.status_action:
			return
		elif self.items and all(d.issued_at and accounted_qty(d) >= flt(d.qty_issued) for d in self.items):
			self.status = "Returned"
		elif any(accounted_qty(d) for d in self.items):
			self.status = "Partially Returned"
		else:
			self.status = "Issued"

	# ── biometric verification ───────────────────────────────────────────────

	def set_biometric_requirement(self):
		self.requires_biometric = cint(self.biometric_approval not in (None, "", APPROVAL_NONE))
		if not self.requires_biometric:
			for d in self.items:
				clear_verification(d)
			return
		if not biometric_logs_available():
			frappe.throw(
				_("Biometric Approval {0} needs the Upande TA app (Biometric Logs). Set it to Not Applicable.").format(
					frappe.bold(self.biometric_approval)
				)
			)

	def validate_supervisors(self, rows):
		if not self.requires_biometric:
			return
		missing = [str(d.idx) for d in rows if self.supervisor_must_sign(d) and not d.supervisor]
		if missing:
			frappe.throw(
				_("Set the Supervisor on row(s) {0}, or a Default Supervisor. The supervisor scans for these rows: visitors and temporary workers cannot scan.").format(
					", ".join(missing)
				)
				if self.biometric_approval != APPROVAL_SUPERVISOR
				else _("Set the Supervisor on row(s) {0}, or a Default Supervisor. Their scan signs for the tools.").format(
					", ".join(missing)
				),
				title=_("Supervisor Required"),
			)

	def supervisor_must_sign(self, row):
		"""True when only the row's supervisor can verify it."""
		return (
			self.biometric_approval == APPROVAL_SUPERVISOR
			or row.recipient_type != "Employee"
			or not row.employee
		)

	def signers(self, row):
		"""Employees whose scan verifies this row."""
		if self.supervisor_must_sign(row):
			return {row.supervisor} - {None}
		return {row.employee}

	def reset_changed_verifications(self):
		if self.is_new():
			return
		doc_before = self.get_doc_before_save() or frappe._dict(items=[])
		approval_changed = doc_before.get("biometric_approval") != self.biometric_approval
		before = {d.name: d for d in doc_before.items}
		for d in self.items:
			if approval_changed:
				clear_verification(d)
				continue
			old = before.get(d.name)
			if d.bio_status == "Verified" and (not old or verified_fields_changed(d, old)):
				clear_verification(d)

	def verify_from_recent_scans(self):
		"""Accept scans made just before the save (within the verification window)."""
		if not self.requires_biometric or not biometric_logs_available():
			return

		pending = self.pending_rows()
		signers = set().union(*(self.signers(d) for d in pending)) if pending else set()
		cutoff = add_to_date(now_datetime(), minutes=-verify_window_minutes())
		for employee in signers:
			log = frappe.get_all(
				"Biometric Logs",
				filters={"employee": employee, "time": (">=", cutoff)},
				fields=["name", "employee", "time"],
				order_by="time desc",
				limit=1,
			)
			if log:
				self.apply_scan(log[0])

	def pending_rows(self):
		return [d for d in self.items if d.bio_status != "Verified"]

	def apply_scan(self, log):
		"""Verify every pending row this employee may sign. Returns rows verified."""
		verified = 0
		for d in self.pending_rows():
			if log.employee in self.signers(d):
				d.bio_status = "Verified"
				d.verified_by = log.employee
				d.verified_by_name = frappe.get_cached_value("Employee", log.employee, "employee_name")
				d.verified_at = now_datetime()
				d.biometric_log = log.name
				verified += 1
		return verified

	def set_biometric_status(self):
		if not self.requires_biometric:
			self.biometric_status = None
			return
		for d in self.items:
			if d.bio_status != "Verified":
				d.bio_status = "Pending"
		done = sum(d.bio_status == "Verified" for d in self.items)
		self.biometric_status = (
			"Verified" if done == len(self.items) else "Partially Verified" if done else "Pending"
		)

	def validate_biometric_verified(self):
		if not self.requires_biometric:
			return
		pending = self.pending_rows()
		if not pending:
			return

		lines = []
		for d in pending:
			who = ", ".join(
				frappe.get_cached_value("Employee", e, "employee_name") or e for e in self.signers(d)
			)
			lines.append(
				_("Row {0} ({1} for {2}): waiting for a scan by {3}").format(
					d.idx, d.item_name or d.item_code, d.recipient_name or _("unassigned"), who
				)
			)
		frappe.throw(
			_("Tools cannot be issued until every row is verified by biometric scan:") + "<br>" + "<br>".join(lines),
			title=_("Biometric Verification Pending"),
		)

	# ── closing ──────────────────────────────────────────────────────────────

	def close(self):
		loss_rows = [d for d in self.items if flt(d.qty_damaged) or flt(d.qty_lost)]
		if not loss_rows:
			return

		stock_entry, row_values = self.make_loss_stock_entry(loss_rows)
		self.db_set("loss_stock_entry", stock_entry.name)
		for d in loss_rows:
			d.db_set("loss_value", row_values.get(d.name))
		# HR decides on any salary recovery: amount, payment plan, signed agreement.
		self.make_recoveries(loss_rows, row_values)

	def make_loss_stock_entry(self, loss_rows):
		settings = get_tool_loss_settings(self.company)
		dimensions = get_dimension_fieldnames()

		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type = settings.stock_entry_type
		se.purpose = "Material Issue"
		se.company = self.company
		se.posting_date = nowdate()
		se.tools_management = self.name
		se.remarks = _("Tools damaged or lost on Tools Management {0}").format(self.name)
		for f in dimensions:
			if self.get(f) and se.meta.has_field(f):
				se.set(f, self.get(f))

		# One Stock Entry row per tool row and loss type, so the loss history can
		# tell damage from loss and trace each line back to its employee.
		pairs = []
		for d in loss_rows:
			for loss_type, qty in (("Damaged", d.qty_damaged), ("Lost", d.qty_lost)):
				if not flt(qty):
					continue
				row = se.append(
					"items",
					{
						"item_code": d.item_code,
						"qty": flt(qty),
						"uom": d.uom,
						"stock_uom": d.stock_uom,
						"conversion_factor": flt(d.conversion_factor) or 1,
						"transfer_qty": flt(qty) * (flt(d.conversion_factor) or 1),
						"s_warehouse": self.warehouse,
						"expense_account": settings.expense_account,
						"employee": d.employee,
						"tool_loss_type": loss_type,
						"tool_recipient_type": d.recipient_type,
						"tool_recipient": d.recipient_name,
						# Write off this exact tool, not whichever serial ERPNext would pick.
						**({"serial_no": d.serial_no, "use_serial_batch_fields": 1} if d.serial_no else {}),
						# The row's own dimensions, falling back to the header's.
						**{f: d.get(f) or self.get(f) for f in dimensions if d.get(f) or self.get(f)},
					},
				)
				pairs.append((d, row))

		se.flags.from_tools_management = True
		se.insert()
		se.submit()

		row_values = {}
		for d, row in pairs:
			row_values[d.name] = row_values.get(d.name, 0) + flt(row.amount or row.basic_amount)
		return se, row_values

	def cancel_loss_entries(self):
		# On Re-open this record stays submitted; drop its link first or ERPNext
		# refuses to cancel a Stock Entry that a submitted document points to.
		if self.docstatus == 1 and self.loss_stock_entry:
			frappe.db.set_value(self.doctype, self.name, "loss_stock_entry", None, update_modified=False)
		for name in frappe.get_all(
			"Stock Entry", filters={"tools_management": self.name, "docstatus": 1}, pluck="name"
		):
			se = frappe.get_doc("Stock Entry", name)
			se.flags.from_tools_management = True
			se.cancel()


	# ── salary recovery ──────────────────────────────────────────────────────

	def make_recoveries(self, loss_rows, row_values):
		"""Close Day: one Pending HR row per employee for rows marked Deduct Loss from Salary."""
		by_employee = {}
		for d in loss_rows:
			if cint(d.deduct_from_salary) and d.employee and flt(row_values.get(d.name)):
				by_employee.setdefault(d.employee, []).append(d)
		if not by_employee:
			return

		for employee, rows in by_employee.items():
			details = []
			for d in rows:
				parts = [
					_("{0} damaged").format(flt(d.qty_damaged)) if flt(d.qty_damaged) else None,
					_("{0} lost").format(flt(d.qty_lost)) if flt(d.qty_lost) else None,
				]
				serial = f" ({d.serial_no})" if d.serial_no else ""
				details.append(
					f"{d.item_name or d.item_code}{serial}: {', '.join(filter(None, parts))} {d.uom} = "
					f"{frappe.format(row_values.get(d.name), {'fieldtype': 'Currency'})}"
				)
			row = self.append(
				"recoveries",
				{
					"employee": employee,
					"employee_name": rows[0].employee_name,
					"loss_value": sum(flt(row_values.get(d.name)) for d in rows),
					"loss_details": "\n".join(details),
					"status": RECOVERY_PENDING,
					"installments": 1,
				},
			)
			row.db_insert()
		self.db_set("salary_recovery_applicable", 1)

	def check_no_recovery_decided(self):
		decided = [d.employee_name or d.employee for d in self.recoveries if d.status != RECOVERY_PENDING]
		if decided:
			frappe.throw(
				_("HR has already decided the salary recovery for {0}. HR must cancel that decision (Salary Recovery > Cancel HR Decision) first.").format(
					", ".join(frappe.bold(n) for n in decided)
				),
				title=_("Salary Recovery Decided"),
			)

	def validate_recoveries(self, before):
		old_rows = {d.name: d for d in before.recoveries}
		for d in self.recoveries:
			old = old_rows[d.name]
			if old.status != RECOVERY_PENDING and not self.flags.recovery_action:
				changed = [
					df.label
					for df in d.meta.fields
					if df.fieldname not in RECOVERY_NOTE_FIELDS
					and df.fieldtype not in frappe.model.no_value_fields
					and not same_value(df, d.get(df.fieldname), old.get(df.fieldname))
				]
				if changed:
					frappe.throw(
						_("The salary recovery for {0} is already {1}. Cancel the HR decision to change it.").format(
							frappe.bold(d.employee_name or d.employee), _(old.status).lower()
						)
					)
				continue
			if not self.flags.recovery_action:
				# Only Apply HR Decisions moves a recovery out of Pending HR.
				d.status = RECOVERY_PENDING
				d.decided_by = d.decided_at = d.additional_salaries = None
			if d.status == RECOVERY_PENDING:
				self.set_payment_plan(d)

	def set_payment_plan(self, d):
		if d.decision != RECOVER:
			d.amount_to_recover = d.installment_amount = 0
			d.last_payroll_date = None
			return
		if not flt(d.amount_to_recover):
			d.amount_to_recover = d.loss_value
		if flt(d.amount_to_recover) < 0 or flt(d.amount_to_recover) > flt(d.loss_value):
			frappe.throw(
				_("{0}: Amount to Recover must be between 0 and the Loss Value ({1}).").format(
					frappe.bold(d.employee_name), d.loss_value
				)
			)
		d.installments = max(cint(d.installments), 1)
		d.installment_amount = flt(flt(d.amount_to_recover) / d.installments, d.precision("installment_amount"))
		d.last_payroll_date = (
			add_months(getdate(d.first_payroll_date), d.installments - 1) if d.first_payroll_date else None
		)

	def check_recovery_permission(self):
		if not self.has_permlevel_access_to("recoveries", permission_type="write"):
			frappe.throw(_("Only HR can decide salary recoveries."), frappe.PermissionError)

	@frappe.whitelist()
	def apply_recovery_decisions(self):
		"""Apply HR's decision on every pending recovery that has one."""
		self.check_recovery_permission()
		if self.status != STATUS_CLOSED:
			frappe.throw(_("Salary recovery is decided after the day is closed."))
		rows = [d for d in self.recoveries if d.status == RECOVERY_PENDING and d.decision]
		if not rows:
			frappe.throw(_("Choose Recover or Waive on at least one pending recovery first."))

		for d in rows:
			self.set_payment_plan(d)
			self.validate_recovery_decision(d)
		for d in rows:
			if d.decision == RECOVER:
				d.additional_salaries = "\n".join(self.make_additional_salaries(d))
			d.status = "Approved" if d.decision == RECOVER else "Waived"
			d.decided_by = frappe.session.user
			d.decided_at = now_datetime()
		self.flags.recovery_action = True
		self.save()
		self.add_comment(
			"Info",
			_("Salary recovery decided: {0}").format(
				", ".join(f"{d.employee_name}: {_(d.status)}" for d in rows)
			),
		)

	def validate_recovery_decision(self, d):
		who = frappe.bold(d.employee_name or d.employee)
		partial = d.decision == RECOVER and flt(d.amount_to_recover) < flt(d.loss_value)
		if (d.decision == WAIVE or partial) and not (d.waiver_reason or "").strip():
			frappe.throw(_("{0}: give the reason for waiving all or part of the loss.").format(who))
		if d.decision != RECOVER:
			return
		if flt(d.amount_to_recover) <= 0:
			frappe.throw(_("{0}: Amount to Recover must be more than zero. To recover nothing, choose Waive.").format(who))
		missing = [
			d.meta.get_label(f) for f in ("first_payroll_date", "agreement", "agreed_on") if not d.get(f)
		]
		if missing:
			frappe.throw(
				_("{0}: fill in {1} before recovering from salary.").format(
					who, ", ".join(frappe.bold(m) for m in missing)
				),
				title=_("Agreement Required"),
			)
		if "hrms" not in frappe.get_installed_apps():
			frappe.throw(_("Recovering from salary needs the HRMS app."))
		if not frappe.db.get_single_value("Stock Settings", "tool_loss_salary_component"):
			frappe.throw(_("Set the Tool Loss Salary Component in Stock Settings to recover tool losses from salary."))

	def make_additional_salaries(self, d):
		component = frappe.db.get_single_value("Stock Settings", "tool_loss_salary_component")
		currency = frappe.get_cached_value("Company", self.company, "default_currency")
		first = getdate(d.first_payroll_date)
		names = []
		for i in range(d.installments):
			amount = (
				flt(d.amount_to_recover) - flt(d.installment_amount) * (d.installments - 1)
				if i == d.installments - 1
				else flt(d.installment_amount)
			)
			additional_salary = frappe.get_doc(
				{
					"doctype": "Additional Salary",
					"employee": d.employee,
					"company": self.company,
					"salary_component": component,
					"amount": flt(amount, d.precision("installment_amount")),
					"currency": currency,
					"payroll_date": add_months(first, i),
					"overwrite_salary_structure_amount": 0,
					"ref_doctype": self.doctype,
					"ref_docname": self.name,
				}
			)
			additional_salary.flags.ignore_permissions = True
			additional_salary.insert()
			additional_salary.submit()
			names.append(additional_salary.name)
		return names

	@frappe.whitelist()
	def cancel_recovery_decision(self, employee: str):
		"""Undo HR's decision for one employee; cancels the installments not yet paid out."""
		self.check_recovery_permission()
		d = next((r for r in self.recoveries if r.employee == employee and r.status != RECOVERY_PENDING), None)
		if not d:
			frappe.throw(_("No decided salary recovery for {0}.").format(employee))

		for name in filter(None, (d.additional_salaries or "").split("\n")):
			if frappe.db.get_value("Additional Salary", name, "docstatus") == 1:
				additional_salary = frappe.get_doc("Additional Salary", name)
				additional_salary.flags.ignore_permissions = True
				# HRMS refuses if the installment is already on a submitted salary slip.
				additional_salary.cancel()
		previous = d.status
		d.status = RECOVERY_PENDING
		d.decided_by = d.decided_at = d.additional_salaries = None
		self.flags.recovery_action = True
		self.save()
		self.add_comment("Info", _("Salary recovery decision cancelled for {0} (was {1})").format(d.employee_name, _(previous)))

# ── settings ─────────────────────────────────────────────────────────────────


def get_returnable_item_groups():
	"""The configured Item Groups and every group beneath them."""
	roots = frappe.get_all(
		"Returnable Tool Item Group",
		filters={"parenttype": "Stock Settings", "parentfield": "returnable_tool_item_groups"},
		pluck="item_group",
	)
	groups = set()
	for root in roots:
		lft, rgt = frappe.db.get_value("Item Group", root, ["lft", "rgt"]) or (None, None)
		if lft is None:
			continue
		groups.update(
			frappe.get_all(
				"Item Group", filters={"lft": (">=", lft), "rgt": ("<=", rgt)}, pluck="name"
			)
		)
	return groups


@frappe.whitelist()
def get_todays_tools_management(warehouse: str | None = None):
	"""The open Tools Management for the warehouse today, if one exists."""
	warehouse = warehouse or get_default_tool_warehouse()
	if not warehouse:
		return {}
	return {
		"warehouse": warehouse,
		"name": frappe.db.get_value(
			"Tools Management", {"warehouse": warehouse, "posting_date": nowdate(), "docstatus": ("<", 2)}, "name"
		),
	}


@frappe.whitelist()
def get_uom_conversion(item_code: str, uom: str) -> float:
	"""Conversion from uom to the item's stock UOM; 0 when none is defined.

	ERPNext's get_conversion_factor falls back to 1, which would quietly count a
	Box of tools as one tool.
	"""
	from erpnext.stock.get_item_details import get_uom_conv_factor

	item = frappe.get_cached_value("Item", item_code, ["stock_uom", "variant_of"], as_dict=True)
	if not item:
		return 0
	if uom == item.stock_uom:
		return 1

	for code in filter(None, (item_code, item.variant_of)):
		factor = frappe.db.get_value(
			"UOM Conversion Detail", {"parenttype": "Item", "parent": code, "uom": uom}, "conversion_factor"
		)
		if flt(factor):
			return flt(factor)
	return flt(get_uom_conv_factor(uom, item.stock_uom))


@frappe.whitelist()
def get_default_tool_warehouse():
	return frappe.db.get_single_value("Stock Settings", "default_tool_store_warehouse")


def get_tool_loss_settings(company):
	settings = frappe._dict(
		stock_entry_type=frappe.db.get_single_value("Stock Settings", "tool_loss_stock_entry_type"),
		expense_account=frappe.db.get_single_value("Stock Settings", "tool_loss_expense_account"),
	)
	if not settings.stock_entry_type or not settings.expense_account:
		frappe.throw(
			_("Set the Tool Loss Stock Entry Type and Tool Loss Expense Account in Stock Settings before closing a day with damaged or lost tools."),
			title=_("Tool Loss Not Configured"),
		)

	account_company = frappe.get_cached_value("Account", settings.expense_account, "company")
	if account_company != company:
		frappe.throw(
			_("The Tool Loss Expense Account {0} belongs to {1}, not {2}.").format(
				frappe.bold(settings.expense_account), account_company, company
			)
		)
	return settings


def get_dimension_fieldnames():
	from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import (
		get_accounting_dimensions,
	)

	return ["cost_center", "project", *get_accounting_dimensions()]


def accounted_qty(row):
	return sum(flt(row.get(f)) for f in QTY_FIELDS)


def same_value(df, a, b):
	if df.fieldtype in frappe.model.numeric_fieldtypes:
		return flt(a) == flt(b)
	if df.fieldtype in ("Datetime", "Date") and a and b:
		return get_datetime(a) == get_datetime(b)
	return cstr(a) == cstr(b)


def is_out(row):
	"""Not yet back in the store. Damaged or lost tools stay out until the day closes."""
	return flt(row.qty_returned) < flt(row.qty_issued)


def verified_fields_changed(row, old):
	if flt(row.qty_issued) != flt(old.qty_issued):
		return True
	return any(
		(row.get(f) or "") != (old.get(f) or "") for f in VERIFIED_FIELDS if f != "qty_issued"
	)


def clear_verification(row):
	row.bio_status = row.verified_by = row.verified_by_name = row.verified_at = row.biometric_log = None


def biometric_logs_available():
	return bool(frappe.db.exists("DocType", "Biometric Logs"))


def verify_window_minutes():
	"""Same window as Stock Entry verification (Biometric Setting), at least 1 minute."""
	try:
		value = cint(frappe.db.get_single_value("Biometric Setting", "stock_verification_window_minutes"))
	except Exception:
		value = 0
	return value if value > 0 else DEFAULT_VERIFY_WINDOW_MINUTES


@frappe.whitelist()
def check_biometric_scans(tools_management: str):
	""""Check Scans" button: re-save the form so recent scans are picked up."""
	doc = frappe.get_doc("Tools Management", tools_management)
	doc.check_permission("write")
	if doc.docstatus == 2 or doc.status in STOPPED_STATUSES or not doc.requires_biometric:
		return doc.biometric_status
	doc.save()
	return doc.biometric_status


# ── stock ────────────────────────────────────────────────────────────────────


def get_tool_stock_map(item_codes, warehouse, exclude_tools_management=None):
	"""{item_code: (actual_qty, available_qty)} for the warehouse.

	Available is the Bin's actual qty less the tools still out (issued and not yet
	returned) on other open Tools Management records from the same warehouse. All in stock UOM.
	"""
	item_codes = [i for i in item_codes if i]
	if not item_codes or not warehouse:
		return {}

	actual = dict(
		frappe.get_all(
			"Bin",
			filters={"item_code": ("in", item_codes), "warehouse": warehouse},
			fields=["item_code", "actual_qty"],
			as_list=True,
		)
	)

	ti = frappe.qb.DocType("Tools Management")
	tii = frappe.qb.DocType("Tools Management Item")
	query = (
		frappe.qb.from_(tii)
		.join(ti)
		.on(ti.name == tii.parent)
		.select(
			tii.item_code,
			Sum((tii.qty_issued - Coalesce(tii.qty_returned, 0)) * Coalesce(tii.conversion_factor, 1)),
		)
		.where(
			(ti.docstatus == 1)
			& (ti.status != STATUS_CLOSED)
			& (ti.warehouse == warehouse)
			& (tii.item_code.isin(item_codes))
		)
		.groupby(tii.item_code)
	)
	if exclude_tools_management:
		query = query.where(ti.name != exclude_tools_management)
	out = dict(query.run())

	return {
		item: (flt(actual.get(item)), flt(actual.get(item)) - flt(out.get(item)))
		for item in item_codes
	}


@frappe.whitelist()
def get_tool_stock(item_code: str, warehouse: str, tools_management: str | None = None):
	# A draft's own rows aren't out yet; a submitted form's rows are (and are
	# counted by get_tool_stock_map as an open Tools Management).
	if tools_management and frappe.db.get_value("Tools Management", tools_management, "docstatus") != 0:
		tools_management = None
	actual_qty, available_qty = get_tool_stock_map([item_code], warehouse, tools_management).get(
		item_code, (0, 0)
	)
	return {"actual_qty": actual_qty, "available_qty": available_qty}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def tool_item_query(doctype, txt, searchfield, start, page_len, filters):
	groups = list(get_returnable_item_groups())
	if not groups:
		return []

	return frappe.get_all(
		"Item",
		filters={
			"item_group": ("in", groups),
			"disabled": 0,
			"is_stock_item": 1,
			"has_variants": 0,
		},
		or_filters={"name": ("like", f"%{txt}%"), "item_name": ("like", f"%{txt}%")},
		fields=["name", "item_name", "item_group"],
		start=start,
		page_length=page_len,
		order_by="name",
		as_list=True,
	)


# ── doc_events ───────────────────────────────────────────────────────────────


def verify_pending_tool_rows(log, method=None):
	"""Biometric Logs after_insert: verify rows on open Tools Management records awaiting this scan.

	Covers drafts and rows added to a submitted Tools Management during the day. Like
	Stock Entry verification, only forms saved within the verification
	window are considered, so an unrelated scan (e.g. clocking in) cannot verify
	an old or abandoned draft. Each verification re-saves the draft, which keeps
	the window open while a gang scans one after another.
	"""
	if not log.employee:
		return

	cutoff = add_to_date(now_datetime(), minutes=-verify_window_minutes())
	drafts = frappe.get_all(
		"Tools Management",
		filters={
			"docstatus": ("<", 2),
			"status": ("not in", STOPPED_STATUSES),
			"requires_biometric": 1,
			"biometric_status": ("!=", "Verified"),
			"modified": (">=", cutoff),
		},
		pluck="name",
	)
	for name in drafts:
		try:
			doc = frappe.get_doc("Tools Management", name)
			if not doc.apply_scan(log):
				continue
			doc.flags.ignore_permissions = True
			doc.save()
			frappe.publish_realtime(
				"tools_management_scan_verified",
				{"tools_management": name, "employee": log.employee_name or log.employee},
				doctype="Tools Management",
				docname=name,
				after_commit=True,
			)
		except Exception:
			frappe.log_error(
				title="Tools Management biometric verification failed",
				message=f"Tools Management {name} for scan {log.name}:\n{frappe.get_traceback()}",
			)



def validate_stock_settings(doc, method=None):
	if doc.get("tool_loss_stock_entry_type"):
		purpose = frappe.db.get_value("Stock Entry Type", doc.tool_loss_stock_entry_type, "purpose")
		if purpose != "Material Issue":
			frappe.throw(
				_("Tool Loss Stock Entry Type must be a Material Issue type; {0} is {1}.").format(
					frappe.bold(doc.tool_loss_stock_entry_type), purpose
				)
			)

	if doc.get("tool_loss_expense_account"):
		is_group, root_type = frappe.db.get_value(
			"Account", doc.tool_loss_expense_account, ["is_group", "root_type"]
		)
		if is_group or root_type != "Expense":
			frappe.throw(_("Tool Loss Expense Account must be an expense account that is not a group."))

	if doc.get("tool_loss_salary_component"):
		if frappe.db.get_value("Salary Component", doc.tool_loss_salary_component, "type") != "Deduction":
			frappe.throw(_("Tool Loss Salary Component must be a Deduction component."))


def prevent_direct_cancel(doc, method=None):
	"""A loss Stock Entry is cancelled by cancelling its Tools Management."""
	if not doc.get("tools_management") or doc.flags.from_tools_management:
		return
	if frappe.db.get_value("Tools Management", doc.tools_management, "docstatus") == 1:
		frappe.throw(
			_("This Stock Entry records tools lost on Tools Management {0}. Cancel that record instead.").format(
				frappe.bold(doc.tools_management)
			)
		)

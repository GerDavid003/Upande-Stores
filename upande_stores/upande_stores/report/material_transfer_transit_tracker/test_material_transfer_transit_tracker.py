import frappe
from erpnext.stock.doctype.stock_entry.stock_entry import make_stock_in_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from upande_stores.tests.transfer_tracker_fixtures import (
	COMPANY,
	STORE_A,
	STORE_B,
	TEST_VEHICLE,
	TRUCK,
	_entry,
	make_test_vehicle,
	make_store_item,
	receive_stock,
	transfer,
	transfer_two_lines,
)
from upande_stores.upande_stores.report.material_transfer_transit_tracker.material_transfer_transit_tracker import (
	execute,
	get_receipts,
)


def run(**extra):
	filters = {"company": COMPANY, "from_date": add_days(today(), -30), "to_date": today()}
	filters.update(extra)
	return execute(filters)[1]


def receive(send, qty, line_idx=0, uom=None, posting_date=None, submit=True):
	"""Create a receipt (End Transit entry) for one line of `send` with `qty` in the line UOM."""
	se = make_stock_in_entry(send.name)
	keep = [i for i in se.items if i.ste_detail == send.items[line_idx].name]
	se.items = keep
	for row in se.items:
		row.t_warehouse = STORE_B
		if uom:
			row.uom = uom
			row.conversion_factor = frappe.db.get_value(
				"UOM Conversion Detail", {"parent": row.item_code, "uom": uom}, "conversion_factor"
			)
		row.qty = qty
		row.transfer_qty = 0
	if posting_date:
		se.set_posting_time = 1
		se.posting_date = posting_date
	se.insert(ignore_permissions=True)
	if submit:
		se.submit()
	return se


class TestMaterialTransferTransitTracker(IntegrationTestCase):
	def rows_for(self, item_code, **extra):
		return [r for r in run(**extra) if r.get("item_code") == item_code]

	def make_send(self, qty=10, **kwargs):
		item = make_store_item(**kwargs)
		receive_stock(item, STORE_A, 1000)
		send = transfer(item, STORE_A, TRUCK, qty, add_to_transit=1)
		return item, send

	def test_two_partial_receipts_one_row(self):
		item, send = self.make_send(10)
		receive(send, 4)
		receive(send, 3)
		rows = self.rows_for(item)
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertEqual(row["qty_received"], 7)
		self.assertEqual(row["balance"], 3)
		self.assertEqual(row["status"], "Partially Received")
		self.assertEqual(row["receipt_count"], 2)
		self.assertEqual(row["link_type"], "Linked")
		self.assertEqual(row["target_warehouses"], STORE_B)

	def test_draft_receipt_pending(self):
		item, send = self.make_send(10)
		receive(send, 4)
		receive(send, 3, submit=False)
		row = self.rows_for(item)[0]
		self.assertEqual(row["qty_received"], 4)
		self.assertEqual(row["qty_draft"], 3)
		self.assertEqual(row["balance"], 6)
		self.assertEqual(row["status"], "Partially Received (Draft Receipt Pending)")

	def test_cancelled_receipt_ignored(self):
		item, send = self.make_send(10)
		receipt = receive(send, 10)
		receipt.cancel()
		row = self.rows_for(item)[0]
		self.assertEqual(row["qty_received"], 0)
		self.assertEqual(row["status"], "Not Received")

	def test_uom_mismatch(self):
		item = make_store_item(stock_uom="Kg", uom_conversions={"Nos": 0.25})
		receive_stock(item, STORE_A, 1000)
		send = transfer(item, STORE_A, TRUCK, 96, uom="Nos", add_to_transit=1)
		receive(send, 12, uom="Kg")
		row = self.rows_for(item)[0]
		self.assertEqual(row["qty_sent"], 24)
		self.assertEqual(row["qty_received"], 12)
		self.assertEqual(row["qty_received_uom"], 48)
		self.assertEqual(row["balance_uom"], 48)
		self.assertEqual(row["uom"], "Nos")

	def test_same_item_two_lines(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 1000)
		send = transfer_two_lines(item, STORE_A, TRUCK, 6, 4)
		receive(send, 6, line_idx=0)
		rows = sorted(self.rows_for(item), key=lambda r: r["qty_sent"], reverse=True)
		self.assertEqual(len(rows), 2)
		self.assertEqual(rows[0]["status"], "Fully Received")
		self.assertEqual(rows[1]["status"], "Not Received")

	def test_days_frozen_when_received(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 1000, posting_date=add_days(today(), -11))
		send = transfer(item, STORE_A, TRUCK, 10, add_to_transit=1, posting_date=add_days(today(), -10))
		receive(send, 10, posting_date=add_days(today(), -7))
		row = self.rows_for(item)[0]
		self.assertEqual(row["days_in_transit"], 3)
		self.assertEqual(row["ageing"], "3-7")

	def test_outstanding_only_drops_from_date(self):
		old = add_days(today(), -60)
		item1 = make_store_item()
		receive_stock(item1, STORE_A, 100, posting_date=add_days(old, -1))
		open_send = transfer(item1, STORE_A, TRUCK, 10, add_to_transit=1, posting_date=old)
		item2 = make_store_item()
		receive_stock(item2, STORE_A, 100, posting_date=add_days(old, -1))
		done_send = transfer(item2, STORE_A, TRUCK, 10, add_to_transit=1, posting_date=old)
		receive(done_send, 10, posting_date=old)
		self.assertEqual(self.rows_for(item1), [])
		self.assertEqual(len(self.rows_for(item1, outstanding_only=1)), 1)
		self.assertEqual(self.rows_for(item2, outstanding_only=1), [])

	def test_status_filter_matches_draft_suffix(self):
		item, send = self.make_send(10)
		receive(send, 4)
		receive(send, 3, submit=False)
		rows = self.rows_for(item, status="Partially Received")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["status"], "Partially Received (Draft Receipt Pending)")
		self.assertEqual(self.rows_for(item, status="Fully Received"), [])

	def test_ageing_and_target_filters(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 100, posting_date=add_days(today(), -21))
		send = transfer(item, STORE_A, TRUCK, 10, add_to_transit=1, posting_date=add_days(today(), -20))
		receive(send, 4)
		self.assertEqual(len(self.rows_for(item, ageing="15+")), 1)
		self.assertEqual(self.rows_for(item, ageing="0-2"), [])
		self.assertEqual(len(self.rows_for(item, target_warehouse=STORE_B)), 1)
		self.assertEqual(self.rows_for(item, target_warehouse=STORE_A), [])

	def test_item_group_filter_includes_descendants(self):
		item, send = self.make_send(10)
		parent = frappe.db.get_value("Item Group", "Hardware Items", "parent_item_group")
		self.assertEqual(len(self.rows_for(item, item_group="Hardware Items")), 1)
		rows = self.rows_for(item, item_group=parent)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["link_type"], "Linked")

	def test_get_receipts_unknown_line(self):
		self.assertEqual(get_receipts("does-not-exist", "Linked"), [])

	def test_value_in_transit(self):
		item, send = self.make_send(10)
		receive(send, 4)
		# fixture lines carry a zero rate; set one so the product is meaningful
		frappe.db.set_value("Stock Entry Detail", send.items[0].name, "valuation_rate", 2.5)
		row = self.rows_for(item)[0]
		self.assertEqual(row["balance"], 6)
		self.assertEqual(row["valuation_rate"], 2.5)
		self.assertEqual(row["value_in_transit"], 15)

	def make_plain_item(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 1000, posting_date=add_days(today(), -60))
		return item

	def test_fifo_two_sends_one_receipt(self):
		item = self.make_plain_item()
		transfer(item, STORE_A, TRUCK, 10, posting_date=add_days(today(), -5))
		transfer(item, STORE_A, TRUCK, 5, posting_date=add_days(today(), -4))
		transfer(item, TRUCK, STORE_B, 12, posting_date=add_days(today(), -2))
		rows = sorted(self.rows_for(item), key=lambda r: r["posting_date"])
		self.assertEqual(len(rows), 2)
		first, second = rows
		self.assertEqual(first["qty_received"], 10)
		self.assertEqual(first["status"], "Fully Received")
		self.assertEqual(second["qty_received"], 2)
		self.assertEqual(second["balance"], 3)
		self.assertEqual(second["status"], "Partially Received")
		for row in rows:
			self.assertEqual(row["link_type"], "Matched (no link)")
			self.assertEqual(row["qty_draft"], 0)
		self.assertEqual(second["target_warehouses"], STORE_B)
		self.assertEqual(second["receipt_count"], 1)

	def test_older_send_consumed_first(self):
		item = self.make_plain_item()
		transfer(item, STORE_A, TRUCK, 6, posting_date=add_days(today(), -40))
		transfer(item, STORE_A, TRUCK, 4, posting_date=add_days(today(), -5))
		transfer(item, TRUCK, STORE_B, 6, posting_date=add_days(today(), -3))
		rows = self.rows_for(item, from_date=add_days(today(), -10))
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["qty_sent"], 4)
		self.assertEqual(rows[0]["qty_received"], 0)
		self.assertEqual(rows[0]["balance"], 4)

	def test_material_issue_closes(self):
		item = self.make_plain_item()
		transfer(item, STORE_A, TRUCK, 5, posting_date=add_days(today(), -5))
		issue = _entry("Material Issue", item, 5, TRUCK, None, posting_date=add_days(today(), -2))
		issue.insert(ignore_permissions=True)
		issue.submit()
		row = self.rows_for(item)[0]
		self.assertEqual(row["qty_sold_issued"], 5)
		self.assertEqual(row["qty_received"], 0)
		self.assertEqual(row["status"], "Closed – Sold/Issued from Transit")

	def test_linked_receipt_not_double_counted(self):
		item, send = self.make_send(10)
		receive(send, 10)
		transfer(item, STORE_A, TRUCK, 3)
		rows = self.rows_for(item)
		linked = [r for r in rows if r["link_type"] == "Linked"]
		matched = [r for r in rows if r["link_type"] == "Matched (no link)"]
		self.assertEqual(len(linked), 1)
		self.assertEqual(linked[0]["status"], "Fully Received")
		self.assertEqual(len(matched), 1)
		self.assertEqual(matched[0]["qty_received"], 0)
		self.assertEqual(matched[0]["balance"], 3)

	def test_cancelled_send_ignored(self):
		item = self.make_plain_item()
		send = transfer(item, STORE_A, TRUCK, 5)
		send.cancel()
		self.assertEqual(self.rows_for(item), [])

	def test_link_type_filter(self):
		item, send = self.make_send(10)
		transfer(item, STORE_A, TRUCK, 3)
		self.assertEqual({r["link_type"] for r in self.rows_for(item, link_type="Linked")}, {"Linked"})
		self.assertEqual(
			{r["link_type"] for r in self.rows_for(item, link_type="Matched (no link)")}, {"Matched (no link)"}
		)

	def test_transit_to_transit_is_sold_issued(self):
		item = self.make_plain_item()
		transfer(item, STORE_A, TRUCK, 5, posting_date=add_days(today(), -5))
		transfer(item, TRUCK, "Goods In Transit - KR", 5, posting_date=add_days(today(), -2))
		rows = self.rows_for(item)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["qty_received"], 0)
		self.assertEqual(rows[0]["qty_sold_issued"], 5)
		self.assertEqual(rows[0]["target_warehouses"], "")

	def test_get_receipts_linked(self):
		item, send = self.make_send(10)
		receive(send, 4)
		receive(send, 3, submit=False)
		out = get_receipts(send.items[0].name, "Linked")
		self.assertEqual(len(out), 2)
		self.assertEqual({d["state"] for d in out}, {"Submitted", "Draft"})
		self.assertEqual({d["qty"] for d in out}, {4, 3})
		self.assertEqual({d["kind"] for d in out}, {"Receipt"})
		self.assertEqual({d["voucher_type"] for d in out}, {"Stock Entry"})

	def test_get_receipts_matched(self):
		item = self.make_plain_item()
		send = transfer(item, STORE_A, TRUCK, 10, posting_date=add_days(today(), -5))
		transfer(item, TRUCK, STORE_B, 6, posting_date=add_days(today(), -2))
		out = get_receipts(send.items[0].name, "Matched (no link)")
		self.assertEqual(len(out), 1)
		self.assertEqual(out[0]["state"], "Matched (FIFO)")
		self.assertEqual(out[0]["qty"], 6)
		self.assertEqual(out[0]["kind"], "Receipt")
		self.assertEqual(out[0]["t_warehouse"], STORE_B)

	def test_get_receipts_requires_permission(self):
		item, send = self.make_send(10)
		line = send.items[0].name
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				get_receipts(line, "Linked")
		finally:
			frappe.set_user("Administrator")


class TestTransitTrackerDriverVehicle(IntegrationTestCase):
	def setUp(self):
		self.item = make_store_item()
		receive_stock(self.item, STORE_A, 1000)
		make_test_vehicle()

	def rows(self, **extra):
		return [r for r in run(**extra) if r.get("item_code") == self.item]

	def test_linked_row_shows_driver_and_vehicle(self):
		send = transfer(
			self.item, STORE_A, TRUCK, 10, add_to_transit=1,
			custom_driver_name="Jane Driver", custom_vehicle=TEST_VEHICLE,
		)
		[row] = [r for r in self.rows() if r.outgoing_entry == send.name]
		self.assertEqual(row.driver_name, "Jane Driver")
		self.assertEqual(row.vehicle, TEST_VEHICLE)

	def test_vehicle_filter(self):
		other = make_test_vehicle("_TEST 002T")
		transfer(self.item, STORE_A, TRUCK, 5, add_to_transit=1, custom_vehicle=TEST_VEHICLE)
		second = transfer(self.item, STORE_A, TRUCK, 7, add_to_transit=1, custom_vehicle=other)
		rows = self.rows(vehicle=other)
		self.assertEqual([r.outgoing_entry for r in rows], [second.name])

	def test_matched_row_blank_driver_and_vehicle(self):
		send = transfer(self.item, STORE_A, TRUCK, 4)
		[row] = [r for r in self.rows() if r.outgoing_entry == send.name]
		self.assertFalse(row.driver_name)
		self.assertFalse(row.vehicle)
		self.assertEqual(self.rows(vehicle=TEST_VEHICLE), [])

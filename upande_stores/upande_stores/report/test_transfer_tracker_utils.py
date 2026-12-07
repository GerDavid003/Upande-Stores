import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

from upande_stores.upande_stores.report.transfer_tracker_utils import (
	fifo_allocate,
	get_ageing_bucket,
	get_days_in_transit,
	get_flower_item_groups,
	get_status,
	get_transit_warehouses,
	to_row_uom,
)


class TestTransferTrackerUtils(UnitTestCase):
	def test_ageing_buckets(self):
		for days, label in [(0, "0-2"), (2, "0-2"), (3, "3-7"), (7, "3-7"), (8, "8-14"), (14, "8-14"), (15, "15+")]:
			self.assertEqual(get_ageing_bucket(days), label)

	def test_status(self):
		self.assertEqual(get_status(10, 0), "Not Received")
		self.assertEqual(get_status(10, 4), "Partially Received")
		self.assertEqual(get_status(10, 10), "Fully Received")
		self.assertEqual(get_status(10, 11), "Over Received")
		self.assertEqual(get_status(10, 4, draft=3), "Partially Received (Draft Receipt Pending)")
		self.assertEqual(get_status(10, 10, draft=3), "Fully Received")
		self.assertEqual(get_status(10, 4, sold_issued=6), "Closed – Sold/Issued from Transit")

	def test_days_in_transit(self):
		self.assertEqual(get_days_in_transit("2026-12-01", 5, None, "2026-12-07"), 6)
		self.assertEqual(get_days_in_transit("2026-12-01", 0, "2026-12-03", "2026-12-07"), 2)
		self.assertEqual(get_days_in_transit("2026-12-01", 0, None, "2026-12-07"), 0)

	def test_to_row_uom(self):
		self.assertEqual(to_row_uom(24, 0.25), 96)
		self.assertEqual(to_row_uom(5, 0), 5)

	def test_fifo_split(self):
		sends = [
			{"name": "A", "qty": 10, "posting_datetime": "2026-12-01 10:00:00"},
			{"name": "B", "qty": 5, "posting_datetime": "2026-12-02 10:00:00"},
		]
		outflows = [{"qty": 12, "posting_datetime": "2026-12-03 10:00:00", "voucher_no": "X"}]
		res = fifo_allocate(sends, outflows)
		self.assertEqual(sum(r["qty"] for r in res["A"]), 10)
		self.assertEqual(sum(r["qty"] for r in res["B"]), 2)
		self.assertEqual(res["B"][0]["voucher_no"], "X")

	def test_fifo_respects_time(self):
		sends = [{"name": "A", "qty": 10, "posting_datetime": "2026-12-02 10:00:00"}]
		outflows = [{"qty": 4, "posting_datetime": "2026-12-01 10:00:00"}]
		res = fifo_allocate(sends, outflows)
		self.assertEqual(sum(r["qty"] for r in res.get("A", [])), 0)

	def test_fifo_excess_dropped(self):
		sends = [{"name": "A", "qty": 3, "posting_datetime": "2026-12-01 10:00:00"}]
		outflows = [{"qty": 5, "posting_datetime": "2026-12-02 10:00:00"}]
		res = fifo_allocate(sends, outflows)
		self.assertEqual([r["qty"] for r in res["A"]], [3])

	def test_fifo_fractional_no_residual(self):
		sends = [
			{"name": "A", "qty": 0.1, "posting_datetime": "2026-12-01 10:00:00"},
			{"name": "B", "qty": 0.2, "posting_datetime": "2026-12-01 11:00:00"},
		]
		outflows = [{"qty": 0.3, "posting_datetime": "2026-12-02 10:00:00"}]
		res = fifo_allocate(sends, outflows)
		self.assertEqual([r["qty"] for r in res["A"]], [0.1])
		self.assertEqual([r["qty"] for r in res["B"]], [0.2])
		more = fifo_allocate(sends, outflows + [{"qty": 0.5, "posting_datetime": "2026-12-03 10:00:00"}])
		self.assertEqual(len(more["A"]), 1)
		self.assertEqual(len(more["B"]), 1)


class IntegrationTestTransferTrackerUtils(IntegrationTestCase):
	def test_flower_groups(self):
		groups = get_flower_item_groups()
		for g in ("Cut Flowers", "Spray Roses", "Standard Roses - Intermediate", "Roses"):
			self.assertIn(g, groups)
		for g in ("Hardware Items", "Roses Chemical Spray Products"):
			self.assertNotIn(g, groups)

	def test_transit_warehouses(self):
		whs = get_transit_warehouses("Karen Roses")
		self.assertIn("Delivery Truck - KR", whs)
		self.assertNotIn("General Store Karen - KR", whs)

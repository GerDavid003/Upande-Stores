import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from upande_stores.tests.transfer_tracker_fixtures import (
	COMPANY,
	COST_CENTER,
	STORE_A,
	STORE_B,
	TRUCK,
	make_rose_item,
	make_store_item,
	receive_stock,
	transfer,
)
from upande_stores.upande_stores.report.material_transfer_tracker.material_transfer_tracker import execute


def run(**extra):
	filters = {"company": COMPANY, "from_date": today(), "to_date": today()}
	filters.update(extra)
	return execute(filters)[1]


class TestMaterialTransferTracker(IntegrationTestCase):
	def rows_for(self, item_code, **extra):
		return [r for r in run(**extra) if r.get("item_code") == item_code]

	def test_direct_transfer_listed(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 10)
		se = transfer(item, STORE_A, STORE_B, 4)
		rows = self.rows_for(item)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["qty"], 4)
		self.assertEqual(rows[0]["source_warehouse"], STORE_A)
		self.assertEqual(rows[0]["target_warehouse"], STORE_B)
		self.assertEqual(rows[0]["stock_entry"], se.name)
		self.assertEqual(rows[0]["status"], "Submitted")

	def test_item_group_filter_includes_descendants(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 10)
		transfer(item, STORE_A, STORE_B, 1)
		parent = frappe.db.get_value("Item Group", "Hardware Items", "parent_item_group")
		self.assertEqual(len(self.rows_for(item, item_group="Hardware Items")), 1)
		self.assertEqual(len(self.rows_for(item, item_group=parent)), 1)

	def test_rose_item_excluded(self):
		item = make_rose_item()
		receive_stock(item, STORE_A, 10)
		transfer(item, STORE_A, STORE_B, 2)
		self.assertEqual(self.rows_for(item), [])

	def test_truck_leg_excluded(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 10)
		transfer(item, STORE_A, TRUCK, 3)
		self.assertEqual(self.rows_for(item), [])

	def test_drafts_toggle(self):
		item = make_store_item()
		receive_stock(item, STORE_A, 10)
		transfer(item, STORE_A, STORE_B, 2, submit=False)
		self.assertEqual(self.rows_for(item), [])
		rows = self.rows_for(item, include_drafts=1)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["status"], "Draft")

	def test_farm_falls_back_to_header(self):
		farm = (frappe.get_all("Farm", filters={"company": COMPANY}, limit=1, pluck="name") or [None])[0]
		if not farm:
			self.skipTest("No Farm record for the test company on this site.")
		item = make_store_item()
		receive_stock(item, STORE_A, 10)
		transfer(item, STORE_A, STORE_B, 1, farm=farm)
		rows = self.rows_for(item)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["farm"], farm)

	def test_stock_entry_type_filter(self):
		other = frappe.get_all(
			"Stock Entry Type",
			filters={"purpose": "Material Transfer", "name": ("!=", "Material Transfer")},
			limit=1,
			pluck="name",
		)
		if not other:
			self.skipTest("No second Stock Entry Type with purpose Material Transfer.")
		item = make_store_item()
		receive_stock(item, STORE_A, 10)
		transfer(item, STORE_A, STORE_B, 2, stock_entry_type=other[0])
		self.assertEqual(self.rows_for(item), [])
		rows = self.rows_for(item, stock_entry_type=other[0])
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["stock_entry_type"], other[0])


class TestMaterialTransferTrackerPending(IntegrationTestCase):
	def setUp(self):
		farm = frappe.get_all("Farm", filters={"company": COMPANY}, limit=1, pluck="name")
		unit = frappe.get_all("Business Unit", filters={"company": COMPANY}, limit=1, pluck="name")
		if not (farm and unit):
			self.skipTest(f"No {COMPANY} Farm/Business Unit on this site to build a Material Request.")
		self.item = make_store_item()
		receive_stock(self.item, STORE_A, 100)
		self.mr = frappe.get_doc(
			{
				"doctype": "Material Request",
				"material_request_type": "Material Transfer",
				"transaction_date": today(),
				"company": COMPANY,
				"custom_farm": farm[0],
				"custom_business_unit": unit[0],
				"items": [
					{
						"item_code": self.item,
						"qty": 10,
						"uom": "Nos",
						"stock_uom": "Nos",
						"conversion_factor": 1,
						"schedule_date": today(),
						"warehouse": STORE_B,
						"description": self.item,
						"custom_purpose": "Test transfer",
						"cost_center": COST_CENTER,
					}
				],
			}
		).insert(ignore_permissions=True)
		self.mr.submit()

	def transfer_against_mr(self, qty):
		return transfer(
			self.item,
			STORE_A,
			STORE_B,
			qty,
			row_extra={"material_request": self.mr.name, "material_request_item": self.mr.items[0].name},
		)

	def rows(self, **extra):
		return [r for r in run(**extra) if r.get("item_code") == self.item]

	def test_partially_transferred_request_shows_pending(self):
		self.transfer_against_mr(6)
		[row] = self.rows()
		self.assertEqual(row["requested_qty"], 10)
		self.assertEqual(row["transferred_qty"], 6)
		self.assertEqual(row["pending_qty"], 4)
		self.assertEqual(row["mr_status"], frappe.db.get_value("Material Request", self.mr.name, "status"))

	def test_fully_transferred_request_shows_zero(self):
		self.transfer_against_mr(6)
		self.transfer_against_mr(4)
		rows = self.rows()
		self.assertEqual(len(rows), 2)
		self.assertEqual([r["pending_qty"] for r in rows], [0, 0])

	def test_row_without_request_is_blank(self):
		transfer(self.item, STORE_A, STORE_B, 1)
		[row] = self.rows()
		self.assertIsNone(row.get("requested_qty"))
		self.assertIsNone(row.get("pending_qty"))

	def test_pending_only(self):
		partial = self.transfer_against_mr(6)
		transfer(self.item, STORE_A, STORE_B, 1)
		self.assertEqual([r["stock_entry"] for r in self.rows(pending_only=1)], [partial.name])
		frappe.db.set_value("Material Request", self.mr.name, "status", "Stopped")
		self.assertEqual(self.rows(pending_only=1), [])

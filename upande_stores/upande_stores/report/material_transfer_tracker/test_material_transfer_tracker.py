import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from upande_stores.tests.transfer_tracker_fixtures import (
	COMPANY,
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

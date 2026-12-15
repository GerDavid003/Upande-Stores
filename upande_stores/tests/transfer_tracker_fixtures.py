"""Shared builders for the Material Transfer Tracker / Transit Tracker report tests."""

import frappe
from frappe.utils import flt, today

COMPANY = "Karen Roses"
STORE_A = "General Store Karen - KR"
STORE_B = "General Store Kapkolia - KR"
TRUCK = "Delivery Truck - KR"

COST_CENTER = "Main - KR"

TEST_VEHICLE = "_TEST 001T"
TEST_DRIVER = "Test Driver"

_counter = {"n": 0}


def make_store_item(stock_uom="Nos", uom_conversions=None, item_group="Hardware Items"):
	"""Create a stock item (inside the test rollback) and return its item_code."""
	_counter["n"] += 1
	item_code = f"_TT Item {frappe.generate_hash(length=6)}-{_counter['n']}"
	item = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_code,
			"item_group": item_group,
			"stock_uom": stock_uom,
			"is_stock_item": 1,
			"valuation_rate": 1,
		}
	)
	for uom, factor in (uom_conversions or {}).items():
		item.append("uoms", {"uom": uom, "conversion_factor": factor})
	item.insert(ignore_permissions=True)
	return item_code


def make_rose_item():
	"""Return an existing item in a 'Standard Roses%' item group; skip the test if none."""
	groups = frappe.get_all("Item Group", filters={"name": ("like", "Standard Roses%")}, pluck="name")
	item = (
		frappe.get_all("Item", filters={"item_group": ("in", groups), "disabled": 0}, limit=1, pluck="name")
		if groups
		else []
	)
	if not item:
		import unittest

		raise unittest.SkipTest("No item in a 'Standard Roses%' item group on this site.")
	return item[0]


def make_test_vehicle(plate=TEST_VEHICLE):
	"""Return a Vehicle named `plate`, creating it if missing."""
	if not frappe.db.exists("Vehicle", plate):
		frappe.get_doc(
			{
				"doctype": "Vehicle",
				"license_plate": plate,
				"make": "Test",
				"model": "Test",
				"last_odometer": 1,
				"uom": "Litre",
				"fuel_type": "Diesel",
			}
		).insert(ignore_permissions=True)
	return plate


def _entry(purpose, item_code, qty, s_wh, t_wh, uom=None, posting_date=None, row_extra=None, **header):
	uom = uom or frappe.db.get_value("Item", item_code, "stock_uom")
	stock_uom = frappe.db.get_value("Item", item_code, "stock_uom")
	factor = 1
	if uom != stock_uom:
		factor = flt(
			frappe.db.get_value("UOM Conversion Detail", {"parent": item_code, "uom": uom}, "conversion_factor")
		)
	row = {
		"item_code": item_code,
		"qty": qty,
		"uom": uom,
		"stock_uom": stock_uom,
		"conversion_factor": factor or 1,
		"basic_rate": 1,
		"allow_zero_valuation_rate": 1,
		"cost_center": COST_CENTER,
	}
	if s_wh:
		row["s_warehouse"] = s_wh
	if t_wh:
		row["t_warehouse"] = t_wh
	if row_extra:
		row.update(row_extra)
	if header.get("add_to_transit"):
		# Add to Transit entries require transport details; default them unless the test sets them.
		header.setdefault("custom_driver_name", TEST_DRIVER)
		if "custom_vehicle" not in header:
			header["custom_vehicle"] = make_test_vehicle()
	doc = {
		"doctype": "Stock Entry",
		"purpose": purpose,
		"stock_entry_type": purpose,
		"company": COMPANY,
		"posting_date": posting_date or today(),
		"set_posting_time": 1,
		"items": [row],
	}
	doc.update(header)
	return frappe.get_doc(doc)


def receive_stock(item_code, warehouse, qty, posting_date=None):
	se = _entry("Material Receipt", item_code, qty, None, warehouse, posting_date=posting_date)
	se.insert(ignore_permissions=True)
	se.submit()
	return se.name


def transfer(
	item_code,
	s_wh,
	t_wh,
	qty,
	uom=None,
	add_to_transit=0,
	posting_date=None,
	submit=True,
	row_extra=None,
	**header,
):
	se = _entry(
		"Material Transfer",
		item_code,
		qty,
		s_wh,
		t_wh,
		uom=uom,
		posting_date=posting_date,
		row_extra=row_extra,
		add_to_transit=add_to_transit,
		**header,
	)
	se.insert(ignore_permissions=True)
	if submit:
		se.submit()
	return se


def transfer_two_lines(item_code, s_wh, t_wh, qty1, qty2, add_to_transit=1, posting_date=None):
	"""Submit one Material Transfer entry with two lines of the same item."""
	se = _entry(
		"Material Transfer",
		item_code,
		qty1,
		s_wh,
		t_wh,
		posting_date=posting_date,
		add_to_transit=add_to_transit,
	)
	second = se.items[0].as_dict()
	second.pop("name", None)
	second["qty"] = qty2
	se.append("items", second)
	se.insert(ignore_permissions=True)
	se.submit()
	return se

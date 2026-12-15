import frappe
from erpnext.stock.doctype.stock_entry.stock_entry import make_stock_in_entry
from frappe.tests import IntegrationTestCase

from upande_stores.tests.transfer_tracker_fixtures import (
	STORE_A,
	STORE_B,
	TEST_DRIVER,
	TEST_VEHICLE,
	TRUCK,
	make_store_item,
	make_test_vehicle,
	receive_stock,
	transfer,
)


class IntegrationTestTransitDriverVehicle(IntegrationTestCase):
	def setUp(self):
		self.item = make_store_item()
		receive_stock(self.item, STORE_A, 100)
		make_test_vehicle()

	def _dispatch(self, **header):
		return transfer(self.item, STORE_A, TRUCK, 10, add_to_transit=1, **header)

	def _receipt(self, send, **header):
		receipt = frappe.get_doc(make_stock_in_entry(send.name))
		for row in receipt.items:
			row.t_warehouse = STORE_B
		receipt.update(header)
		receipt.insert(ignore_permissions=True)
		return receipt

	def test_add_to_transit_requires_driver_and_vehicle(self):
		for header in (
			{"custom_driver_name": "", "custom_vehicle": ""},
			{"custom_driver_name": TEST_DRIVER, "custom_vehicle": ""},
			{"custom_driver_name": "", "custom_vehicle": TEST_VEHICLE},
			{"custom_driver_name": "   ", "custom_vehicle": TEST_VEHICLE},
		):
			with self.subTest(header=header), self.assertRaises(frappe.ValidationError):
				transfer(self.item, STORE_A, TRUCK, 1, add_to_transit=1, submit=False, **header)

	def test_plain_transfer_needs_nothing(self):
		se = transfer(self.item, STORE_A, STORE_B, 1)
		self.assertEqual(se.docstatus, 1)
		self.assertFalse(se.get("custom_driver_name"))

	def test_driver_name_is_stripped(self):
		send = self._dispatch(custom_driver_name="  John Doe ", custom_vehicle=TEST_VEHICLE)
		self.assertEqual(frappe.db.get_value("Stock Entry", send.name, "custom_driver_name"), "John Doe")

	def test_end_transit_copies_from_dispatch(self):
		send = self._dispatch(custom_driver_name=TEST_DRIVER, custom_vehicle=TEST_VEHICLE)
		receipt = self._receipt(send)
		self.assertEqual(receipt.custom_driver_name, TEST_DRIVER)
		self.assertEqual(receipt.custom_vehicle, TEST_VEHICLE)

	def test_end_transit_overwrites_different_values(self):
		other = make_test_vehicle("_TEST 002T")
		send = self._dispatch(custom_driver_name=TEST_DRIVER, custom_vehicle=TEST_VEHICLE)
		receipt = self._receipt(send, custom_driver_name="Someone Else", custom_vehicle=other)
		self.assertEqual(receipt.custom_driver_name, TEST_DRIVER)
		self.assertEqual(receipt.custom_vehicle, TEST_VEHICLE)

	def test_end_transit_of_blank_dispatch_stays_blank(self):
		send = self._dispatch(custom_driver_name=TEST_DRIVER, custom_vehicle=TEST_VEHICLE)
		# Simulate a dispatch made before this feature existed.
		frappe.db.set_value("Stock Entry", send.name, {"custom_driver_name": "", "custom_vehicle": ""})
		receipt = self._receipt(send, custom_driver_name="Someone Else", custom_vehicle=TEST_VEHICLE)
		self.assertFalse(receipt.custom_driver_name)
		self.assertFalse(receipt.custom_vehicle)

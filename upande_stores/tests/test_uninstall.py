from unittest.mock import call, patch

import frappe
from frappe.tests import IntegrationTestCase

from upande_stores import uninstall

TRANSIT_COLUMNS = [
	call("ALTER TABLE `tabStock Entry` DROP COLUMN `custom_driver_name`"),
	call("ALTER TABLE `tabStock Entry` DROP COLUMN `custom_vehicle`"),
]


class TestUninstallCleanup(IntegrationTestCase):
	"""All destructive calls are mocked: these tests must never really drop anything."""

	def tearDown(self):
		frappe.flags.pop("upande_stores_uninstall_columns", None)

	@patch("frappe.db.sql_ddl")
	@patch("frappe.delete_doc")
	def test_before_uninstall_only_records(self, delete_doc, sql_ddl):
		# Frappe runs before_uninstall even for `bench uninstall-app --dry-run`.
		uninstall.before_uninstall()
		delete_doc.assert_not_called()
		sql_ddl.assert_not_called()
		recorded = frappe.flags.upande_stores_uninstall_columns
		self.assertIn(("Stock Entry", "custom_driver_name"), recorded)
		self.assertIn(("Stock Entry", "custom_vehicle"), recorded)

	@patch("frappe.db.commit")
	@patch("frappe.db.sql_ddl")
	@patch("frappe.delete_doc")
	def test_after_uninstall_dry_run_is_noop(self, delete_doc, sql_ddl, commit):
		uninstall.before_uninstall()
		with patch.object(uninstall, "_app_installed", return_value=True):
			uninstall.after_uninstall()
		delete_doc.assert_not_called()
		sql_ddl.assert_not_called()

	@patch("frappe.db.commit")
	@patch("frappe.db.sql_ddl")
	@patch("frappe.delete_doc")
	def test_after_uninstall_drops_transit_columns(self, delete_doc, sql_ddl, commit):
		uninstall.before_uninstall()
		with patch.object(uninstall, "_app_installed", return_value=False):
			uninstall.after_uninstall()
		sql_ddl.assert_has_calls(TRANSIT_COLUMNS, any_order=True)

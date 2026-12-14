import json

import frappe
from frappe.desk.notifications import get_internal_links
from frappe.tests import IntegrationTestCase

from upande_stores.api.ppe import create_bulk_ppe_material_request, create_bulk_ppe_purchase_request
from upande_stores.patches.v1 import backfill_material_request_ppe_assignments
from upande_stores.tests.test_helpers import (
	get_test_employees,
	get_test_farm_and_business_unit,
	make_ppe_item,
)

TABLE = "custom_ppe_assignments"


class IntegrationTestMaterialRequestPPEConnections(IntegrationTestCase):
	"""The Material Request Connections tab lists Employee PPE Assignments
	from the MR's own custom_ppe_assignments table, so issue MRs and purchase
	MRs both show their assignments (an Employee PPE Assignment references
	them through two different fields, and a connection can follow only one)."""

	def setUp(self):
		employees = get_test_employees(count=1)
		if not employees:
			self.skipTest("Need at least 1 Active Employee record on this site.")
		self.employee = employees[0]
		self.farm, self.business_unit = get_test_farm_and_business_unit()
		if not self.farm or not self.business_unit:
			self.skipTest("Need at least one Farm and one Business Unit record on this site.")

	def _inactive_assignment(self):
		return frappe.get_doc(
			{
				"doctype": "Employee PPE Assignment",
				"employee": self.employee,
				"item_code": make_ppe_item(),
				"quantity": 1,
				"company": "_Test Company",
				"farm": self.farm,
				"business_unit": self.business_unit,
				"issue_date": "2026-01-01",
				"lifespan_months": 6,
				"status": "Inactive",
				"last_inspection_status": "Lost",
			}
		).insert(ignore_permissions=True)

	def _ppe_links(self):
		return frappe.get_meta("Material Request").get_dashboard_data()

	def test_dashboard_reads_assignments_from_the_mr_table(self):
		data = self._ppe_links()
		self.assertEqual(
			data.internal_links.get("Employee PPE Assignment"), [TABLE, "employee_ppe_assignment"]
		)
		ppe_groups = [g for g in data.transactions if "Employee PPE Assignment" in g.get("items", [])]
		self.assertEqual(len(ppe_groups), 1)

	def test_dashboard_keeps_erpnext_internal_links(self):
		self.assertIn("Sales Order", self._ppe_links().internal_links)

	def test_purchase_request_connection_lists_its_assignment(self):
		assignment = self._inactive_assignment()
		create_bulk_ppe_material_request(json.dumps([assignment.name]))
		pr_name = create_bulk_ppe_purchase_request(json.dumps([assignment.name]))

		found = get_internal_links(
			frappe.get_doc("Material Request", pr_name),
			[TABLE, "employee_ppe_assignment"],
			"Employee PPE Assignment",
		)
		self.assertEqual(found["names"], [assignment.name])

	def test_backfill_restores_missing_rows_and_is_idempotent(self):
		assignment = self._inactive_assignment()
		mr_name = create_bulk_ppe_material_request(json.dumps([assignment.name]))
		pr_name = create_bulk_ppe_purchase_request(json.dumps([assignment.name]))

		# Simulate MRs created before the table existed.
		frappe.db.delete("Material Request PPE Assignment", {"parent": ["in", [mr_name, pr_name]]})

		backfill_material_request_ppe_assignments.execute()
		backfill_material_request_ppe_assignments.execute()

		for name in (mr_name, pr_name):
			rows = frappe.get_all(
				"Material Request PPE Assignment",
				filters={"parent": name, "parenttype": "Material Request", "parentfield": TABLE},
				pluck="employee_ppe_assignment",
			)
			self.assertEqual(rows, [assignment.name], name)

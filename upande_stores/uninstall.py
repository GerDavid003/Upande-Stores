"""Uninstall-time cleanup for upande_stores-owned doctype customizations.

Installing this app (or running `bench migrate` while it's installed) adds
its Custom Fields/Property Setters via the custom/*.json Customize-Form-
export sync, which is an upsert-only mechanism -- it never removes anything.
So the reverse direction (uninstalling the app removes what it added) has to
be done explicitly here, keyed on the "Upande Stores" module tag every
customization in this app's custom/*.json files carries.

Frappe runs before_uninstall AND after_uninstall even for
`bench uninstall-app --dry-run` (and skips the backup), and ALTER TABLE commits
implicitly. So before_uninstall only records what to clean, and after_uninstall
does the destructive work only once the app is really gone from installed apps.
Deleting a Custom Field record leaves its DB column behind, so columns are
dropped explicitly.
"""

import json

import frappe

MODULE = "Upande Stores"
APP = "upande_stores"


def before_uninstall():
	"""Record the custom columns to drop. Performs NO writes and NO DDL."""
	frappe.flags.upande_stores_uninstall_columns = [
		(cf.dt, cf.fieldname)
		for cf in frappe.get_all("Custom Field", filters={"module": MODULE}, fields=["dt", "fieldname"])
	]


def _app_installed():
	# get_global goes through the defaults cache, which remove_from_installed_apps clears
	# during a real uninstall, so this reflects the post-removal state.
	return APP in json.loads(frappe.db.get_global("installed_apps") or "[]")


def after_uninstall():
	"""Remove this app's customizations once it is really uninstalled (no-op for a dry run)."""
	if _app_installed():
		return

	for name in frappe.get_all("Custom Field", filters={"module": MODULE}, pluck="name"):
		frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)

	for name in frappe.get_all("Property Setter", filters={"module": MODULE}, pluck="name"):
		frappe.delete_doc("Property Setter", name, ignore_permissions=True, force=True)

	for dt, fieldname in frappe.flags.pop("upande_stores_uninstall_columns", None) or []:
		_drop_column(dt, fieldname)
		frappe.clear_cache(doctype=dt)

	# remove_app commits before after_uninstall and bench ends without a commit.
	frappe.db.commit()  # nosemgrep
	frappe.clear_cache()


def _drop_column(doctype, fieldname):
	meta = frappe.get_meta(doctype)
	if meta.issingle or meta.is_virtual:
		return
	# Skip if a standard (non-custom) field still owns this column.
	if frappe.db.exists("DocField", {"parent": doctype, "fieldname": fieldname}):
		return
	if frappe.db.has_column(doctype, fieldname):
		frappe.db.sql_ddl(f"ALTER TABLE `tab{doctype}` DROP COLUMN `{fieldname}`")

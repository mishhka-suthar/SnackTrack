import frappe
from frappe import _


def before_install():
	"""Fail early, with a clear message, if ERPNext is not available on this bench."""
	try:
		import erpnext  # noqa: F401
	except ImportError:
		frappe.throw(
			_("SnackTrack needs ERPNext. Run 'bench get-app erpnext --branch version-16' first.")
		)


def after_install():
	"""Give a fresh site sensible defaults. Only sets values that are missing."""
	if not frappe.db.get_single_value("SnackTrack Settings", "buying_price_list"):
		if frappe.db.exists("Price List", "Standard Buying"):
			frappe.db.set_single_value("SnackTrack Settings", "buying_price_list", "Standard Buying")
	if not frappe.db.get_single_value("SnackTrack Settings", "lock_after_days"):
		frappe.db.set_single_value("SnackTrack Settings", "lock_after_days", 7)
	ensure_link_permissions()
	seed_quick_add_items()


LINK_ONLY_DOCTYPES = ("Supplier", "Employee")
SNACKTRACK_ROLES = ("SnackTrack User", "SnackTrack Manager", "SnackTrack Viewer")


def ensure_link_permissions():
	"""Let SnackTrack roles pick a Supplier or Employee in a link field without being able to open those records.

	Uses Frappe's 'select' permission, which allows link search only. Safe to run repeatedly.
	"""
	from frappe.permissions import add_permission, update_permission_property

	for doctype in LINK_ONLY_DOCTYPES:
		for role in SNACKTRACK_ROLES:
			if not frappe.db.exists("Role", role):
				continue
			add_permission(doctype, role, 0)
			update_permission_property(doctype, role, 0, "select", 1)
			# add_permission creates a plain row; make sure it grants nothing beyond 'select'
			update_permission_property(doctype, role, 0, "read", 0)


DEFAULT_QUICK_ADD = ["Tea", "Coffee", "Sandwich", "Water"]


def seed_quick_add_items():
	"""Add the four starter quick-add buttons when the table is empty."""
	settings = frappe.get_single("SnackTrack Settings")
	if settings.get("quick_add_items"):
		return
	for label in DEFAULT_QUICK_ADD:
		settings.append("quick_add_items", {"label": label, "keyword": label})
	settings.flags.ignore_permissions = True
	settings.save()

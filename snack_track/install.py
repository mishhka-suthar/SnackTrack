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
	seed_quick_add_items()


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

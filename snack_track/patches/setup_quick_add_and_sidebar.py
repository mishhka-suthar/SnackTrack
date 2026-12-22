import frappe

from snack_track.install import seed_quick_add_items

# (label, type, link_type, link_to, icon)
ENTRIES = [
	("SnackTrack", "Workspace", "SnackTrack", "layout-dashboard"),
	("Daily Log", "DocType", "Daily Refreshment Log", "coffee"),
	("Order Template", "DocType", "Refreshment Order Template", "layers"),
	("Summary Report", "Report", "Daily Refreshment Summary", "chart-bar"),
	("Settings", "DocType", "SnackTrack Settings", "settings"),
]


def execute():
	"""Seed quick-add buttons and create the SnackTrack sidebar. Safe to run twice."""
	seed_quick_add_items()
	if frappe.db.exists("Sidebar", "SnackTrack"):
		return
	doc = frappe.get_doc({"doctype": "Sidebar", "title": "SnackTrack", "module": "SnackTrack"})
	for label, link_type, link_to, icon in ENTRIES:
		doc.append("items", {"label": label, "type": "Link", "link_type": link_type,
			"link_to": link_to, "icon": icon})
	doc.flags.ignore_permissions = True
	doc.insert()
	frappe.clear_cache()

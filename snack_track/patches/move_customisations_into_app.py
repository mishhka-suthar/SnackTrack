import frappe

DOCTYPE = "Daily Refreshment Log"


def execute():
	"""The Client Script and Property Setters that used to carry this behaviour are now part of the app.

	Remove them so the site no longer has a second, drifting copy (one of them set a stale default supplier).
	"""
	frappe.db.delete("Client Script", {"name": "daily_refreshment_log", "dt": DOCTYPE})
	frappe.db.delete("Property Setter", {"doc_type": DOCTYPE})
	frappe.clear_cache(doctype=DOCTYPE)

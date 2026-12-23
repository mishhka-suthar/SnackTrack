import frappe


def execute():
	"""Fill Item Name on existing Daily Refreshment Item rows."""
	frappe.reload_doc("snacktrack", "doctype", "daily_refreshment_item")
	frappe.db.sql(
		"""
		update `tabDaily Refreshment Item` r
		join `tabItem` i on i.name = r.item
		set r.item_name = i.item_name
		where ifnull(r.item_name, '') = ''
		"""
	)

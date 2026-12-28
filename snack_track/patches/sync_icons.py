import frappe

from snack_track.patches.setup_quick_add_and_sidebar import ENTRIES

LOGO = "/assets/snack_track/images/snacktrack-logo-retro.png"


def execute():
	"""Set the sidebar icons and app logo on sites where those records existed before the app defined them."""
	if frappe.db.exists("Sidebar", "SnackTrack"):
		doc = frappe.get_doc("Sidebar", "SnackTrack")
		for label, link_type, link_to, icon in ENTRIES:
			rows = [r for r in doc.items if r.link_type == link_type and r.link_to == link_to]
			if not rows:
				rows = [doc.append("items", {"label": label, "type": "Link", "link_type": link_type, "link_to": link_to})]
			for row in rows:
				row.icon = icon
		doc.flags.ignore_permissions = True
		doc.save()

	for name in frappe.get_all("Desktop Icon", filters={"app": "snack_track"}, pluck="name"):
		frappe.db.set_value("Desktop Icon", name, "logo_url", LOGO)
	frappe.clear_cache()

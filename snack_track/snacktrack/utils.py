import frappe

# Roles that may see every log. Anyone else (SnackTrack User) only sees logs they created.
FULL_ACCESS_ROLES = {"System Manager", "SnackTrack Manager", "SnackTrack Viewer"}


def restricted_owner():
	"""Return the user whose logs a report may show, or None when the user may see all logs."""
	if FULL_ACCESS_ROLES & set(frappe.get_roles()):
		return None
	return frappe.session.user

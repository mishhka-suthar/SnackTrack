# Copyright (c) 2026, Mishhka and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt, get_first_day, get_last_day, nowdate


class SnackTrackSettings(Document):
	def validate(self):
		from snack_track.snacktrack.tasks import get_invalid_recipients

		bad = get_invalid_recipients(self.notification_recipients or '')
		if bad:
			frappe.throw(frappe._("Invalid email address in Notification Recipients: {0}").format(", ".join(bad)))


@frappe.whitelist()
def get_default_supplier():
	frappe.has_permission("Daily Refreshment Log", "create", throw=True)
	supplier = frappe.db.get_single_value("SnackTrack Settings", "default_supplier")
	if supplier and frappe.db.exists("Supplier", supplier):
		return supplier
	return None


@frappe.whitelist()
def get_budget_status():
	frappe.has_permission("SnackTrack Settings", "read", throw=True)
	settings = frappe.get_single("SnackTrack Settings")
	month_start = get_first_day(nowdate())
	month_end = get_last_day(nowdate())

	spent = frappe.db.sql(
		"""
		select sum(total_amount) as total
		from `tabDaily Refreshment Log`
		where date between %(month_start)s and %(month_end)s
		""",
		{"month_start": month_start, "month_end": month_end},
		as_dict=1,
	)

	used = flt(spent[0].total) if spent else 0
	budget = flt(settings.monthly_budget)

	return {
		"budget": budget,
		"used": used,
		"remaining": budget - used,
	}


@frappe.whitelist()
def send_test_email():
	"""Send a short test message to the configured notification recipients."""
	frappe.only_for(("System Manager", "SnackTrack Manager"))
	from snack_track.snacktrack.tasks import get_notification_recipients

	recipients = get_notification_recipients()
	if not recipients:
		frappe.throw(frappe._("Add at least one email address under Notification Recipients first."))
	frappe.sendmail(
		recipients=recipients,
		subject=frappe._("SnackTrack test email"),
		message=frappe._("This is a test message from SnackTrack. Reminders and summaries will reach this address."),
		now=True,
	)
	return len(recipients)

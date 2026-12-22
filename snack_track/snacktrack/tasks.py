import frappe
from frappe import _
from frappe.utils import add_days, escape_html, format_date, fmt_money, getdate, nowdate, validate_email_address

def get_notification_recipients(raw=None):
	if raw is None:
		raw = frappe.db.get_single_value("SnackTrack Settings", "notification_recipients") or ""
	return [e.strip() for e in raw.replace("\n", ",").split(",") if e.strip()]


def get_invalid_recipients(raw=None):
	return [e for e in get_notification_recipients(raw) if not validate_email_address(e)]


def _currency():
	company = frappe.defaults.get_global_default("company")
	return frappe.get_cached_value("Company", company, "default_currency") if company else None


def _is_holiday(date):
	company = frappe.defaults.get_global_default("company")
	holiday_list = frappe.get_cached_value("Company", company, "default_holiday_list") if company else None
	if not holiday_list:
		return False
	from erpnext.setup.doctype.holiday_list.holiday_list import is_holiday

	return bool(is_holiday(holiday_list, date))


def _send(**kwargs):
	try:
		frappe.sendmail(**kwargs)
	except Exception:
		frappe.log_error(title="SnackTrack email failed")


def _hour_of(value, default):
	"""Hour (0-23) of a Time field value such as '16:00:00' or a timedelta."""
	from frappe.utils import get_time

	try:
		return get_time(value or default).hour
	except Exception:
		return get_time(default).hour


def _once(key):
	"""True the first time `key` is seen today. Stops a repeated scheduler run from sending twice."""
	cache = frappe.cache()
	if cache.get_value(key):
		return False
	cache.set_value(key, 1, expires_in_sec=86400)
	return True


def run_scheduled_emails():
	"""Hourly: send the missing-log reminder and the weekly summary when their configured hour arrives."""
	from frappe.utils import now_datetime

	now = now_datetime()
	settings = frappe.get_single("SnackTrack Settings")
	today = now.date().isoformat()

	if now.weekday() < 5 and now.hour == _hour_of(settings.reminder_time, "16:00:00"):
		if _once(f"snacktrack_reminder_{today}"):
			send_missing_log_reminder()

	day = (settings.summary_day or "Monday")
	if now.strftime("%A") == day and now.hour == _hour_of(settings.summary_time, "09:00:00"):
		if _once(f"snacktrack_summary_{today}"):
			send_weekly_summary()


def send_missing_log_reminder():
	recipients = get_notification_recipients()
	if not recipients:
		return

	today = nowdate()
	if _is_holiday(today):
		return

	supplier = frappe.db.get_single_value("SnackTrack Settings", "default_supplier")
	exists = frappe.db.sql(
		"""
		select name
		from `tabDaily Refreshment Log`
		where date = %(today)s
			and (%(supplier)s = '' or supplier = %(supplier)s)
		limit 1
		""",
		{"today": today, "supplier": supplier or ""},
		as_dict=1,
	)

	if exists:
		return

	_send(
		recipients=[e for e in recipients if validate_email_address(e)],
		subject=_("No Daily Refreshment Log recorded for {0}").format(format_date(today)),
		message=_(
			"No Daily Refreshment Log has been created for {0} yet. Please log today's order or "
			"confirm none was placed."
		).format(format_date(today)),
	)


def send_weekly_summary():
	recipients = get_notification_recipients()
	if not recipients:
		return

	today = getdate()
	week_start = add_days(today, -7)
	week_end = add_days(today, -1)

	logs = frappe.db.sql(
		"""
		select name, total_amount
		from `tabDaily Refreshment Log`
		where date between %(week_start)s and %(week_end)s
		""",
		{"week_start": week_start, "week_end": week_end},
		as_dict=1,
	)

	total_spend = sum(row.total_amount or 0 for row in logs)
	total_logs = len(logs)

	top_items = []
	if logs:
		top_items = frappe.db.sql(
			"""
			select item.item as item, sum(item.qty) as total_qty
			from `tabDaily Refreshment Item` item
			inner join `tabDaily Refreshment Log` log on log.name = item.parent
			where log.date between %(week_start)s and %(week_end)s
			group by item.item
			order by total_qty desc
			limit 5
			""",
			{"week_start": week_start, "week_end": week_end},
			as_dict=1,
		)

	items_html = "".join(f"<li>{escape_html(row.item)} ({row.total_qty})</li>" for row in top_items) or "<li>No items ordered</li>"

	message = f"""
		<p>{_("Weekly SnackTrack summary for")} {format_date(week_start)} - {format_date(week_end)}:</p>
		<ul>
			<li>{_("Total Spend")}: {fmt_money(total_spend, currency=_currency())}</li>
			<li>{_("Number of Logs")}: {total_logs}</li>
		</ul>
		<p>{_("Top Items")}:</p>
		<ul>{items_html}</ul>
	"""

	_send(
		recipients=[e for e in recipients if validate_email_address(e)],
		subject=_("SnackTrack Weekly Summary: {0} - {1}").format(
			format_date(week_start), format_date(week_end)
		),
		message=message,
	)

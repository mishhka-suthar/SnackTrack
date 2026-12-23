# Copyright (c) 2026, Mishhka and Contributors
# See license.txt

"""Plain unittest tests. They build their own data and roll back after each test, so
they are safe on a site that already has real logs."""

import unittest
from unittest.mock import patch

import frappe
from frappe.utils import add_days, getdate, nowdate

from snack_track.snacktrack.doctype.daily_refreshment_log import daily_refreshment_log as drl
from snack_track.snacktrack.doctype.snacktrack_settings import snacktrack_settings as st
from snack_track.snacktrack import tasks

TEST_DATE = "2021-03-10"


def make_supplier(name):
	group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name") or "All Supplier Groups"
	return frappe.get_doc(
		{"doctype": "Supplier", "supplier_name": name, "supplier_group": group}
	).insert(ignore_permissions=True)


def make_item(code, item_group="All Item Groups", disabled=0):
	return frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": code,
			"item_group": item_group,
			"stock_uom": "Nos",
			"is_stock_item": 0,
			"disabled": disabled,
		}
	).insert(ignore_permissions=True)


def make_log(supplier, rows, date=TEST_DATE, insert=True):
	doc = frappe.get_doc(
		{
			"doctype": "Daily Refreshment Log",
			"date": date,
			"naming_series": "ST-",
			"order_by": "EMP-TEST",
			"supplier": supplier,
			"items": [{"item": i, "qty": q, "rate": r} for i, q, r in rows],
		}
	)
	doc.flags.ignore_links = True  # order_by points at an Employee the test does not create
	return doc.insert(ignore_permissions=True) if insert else doc


class TestDailyRefreshmentLog(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.supplier = make_supplier("ZZ Test Supplier").name
		self.other_supplier = make_supplier("ZZ Other Supplier").name
		self.tea = make_item("ZZ-TEA").name
		self.coffee = make_item("ZZ-COFFEE").name

	def tearDown(self):
		frappe.db.rollback()

	def test_totals_are_calculated(self):
		log = make_log(self.supplier, [(self.tea, 2, 10), (self.coffee, 3, 5.5)])
		self.assertEqual(log.total_qty, 5)
		self.assertAlmostEqual(log.total_amount, 36.5)
		self.assertAlmostEqual(log.items[1].amount, 16.5)

	def test_duplicate_same_supplier_and_date_is_blocked(self):
		make_log(self.supplier, [(self.tea, 1, 10)])
		with self.assertRaises(frappe.ValidationError):
			make_log(self.supplier, [(self.coffee, 1, 10)])

	def test_same_date_other_supplier_is_allowed(self):
		make_log(self.supplier, [(self.tea, 1, 10)])
		other = make_log(self.other_supplier, [(self.tea, 1, 10)])
		self.assertTrue(other.name)

	def test_same_log_can_be_saved_again(self):
		log = make_log(self.supplier, [(self.tea, 1, 10)])
		log.items[0].qty = 4
		log.save(ignore_permissions=True)
		self.assertEqual(log.total_qty, 4)

	def test_zero_rate_row_warns_but_saves(self):
		log = make_log(self.supplier, [(self.tea, 1, 0)])
		self.assertEqual(log.total_amount, 0)

	def test_allowed_item_group_blocks_other_groups(self):
		group = frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": "ZZ Snacks", "parent_item_group": "All Item Groups"}
		).insert(ignore_permissions=True)
		make_item("ZZ-OK", item_group=group.name)
		frappe.db.set_single_value("SnackTrack Settings", "allowed_item_group", group.name)
		self.assertTrue(make_log(self.supplier, [("ZZ-OK", 1, 5)]).name)
		with self.assertRaises(frappe.ValidationError):
			make_log(self.other_supplier, [(self.tea, 1, 5)])

	def test_no_allowed_group_means_no_restriction(self):
		frappe.db.set_single_value("SnackTrack Settings", "allowed_item_group", "")
		self.assertTrue(make_log(self.supplier, [(self.tea, 1, 5)]).name)

	def test_previous_day_items_returns_latest_log_of_that_supplier(self):
		make_log(self.supplier, [(self.tea, 1, 10)], date="2021-03-08")
		make_log(self.supplier, [(self.coffee, 2, 20)], date="2021-03-09")
		make_log(self.other_supplier, [(self.tea, 9, 99)], date="2021-03-09")
		rows = drl.get_previous_day_items(self.supplier)
		self.assertEqual([r.item for r in rows], [self.coffee])

	def test_previous_day_items_ignores_current_log(self):
		first = make_log(self.supplier, [(self.tea, 1, 10)], date="2021-03-08")
		current = make_log(self.supplier, [(self.coffee, 2, 20)], date="2021-03-09")
		rows = drl.get_previous_day_items(self.supplier, current_log=current.name)
		self.assertEqual([r.item for r in rows], [self.tea])
		self.assertTrue(first.name)

	def test_previous_day_items_with_no_history_is_empty(self):
		self.assertEqual(drl.get_previous_day_items(self.supplier), [])

	def test_template_items(self):
		template = frappe.get_doc(
			{
				"doctype": "Refreshment Order Template",
				"template_name": "ZZ Template",
				"supplier": self.supplier,
				"items": [{"item": self.tea, "qty": 3, "rate": 4}],
			}
		)
		template.flags.ignore_links = True
		template.insert(ignore_permissions=True)
		rows = drl.get_template_items(template.name)
		self.assertEqual((rows[0].item, rows[0].qty, rows[0].rate), (self.tea, 3, 4))

	def test_search_skips_disabled_items(self):
		make_item("ZZ-OLD-TEA", disabled=1)
		names = [r.name for r in drl.search_items_by_keyword("ZZ-")]
		self.assertIn(self.tea, names)
		self.assertNotIn("ZZ-OLD-TEA", names)

	def test_search_with_no_match_is_empty(self):
		self.assertEqual(drl.search_items_by_keyword("no-such-item-xyz"), [])

	def test_search_treats_wildcards_as_data(self):
		self.assertEqual(drl.search_items_by_keyword("'; drop table tabItem; --"), [])

	def _price(self, item, price_list, rate):
		if not frappe.db.exists("Price List", price_list):
			frappe.get_doc(
				{"doctype": "Price List", "price_list_name": price_list, "buying": 1,
				 "currency": frappe.db.get_default("currency") or "INR", "enabled": 1}
			).insert(ignore_permissions=True)
		frappe.get_doc(
			{"doctype": "Item Price", "item_code": item, "price_list": price_list,
			 "price_list_rate": rate, "buying": 1}
		).insert(ignore_permissions=True)

	def test_buying_rate_is_zero_without_a_price(self):
		self.assertEqual(drl.get_standard_buying_rate(self.tea), 0)

	def test_buying_rate_uses_the_configured_price_list(self):
		self._price(self.tea, "ZZ Office Prices", 12.5)
		frappe.db.set_single_value("SnackTrack Settings", "buying_price_list", "ZZ Office Prices")
		self.assertEqual(drl.get_standard_buying_rate(self.tea), 12.5)
		frappe.db.set_single_value("SnackTrack Settings", "buying_price_list", "ZZ Missing List")
		self.assertEqual(drl.get_standard_buying_rate(self.tea), 0)

	def test_budget_status_counts_this_month_only(self):
		frappe.db.set_single_value("SnackTrack Settings", "monthly_budget", 1000)
		before = st.get_budget_status()["used"]
		make_log(self.supplier, [(self.tea, 2, 50)], date=nowdate())
		make_log(self.other_supplier, [(self.tea, 100, 100)], date=add_days(nowdate(), -62))
		status = st.get_budget_status()
		self.assertEqual(status["used"] - before, 100)
		self.assertEqual(status["remaining"], 1000 - status["used"])

	def test_quick_add_items_default_keyword_is_label(self):
		settings = frappe.get_single("SnackTrack Settings")
		settings.set("quick_add_items", [{"label": "ZZ Juice"}, {"label": "ZZ Cake", "keyword": "gateau"}])
		settings.save(ignore_permissions=True)
		self.assertEqual(
			drl.get_quick_add_items(),
			[{"label": "ZZ Juice", "keyword": "ZZ Juice"}, {"label": "ZZ Cake", "keyword": "gateau"}],
		)


class TestScheduledEmails(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value("SnackTrack Settings", "default_supplier", None)

	def tearDown(self):
		frappe.db.rollback()

	def test_recipients_are_parsed_from_commas_and_new_lines(self):
		frappe.db.set_single_value(
			"SnackTrack Settings", "notification_recipients", "a@example.com, b@example.com\nc@example.com\n\n"
		)
		self.assertEqual(
			tasks.get_notification_recipients(), ["a@example.com", "b@example.com", "c@example.com"]
		)

	def test_no_recipients_sends_nothing(self):
		frappe.db.set_single_value("SnackTrack Settings", "notification_recipients", "")
		with patch.object(frappe, "sendmail") as sendmail:
			tasks.send_missing_log_reminder()
			tasks.send_weekly_summary()
		sendmail.assert_not_called()

	def _recipient(self):
		frappe.db.set_single_value("SnackTrack Settings", "notification_recipients", "a@example.com")

	def test_reminder_is_sent_when_no_log_exists_today(self):
		self._recipient()
		with patch.object(tasks, "nowdate", return_value="2021-06-02"), patch.object(
			frappe, "sendmail"
		) as sendmail:
			tasks.send_missing_log_reminder()
		self.assertEqual(sendmail.call_args.kwargs["recipients"], ["a@example.com"])

	def test_reminder_is_skipped_when_a_log_exists_today(self):
		self._recipient()
		supplier = make_supplier("ZZ Reminder Supplier").name
		make_log(supplier, [(make_item("ZZ-R").name, 1, 5)], date="2021-06-02")
		with patch.object(tasks, "nowdate", return_value="2021-06-02"), patch.object(
			frappe, "sendmail"
		) as sendmail:
			tasks.send_missing_log_reminder()
		sendmail.assert_not_called()

	def test_weekly_summary_with_no_logs_still_sends(self):
		self._recipient()
		with patch.object(tasks, "getdate", return_value=getdate("2021-06-09")), patch.object(
			frappe, "sendmail"
		) as sendmail:
			tasks.send_weekly_summary()
		self.assertEqual(sendmail.call_count, 1)
		self.assertIn("No items ordered", sendmail.call_args.kwargs["message"])


class TestEntryRules(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.supplier = make_supplier("ZZ Rules Supplier").name
		self.tea = make_item("ZZ-RULE-TEA").name

	def tearDown(self):
		frappe.db.rollback()

	def _log(self, items, date="2021-03-10"):
		return make_log(self.supplier, items, date=date)

	def test_empty_log_blocked(self):
		with self.assertRaisesRegex(frappe.ValidationError, "at least one item"):
			self._log([])

	def test_zero_and_negative_qty_blocked(self):
		for qty in (0, -2):
			with self.assertRaisesRegex(frappe.ValidationError, "greater than 0"):
				self._log([(self.tea, qty, 10)])

	def test_negative_rate_blocked(self):
		with self.assertRaisesRegex(frappe.ValidationError, "negative"):
			self._log([(self.tea, 1, -5)])

	def test_duplicate_item_rows_blocked(self):
		with self.assertRaisesRegex(frappe.ValidationError, "already listed"):
			self._log([(self.tea, 1, 10), (self.tea, 2, 10)])

	def test_future_date_blocked(self):
		with self.assertRaisesRegex(frappe.ValidationError, "future"):
			self._log([(self.tea, 1, 10)], date="2099-01-01")

	def test_fractional_qty_kept(self):
		log = self._log([(self.tea, 1.5, 10)])
		self.assertEqual(log.total_qty, 1.5)
		self.assertEqual(log.total_amount, 15)

	def test_search_respects_allowed_group(self):
		inside = make_item("ZZ-RULE-IN", item_group="Products")
		outside = make_item("ZZ-RULE-OUT", item_group="Raw Material")
		frappe.db.set_single_value("SnackTrack Settings", "allowed_item_group", "Products")
		names = {r.name for r in drl.search_items_by_keyword("ZZ-RULE")}
		self.assertIn(inside.name, names)
		self.assertNotIn(outside.name, names)

	def test_copied_rows_use_current_price(self):
		frappe.db.set_single_value("SnackTrack Settings", "buying_price_list", "Standard Buying")
		frappe.get_doc({"doctype": "Item Price", "item_code": self.tea, "price_list": "Standard Buying",
			"price_list_rate": 25, "buying": 1}).insert(ignore_permissions=True)
		self._log([(self.tea, 1, 10)], date="2021-03-08")
		rows = drl.get_previous_day_items(self.supplier)
		self.assertEqual(rows[0]["rate"], 25)


class TestPolicies(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.supplier = make_supplier("ZZ Policy Supplier").name
		self.tea = make_item("ZZ-POL-TEA").name

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_multiple_logs_allowed_when_enabled(self):
		make_log(self.supplier, [(self.tea, 1, 10)])
		frappe.db.set_single_value("SnackTrack Settings", "allow_multiple_logs", 1)
		make_log(self.supplier, [(self.tea, 2, 10)])  # no error
		frappe.db.set_single_value("SnackTrack Settings", "allow_multiple_logs", 0)
		with self.assertRaisesRegex(frappe.ValidationError, "already exists"):
			make_log(self.supplier, [(self.tea, 3, 10)])

	def test_old_logs_lock_for_non_managers(self):
		log = make_log(self.supplier, [(self.tea, 1, 10)], date=add_days(nowdate(), -10))
		frappe.db.set_single_value("SnackTrack Settings", "lock_after_days", 3)
		log = frappe.get_doc("Daily Refreshment Log", log.name)
		log.flags.ignore_links = True
		log.items[0].qty = 5
		log.save()  # Administrator is a System Manager: allowed
		user = "zz-locktest@example.com"
		frappe.get_doc({"doctype": "User", "email": user, "first_name": "ZZ",
			"roles": [{"role": "SnackTrack User"}]}).insert(ignore_permissions=True)
		frappe.set_user(user)
		log = frappe.get_doc("Daily Refreshment Log", log.name)
		log.flags.ignore_links = True
		log.items[0].qty = 6
		with self.assertRaisesRegex(frappe.ValidationError, "locked"):
			log.save(ignore_permissions=True)

	def test_invalid_recipient_rejected(self):
		doc = frappe.get_doc("SnackTrack Settings")
		doc.notification_recipients = "ok@example.com, not-an-email"
		with self.assertRaisesRegex(frappe.ValidationError, "not-an-email"):
			doc.save()

	def test_weekly_email_escapes_item_and_skips_bad_recipients(self):
		frappe.db.set_single_value("SnackTrack Settings", "notification_recipients", "ok@example.com\nbad")
		with patch.object(frappe, "sendmail") as sm, patch.object(tasks, "getdate", return_value=getdate("2021-06-09")):
			tasks.send_weekly_summary()
		self.assertEqual(sm.call_args.kwargs["recipients"], ["ok@example.com"])


class TestOrderDefaultsAndReports(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.supplier = make_supplier("ZZ Test Supplier").name
		self.tea = make_item("ZZ-TEA").name

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def _log_without_order_by(self):
		doc = make_log(self.supplier, [(self.tea, 1, 10)], insert=False)
		doc.order_by = None
		return doc

	def test_log_saves_without_an_employee(self):
		doc = self._log_without_order_by()
		with patch.object(drl, "_employee_for_user", return_value=None):
			doc.insert(ignore_permissions=True)
		self.assertFalse(doc.order_by)

	def test_order_by_is_filled_from_the_users_employee(self):
		doc = self._log_without_order_by()
		with patch.object(drl, "_employee_for_user", return_value="EMP-TEST"):
			doc.insert(ignore_permissions=True)
		self.assertEqual(doc.order_by, "EMP-TEST")

	def test_an_existing_order_by_is_not_overwritten(self):
		doc = make_log(self.supplier, [(self.tea, 1, 10)], insert=False)
		with patch.object(drl, "_employee_for_user", return_value="EMP-OTHER"):
			doc.insert(ignore_permissions=True)
		self.assertEqual(doc.order_by, "EMP-TEST")

	def test_contact_is_filled_from_the_supplier(self):
		doc = make_log(self.supplier, [(self.tea, 1, 10)], insert=False)
		with patch.object(drl, "_supplier_contact", return_value="ZZ-CONTACT"):
			doc.insert(ignore_permissions=True)
		self.assertEqual(doc.contact, "ZZ-CONTACT")

	def test_order_defaults_api_returns_both_values(self):
		with patch.object(drl, "_employee_for_user", return_value="EMP-TEST"), patch.object(
			drl, "_supplier_contact", return_value="ZZ-CONTACT"
		):
			self.assertEqual(
				drl.get_order_defaults(self.supplier), {"order_by": "EMP-TEST", "contact": "ZZ-CONTACT"}
			)

	def test_default_date_comes_from_the_doctype_not_a_site_script(self):
		fields = {f.fieldname: f for f in frappe.get_meta("Daily Refreshment Log").fields}
		self.assertEqual(fields["date"].default, "Today")
		self.assertFalse(fields["supplier"].default)
		self.assertFalse(fields["order_by"].reqd)

	def test_user_role_sees_only_their_own_logs_in_reports(self):
		from snack_track.snacktrack.report.item_wise_consumption import item_wise_consumption as iwc
		from snack_track.snacktrack.report.monthly_trend import monthly_trend as mt
		from snack_track.snacktrack.report.top_10_items import top_10_items as t10
		from snack_track.snacktrack.report.daily_refreshment_summary import daily_refreshment_summary as drs

		make_log(self.supplier, [(self.tea, 2, 10)])  # owned by Administrator
		email = "zz.snack.user@example.com"
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "ZZ", "send_welcome_email": 0,
			 "roles": [{"role": "SnackTrack User"}]}
		).insert(ignore_permissions=True)
		filters = {"from_date": TEST_DATE, "to_date": TEST_DATE}

		def counts():
			return (
				len(iwc.execute(dict(filters))[1]),
				len(t10.execute(dict(filters))[1]),
				len(mt.execute(dict(filters))[1]),
				len(drs.execute(dict(filters))[1]),
			)

		frappe.set_user("Administrator")
		self.assertTrue(all(counts()))
		frappe.set_user(email)
		self.assertEqual(counts(), (0, 0, 0, 0))

	def test_viewer_role_sees_all_logs_in_reports(self):
		from snack_track.snacktrack.report.item_wise_consumption import item_wise_consumption as iwc

		make_log(self.supplier, [(self.tea, 2, 10)])
		email = "zz.snack.viewer@example.com"
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "ZZ", "send_welcome_email": 0,
			 "roles": [{"role": "SnackTrack Viewer"}]}
		).insert(ignore_permissions=True)
		frappe.set_user(email)
		self.assertEqual(len(iwc.execute({"from_date": TEST_DATE, "to_date": TEST_DATE})[1]), 1)


class TestPriceValidity(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.item = make_item("ZZ-TEA").name
		if not frappe.db.exists("Price List", "ZZ Dated Prices"):
			frappe.get_doc({"doctype": "Price List", "price_list_name": "ZZ Dated Prices", "buying": 1,
				"currency": frappe.db.get_default("currency") or "INR"}).insert(ignore_permissions=True)
		frappe.db.set_single_value("SnackTrack Settings", "buying_price_list", "ZZ Dated Prices")

	def tearDown(self):
		frappe.db.set_single_value("SnackTrack Settings", "buying_price_list", None)
		frappe.db.rollback()

	def _price(self, rate, valid_from=None, valid_upto=None):
		frappe.get_doc({"doctype": "Item Price", "item_code": self.item, "price_list": "ZZ Dated Prices",
			"price_list_rate": rate, "buying": 1, "valid_from": valid_from, "valid_upto": valid_upto}
		).insert(ignore_permissions=True)

	def test_expired_price_is_ignored(self):
		self._price(99, valid_from=add_days(nowdate(), -30), valid_upto=add_days(nowdate(), -1))
		self.assertEqual(drl._current_rate(self.item), 0)

	def test_future_price_is_ignored(self):
		self._price(99, valid_from=add_days(nowdate(), 5))
		self.assertEqual(drl._current_rate(self.item), 0)

	def test_current_price_is_used_over_an_expired_one(self):
		self._price(99, valid_from=add_days(nowdate(), -30), valid_upto=add_days(nowdate(), -1))
		self._price(12, valid_from=add_days(nowdate(), -10))
		self.assertEqual(drl._current_rate(self.item), 12)


class TestEmailSchedule(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value("SnackTrack Settings", "reminder_time", "16:00:00")
		frappe.db.set_single_value("SnackTrack Settings", "summary_day", "Monday")
		frappe.db.set_single_value("SnackTrack Settings", "summary_time", "09:00:00")

	def tearDown(self):
		frappe.db.rollback()

	def _run(self, when):
		from datetime import datetime

		with patch("frappe.utils.now_datetime", return_value=datetime.fromisoformat(when)), patch.object(
			tasks, "_once", return_value=True
		), patch.object(tasks, "send_missing_log_reminder") as rem, patch.object(
			tasks, "send_weekly_summary"
		) as summ:
			tasks.run_scheduled_emails()
		return rem.called, summ.called

	def test_reminder_goes_out_in_the_configured_hour_on_weekdays(self):
		self.assertEqual(self._run("2026-12-22 16:20:00"), (True, False))  # Tuesday

	def test_no_reminder_at_another_hour_or_on_weekends(self):
		self.assertEqual(self._run("2026-12-22 15:20:00"), (False, False))
		self.assertEqual(self._run("2026-12-26 16:20:00"), (False, False))  # Saturday

	def test_changed_reminder_time_is_respected(self):
		frappe.db.set_single_value("SnackTrack Settings", "reminder_time", "11:30:00")
		self.assertEqual(self._run("2026-12-22 11:05:00"), (True, False))
		self.assertEqual(self._run("2026-12-22 16:05:00"), (False, False))

	def test_weekly_summary_follows_the_configured_day_and_time(self):
		self.assertEqual(self._run("2026-12-21 09:10:00"), (False, True))  # Monday
		self.assertEqual(self._run("2026-12-22 09:10:00"), (False, False))
		frappe.db.set_single_value("SnackTrack Settings", "summary_day", "Friday")
		self.assertEqual(self._run("2026-12-25 09:10:00"), (False, True))

	def test_the_same_email_is_not_sent_twice_in_a_day(self):
		key = "snacktrack_test_once_key"
		frappe.cache().delete_value(key)
		try:
			self.assertTrue(tasks._once(key))
			self.assertFalse(tasks._once(key))
		finally:
			frappe.cache().delete_value(key)

	def test_scheduler_hook_is_hourly(self):
		hooks = frappe.get_hooks("scheduler_events", app_name="snack_track")
		self.assertIn("snack_track.snacktrack.tasks.run_scheduled_emails", hooks.get("hourly", []))
		self.assertFalse(hooks.get("cron"))


class TestLinkLookups(unittest.TestCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_snacktrack_roles_can_search_suppliers_and_employees_but_not_open_them(self):
		from frappe.desk.search import search_link
		from snack_track.install import ensure_link_permissions

		frappe.set_user("Administrator")
		ensure_link_permissions()
		ensure_link_permissions()  # safe to repeat
		make_supplier("ZZ Lookup Supplier")
		email = "zz.lookup@example.com"
		frappe.get_doc({"doctype": "User", "email": email, "first_name": "ZZ", "send_welcome_email": 0,
			"roles": [{"role": "SnackTrack User"}]}).insert(ignore_permissions=True)
		frappe.clear_cache()
		frappe.set_user(email)
		for doctype in ("Supplier", "Employee"):
			self.assertTrue(search_link(doctype, "", page_length=5), doctype)
			self.assertFalse(frappe.has_permission(doctype, "read"), doctype)


class TestItemName(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.supplier = make_supplier("ZZ Name Supplier").name
		item = make_item("ZZ-MASALA")
		frappe.db.set_value("Item", item.name, "item_name", "Tea - Masala")
		self.item = item.name

	def tearDown(self):
		frappe.db.rollback()

	def test_saving_fills_item_name(self):
		log = make_log(self.supplier, [(self.item, 1, 10)])
		self.assertEqual(log.items[0].item_name, "Tea - Masala")

	def test_get_item_info_returns_name_and_rate(self):
		info = drl.get_item_info(self.item)
		self.assertEqual(info["item_name"], "Tea - Masala")
		self.assertIn("rate", info)

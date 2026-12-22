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

# Copyright (c) 2026, Mishhka and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, get_first_day, get_last_day, get_link_to_form, getdate, nowdate
from frappe.utils.nestedset import get_descendants_of


class DailyRefreshmentLog(Document):
	def validate(self):
		self.set_order_defaults()
		self.validate_lock()
		self.validate_entries()
		self.calculate_totals()
		self.check_duplicate_log()
		self.warn_on_zero_amount()
		self.validate_allowed_item_group()
		self.warn_if_over_budget()

	def set_order_defaults(self):
		"""Fill Order By and Contact when empty, so logs created through the API or import work too."""
		if not self.order_by:
			self.order_by = _employee_for_user()
		if self.supplier and not self.contact:
			self.contact = _supplier_contact(self.supplier)

	def validate_lock(self):
		days = cint(frappe.db.get_single_value("SnackTrack Settings", "lock_after_days"))
		if not days or self.is_new():
			return
		old_date = self.get_doc_before_save().date if self.get_doc_before_save() else self.date
		if getdate(old_date) < getdate(add_days(nowdate(), -days)):
			if not ({"System Manager", "SnackTrack Manager"} & set(frappe.get_roles())):
				frappe.throw(_("This log is older than {0} days and is locked. Ask a SnackTrack Manager to change it.").format(days))

	def warn_if_over_budget(self):
		budget = flt(frappe.db.get_single_value("SnackTrack Settings", "monthly_budget"))
		if not budget:
			return
		d = getdate(self.date)
		others = flt(frappe.db.sql(
			"""select sum(total_amount) from `tabDaily Refreshment Log`
			where date between %s and %s and name != %s""",
			(get_first_day(d), get_last_day(d), self.name or ""),
		)[0][0])
		used = others + flt(self.total_amount)
		if used > budget:
			frappe.msgprint(
				_("This month's spend ({0}) is over the monthly budget ({1}).").format(
					frappe.utils.fmt_money(used), frappe.utils.fmt_money(budget)
				),
				indicator="orange",
				alert=True,
			)

	def validate_entries(self):
		if getdate(self.date) > getdate(nowdate()):
			frappe.throw(_("Date cannot be in the future."))

		if not self.items:
			frappe.throw(_("Add at least one item to the log."))

		seen = set()
		for row in self.items:
			if flt(row.qty) <= 0:
				frappe.throw(_("Row #{0}: Quantity must be greater than 0.").format(row.idx))
			if flt(row.rate) < 0:
				frappe.throw(_("Row #{0}: Rate cannot be negative.").format(row.idx))
			if row.item in seen:
				frappe.throw(_("Row #{0}: Item {1} is already listed. Increase its quantity instead.").format(row.idx, row.item))
			seen.add(row.item)
			row.item_name = frappe.db.get_value("Item", row.item, "item_name") or row.item

	def calculate_totals(self):
		total_qty = 0
		total_amount = 0.0

		for row in self.items:
			row.amount = flt(row.qty) * flt(row.rate)
			total_qty += flt(row.qty)
			total_amount += row.amount

		self.total_qty = total_qty
		self.total_amount = total_amount

	def check_duplicate_log(self):
		if frappe.db.get_single_value("SnackTrack Settings", "allow_multiple_logs"):
			return
		existing = frappe.db.sql(
			"""
			select name
			from `tabDaily Refreshment Log`
			where date = %(date)s
				and supplier = %(supplier)s
				and name != %(name)s
			limit 1
			""",
			{"date": self.date, "supplier": self.supplier, "name": self.name or ""},
			as_dict=1,
		)

		if existing:
			log_link = get_link_to_form("Daily Refreshment Log", existing[0].name)
			frappe.throw(
				_("A log for {0} on {1} already exists ({2}). Open it instead?").format(
					self.supplier, frappe.utils.formatdate(self.date), log_link
				)
			)

	def warn_on_zero_amount(self):
		if any(flt(row.amount) == 0 for row in self.items):
			frappe.msgprint(
				_("One or more rows have an amount of 0. Please check quantity and rate."),
				indicator="orange",
				alert=True,
			)

	def validate_allowed_item_group(self):
		allowed_group = frappe.db.get_single_value("SnackTrack Settings", "allowed_item_group")
		if not allowed_group or not self.items:
			return

		allowed_groups = {allowed_group, *get_descendants_of("Item Group", allowed_group)}

		item_codes = {row.item for row in self.items if row.item}
		item_groups = {
			d.name: d.item_group
			for d in frappe.get_all("Item", filters={"name": ("in", list(item_codes))}, fields=["name", "item_group"])
		}

		for row in self.items:
			item_group = item_groups.get(row.item)
			if item_group and item_group not in allowed_groups:
				frappe.throw(
					_("Row #{0}: Item {1} belongs to Item Group {2}, which is not allowed under {3}.").format(
						row.idx, row.item, item_group, allowed_group
					)
				)


@frappe.whitelist()
def search_items_by_keyword(keyword):
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	keyword = (keyword or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
	allowed = frappe.db.get_single_value("SnackTrack Settings", "allowed_item_group")
	group_clause = ""
	params = {"kw": f"%{keyword}%"}
	if allowed:
		params["groups"] = tuple({allowed, *get_descendants_of("Item Group", allowed)})
		group_clause = "and item_group in %(groups)s"
	return frappe.db.sql(
		f"""
		select name, item_name
		from `tabItem`
		where disabled = 0
			{group_clause}
			and (item_name like %(kw)s or name like %(kw)s or item_group like %(kw)s)
		order by item_name
		limit 20
		""",
		params,
		as_dict=1,
	)


@frappe.whitelist()
def get_standard_buying_rate(item_code):
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	return _current_rate(item_code)


@frappe.whitelist()
def get_item_info(item_code):
	"""Name and current buying rate for an item, used when a row's item is picked.

	Done here rather than with fetch_from because fetch_from inside a grid hits a Frappe link-field bug.
	"""
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	return {
		"item_name": frappe.db.get_value("Item", item_code, "item_name") or item_code,
		"rate": _current_rate(item_code),
	}


def _current_rows(rows):
	"""Use today's buying price for copied rows; keep the stored rate when none exists."""
	for r in rows:
		r["rate"] = _current_rate(r["item"]) or flt(r.get("rate"))
		r["item_name"] = frappe.db.get_value("Item", r["item"], "item_name") or r["item"]
	return rows


def _current_rate(item_code):
	rate = frappe.db.sql(
		"""
		select price_list_rate
		from `tabItem Price`
		where item_code = %(item_code)s
			and price_list = %(price_list)s
			and buying = 1
			and (valid_from is null or valid_from <= %(today)s)
			and (valid_upto is null or valid_upto >= %(today)s)
		order by valid_from desc
		limit 1
		""",
		{
			"item_code": item_code,
			"today": nowdate(),
			"price_list": frappe.db.get_single_value("SnackTrack Settings", "buying_price_list")
			or "Standard Buying",
		},
		as_dict=1,
	)
	return flt(rate[0].price_list_rate) if rate else 0


@frappe.whitelist()
def get_previous_day_items(supplier, current_log=None):
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	condition = "and name != %(current_log)s" if current_log else ""
	previous_log = frappe.db.sql(
		f"""
		select name
		from `tabDaily Refreshment Log`
		where supplier = %(supplier)s
			{condition}
		order by date desc, creation desc
		limit 20
		""",
		{"supplier": supplier, "current_log": current_log},
		as_dict=1,
	)

	previous_log = [l for l in previous_log if frappe.has_permission("Daily Refreshment Log", "read", doc=l.name)]
	if not previous_log:
		return []

	return _current_rows(frappe.db.sql(
		"""
		select item, qty, rate
		from `tabDaily Refreshment Item`
		where parent = %(parent)s
		order by idx
		""",
		{"parent": previous_log[0].name},
		as_dict=1,
	))


@frappe.whitelist()
def get_template_items(template):
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	frappe.has_permission("Refreshment Order Template", "read", doc=template, throw=True)
	return _current_rows(frappe.db.sql(
		"""
		select item, qty, rate
		from `tabRefreshment Order Template Item`
		where parent = %(parent)s
		order by idx
		""",
		{"parent": template},
		as_dict=1,
	))


@frappe.whitelist()
def get_allowed_item_group():
	"""Item group filter for the log form, readable by every SnackTrack role."""
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	return frappe.db.get_single_value("SnackTrack Settings", "allowed_item_group")


@frappe.whitelist()
def get_supplier_item_group(supplier):
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	return frappe.db.get_value("Supplier", supplier, "snacktrack_item_group")


@frappe.whitelist()
def get_quick_add_items():
	"""Quick-add button labels and search keywords from SnackTrack Settings."""
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	rows = frappe.get_all(
		"SnackTrack Quick Add Item",
		filters={"parent": "SnackTrack Settings", "parenttype": "SnackTrack Settings"},
		fields=["label", "keyword"],
		order_by="idx",
	)
	return [{"label": r.label, "keyword": r.keyword or r.label} for r in rows]


def _employee_for_user(user=None):
	return frappe.db.get_value("Employee", {"user_id": user or frappe.session.user, "status": "Active"}, "name")


def _supplier_contact(supplier):
	return frappe.db.get_value(
		"Dynamic Link",
		{"link_doctype": "Supplier", "link_name": supplier, "parenttype": "Contact"},
		"parent",
	)


@frappe.whitelist()
def get_order_defaults(supplier=None):
	"""Order By (the user's own Employee) and the supplier's Contact, for a new log."""
	frappe.has_permission("Daily Refreshment Log", "read", throw=True)
	return {"order_by": _employee_for_user(), "contact": _supplier_contact(supplier) if supplier else None}

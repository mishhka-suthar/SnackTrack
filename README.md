# SnackTrack

A [Frappe](https://frappeframework.com) app for managing office pantry, tea, coffee, and refreshment expenses.

**Publisher:** Mishhka Suthar
**License:** MIT  
**Version:** 0.0.1  
**Branch:** `version-16`

## Overview

SnackTrack helps teams track and manage shared office refreshment spending—things like pantry supplies, tea, coffee, and snacks ordered from a supplier (e.g. TeaTorium). It is built on the Frappe Framework and targets Frappe v16.

## Features

- **Daily Refreshment Log**: date, supplier, contact, order-placer and a table of ordered items with automatic amounts and totals. The `ST-` series numbers logs as `ST-00001`.
- **Validations**: blocks a second log for the same supplier and date, warns on zero-amount rows, and limits items to the allowed Item Group (and to the supplier's own item group, when set).
- **Quick Add buttons**: one-click buttons above the item table, configured in SnackTrack Settings (see below). Rates come from the buying price list set in Settings.
- **Copy Previous Day** and **Refreshment Order Templates**: repeat the last order, or apply a reusable per-supplier item set.
- **Reports**: Daily Refreshment Summary, Item-wise Consumption, Top 10 Items and Monthly Trend.
- **Calendar view** to spot missing days, **number cards** and a workspace with its own sidebar.
- **Print format** for monthly reconciliations with the supplier.
- **Email reminders** (optional): a weekday 4 pm reminder when no log exists for today, and a Monday 9 am weekly summary.

## Requirements

- [Frappe Bench](https://github.com/frappe/bench)
- Frappe v16 (`version-16` branch)
- [ERPNext](https://github.com/frappe/erpnext) v16. SnackTrack uses its Supplier, Item and Item Price records, and installs it first if it is on the bench.
- Python 3.14 or newer (the version Frappe v16 requires)

## Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app erpnext --branch version-16        # skip if already on the bench
bench get-app https://github.com/mishhka-suthar/SnackTrack.git --branch version-16
bench --site your-site.local install-app snack_track
```

Installing creates the three roles, a "SnackTrack Item Group" field on Supplier, and default settings. If ERPNext is missing from the bench, the install stops with a message telling you so.

## First-time setup

1. Open **SnackTrack Settings** and set:
   - **Monthly Budget**: shows a used/remaining banner on the Settings form.
   - **Default Supplier** and **Allowed Item Group** (optional).
   - **Buying Price List**: the Item Price list used to fill rates. Defaults to `Standard Buying` when that list exists.
   - **Quick Add Items**: button labels with a search keyword. Starts with Tea, Coffee, Sandwich and Water. An empty table shows no buttons.
   - **Notification Recipients**: emails for the reminder and weekly summary, separated by commas or new lines. Leave empty to turn both emails off. Use **Send Test Email** to check delivery.
2. Add users to the roles below.
3. For emails, set up an **Email Account** (outgoing) in Frappe and make sure the scheduler is running (`bench enable-scheduler`).

## Roles

| Role | Daily Refreshment Log | Order Templates | Settings | Reports |
|---|---|---|---|---|
| SnackTrack User | read, write, create (own logs only) | read | none | yes |
| SnackTrack Manager | full | full | read, write | yes |
| SnackTrack Viewer | read | none | none | yes |

Notes:
- Reports show a SnackTrack User only their own logs. Managers, Viewers and System Manager see all logs.
- The quick-add search, price lookup and supplier item group read Item, Item Price and Supplier data on the user's behalf, so a SnackTrack User does not need access to those doctypes. Only item names and buying prices are returned.
- New installs lock logs 7 days after their date (SnackTrack Settings, Lock Logs After). Set it to 0 to allow edits at any time.

## Tests

```bash
bench --site your-site.local console
>>> import unittest
>>> import snack_track.snacktrack.doctype.daily_refreshment_log.test_daily_refreshment_log as t
>>> unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(t))
```

The tests create their own data and roll it back, so they are safe on a live site.

## Development

### Project structure

```
snack_track/
├── snack_track/
│   ├── hooks.py          # App configuration and Frappe hooks
│   ├── modules.txt       # Frappe module list (SnackTrack)
│   ├── patches.txt       # Database migration patches
│   ├── patches/          # Patch scripts
│   ├── config/           # Desk module config
│   ├── public/           # Static assets (JS, CSS, images)
│   ├── templates/        # Jinja templates
│   └── snacktrack/       # SnackTrack module
├── pyproject.toml
└── README.md
```

### Local setup

If you already have the app in your bench (for example under `apps/snack_track`):

```bash
cd apps/snack_track
pre-commit install
```

Run migrations after pulling changes:

```bash
bench --site your-site.local migrate
```

## Contributing

This app uses [pre-commit](https://pre-commit.com/) for code formatting and linting. Install and enable it before committing:

```bash
cd apps/snack_track
pip install pre-commit   # if not already installed
pre-commit install
```

Pre-commit runs the following tools:

- **ruff** — import sorting, linting, and formatting
- **eslint** — JavaScript linting
- **prettier** — JavaScript, Vue, and SCSS formatting
- Standard checks — trailing whitespace, merge conflicts, AST/JSON/TOML/YAML validation

## License

MIT — see [license.txt](license.txt).

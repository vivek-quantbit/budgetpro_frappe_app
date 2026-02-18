"""
BudgetPro — hooks.py
====================
This is the nerve centre of the BudgetPro app. Every Frappe document event,
scheduler job, permission hook, and page registration flows through here.

Frappe reads this file on bench restart and wires all the declared callbacks
into the ERPNext runtime — zero core files are patched.
"""

app_name        = "budgetpro"
app_title       = "BudgetPro"
app_publisher   = "Your Organization"
app_description = "Advanced Budget Controlling for ERPNext v15 — Versioning, Distribution, 3-Tier Enforcement, Real-Time Dashboard"
app_icon        = "octicon octicon-graph"
app_color       = "#2563EB"
app_email       = "finance@yourorg.com"
app_license     = "MIT"
app_version     = "1.0.0"

# ── Fixtures ─────────────────────────────────────────────────────────────────
# These JSON files in budgetpro/fixtures/ are auto-imported on `bench migrate`.
# They pre-create Roles, Custom Fields, the Workflow, and Notification templates.
fixtures = [
    "Role",
    {
        "dt": "Custom Field",
        "filters": [["module", "=", "BudgetPro"]]
    },
    {
        "dt": "Workflow",
        "filters": [["document_type", "=", "Budget Version"]]
    },
    {
        "dt": "Notification",
        "filters": [["module", "=", "BudgetPro"]]
    },
    {
        "dt": "BudgetPro Settings",    # auto-creates default settings row
        "filters": []
    },
]

# ── Document Events ───────────────────────────────────────────────────────────
# These hooks intercept ERPNext core document lifecycle events.
# The engine functions run BEFORE the GL entries are committed.
#
#   before_submit  → enforce budget BEFORE any ledger impact
#   on_submit      → record committed spend (POs) AFTER submission succeeds
#   on_cancel      → reverse the commitment when a PO is cancelled

doc_events = {

    # ── Purchase Order — tracks COMMITTED spend (encumbrance accounting) ──────
    "Purchase Order": {
        "on_submit":  "budgetpro.engine.control_engine.encumber_purchase_order",
        "on_cancel":  "budgetpro.engine.control_engine.release_purchase_order",
    },

    # ── Purchase Invoice — checks ACTUAL spend before GL posts ────────────────
    "Purchase Invoice": {
        "before_submit": "budgetpro.engine.control_engine.check_budget_before_submit",
    },

    # ── Journal Entry — manual GL entries also need budget checking ───────────
    "Journal Entry": {
        "before_submit": "budgetpro.engine.control_engine.check_budget_before_submit",
    },

    # ── Expense Claim — employee expenses checked against dept budget ─────────
    "Expense Claim": {
        "before_submit": "budgetpro.engine.control_engine.check_budget_before_submit",
    },

    # ── Payment Entry — advance payments can consume budget ───────────────────
    "Payment Entry": {
        "before_submit": "budgetpro.engine.control_engine.check_budget_before_submit",
    },

    # ── Material Request — optional early-stage flag (configurable) ───────────
    "Material Request": {
        "on_submit": "budgetpro.engine.control_engine.flag_material_request",
    },
}

# ── Scheduled Jobs ────────────────────────────────────────────────────────────
# Frappe's Redis/RQ scheduler picks these up automatically.
# `daily`   → runs once per day at midnight server time
# `weekly`  → runs on Sunday midnight
# `monthly` → runs on the 1st of each month

scheduler_events = {
    "daily": [
        # Refreshes cached YTD actuals on all active Budget Versions
        # This keeps the dashboard fast — data pre-computed, not live-queried every load
        "budgetpro.tasks.daily.refresh_actuals_cache",

        # Checks for approval requests that have been pending > escalation_days
        # and auto-escalates to the next approver in the chain
        "budgetpro.tasks.daily.check_and_escalate_pending_approvals",

        # Processes carry-forward: moves unspent period budget to next period
        # Only runs on Budget Versions with carry_forward_enabled = 1
        "budgetpro.tasks.daily.process_carry_forward",
    ],
    "weekly": [
        # Sends a budget utilisation summary to all Cost Center owners
        "budgetpro.tasks.weekly.send_weekly_utilisation_digest",
    ],
    "monthly": [
        # Sends the monthly budget review report to Finance Controller + CFO
        "budgetpro.tasks.monthly.send_monthly_budget_digest",

        # Locks the previous month's period if lock_closed_periods = 1 in settings
        "budgetpro.tasks.monthly.lock_closed_periods",
    ],
}

# ── Website / Page registration ───────────────────────────────────────────────
# The budget_dashboard Frappe Page is accessible at /budget-dashboard
# It uses Frappe's built-in realtime (Socket.io) for live data push.
page_js = {
    "budget_dashboard": "public/js/budget_dashboard.js"
}

# ── Custom whitelisted API methods ────────────────────────────────────────────
# These Python functions are callable from the browser via frappe.call()
# They are auto-discovered — no manual URL routing needed.
# See budgetpro/page/budget_dashboard/budget_dashboard.py for implementations.

# ── Permission queries (row-level security) ───────────────────────────────────
# Budget Owners can only see their own Cost Center's versions
# Finance Controllers and CFO can see all
permission_query_conditions = {
    "Budget Version": "budgetpro.budget_version.get_permission_query_conditions",
}

has_permission = {
    "Budget Version": "budgetpro.budget_version.has_permission",
}

# ── Override ERPNext's native budget check ────────────────────────────────────
# This replaces ERPNext's basic budget warning with our advanced 3-tier engine.
# ERPNext's built-in budget checking is disabled via Budget Control Settings.
override_doctype_class = {}

# ── After install hook ────────────────────────────────────────────────────────
after_install = "budgetpro.setup.install.after_install"

# ── After migrate hook ────────────────────────────────────────────────────────
after_migrate = "budgetpro.setup.install.after_migrate"

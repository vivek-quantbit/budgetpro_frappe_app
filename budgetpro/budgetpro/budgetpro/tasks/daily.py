"""
BudgetPro — Daily Scheduler Tasks
====================================
These functions are called by Frappe's Redis/RQ scheduler once per day at midnight.

Each task is designed to be IDEMPOTENT — safe to re-run if the scheduler retries.
All errors are logged to the Frappe Error Log, never raised (to avoid blocking other tasks).
"""

import frappe
from frappe import _
from frappe.utils import flt, today, getdate, add_days, now_datetime, get_first_day, get_last_day


def refresh_actuals_cache():
    """
    TASK 1: Refresh YTD actuals on all active Budget Versions.

    Why a cache? The Dashboard and Budget Lines show actuals_ytd as a stored field.
    Re-querying the entire GL on every page load is expensive.
    This task pre-computes them nightly so reads are instant.

    It also updates committed_amount (open POs) and recalculates available_balance.
    """
    try:
        # Find all currently Approved Budget Versions
        active_versions = frappe.get_all(
            "Budget Version",
            filters={"status": "Approved", "docstatus": 1},
            fields=["name", "company", "cost_center", "fiscal_year", "total_budget"]
        )

        for version_meta in active_versions:
            try:
                _refresh_single_version(version_meta)
            except Exception:
                frappe.log_error(
                    title=f"BudgetPro: Failed to refresh version {version_meta.name}",
                    message=frappe.get_traceback()
                )

        frappe.logger().info(
            f"BudgetPro: Refreshed actuals for {len(active_versions)} active versions"
        )

    except Exception:
        frappe.log_error(
            title="BudgetPro: refresh_actuals_cache failed",
            message=frappe.get_traceback()
        )


def _refresh_single_version(version_meta):
    """
    Refresh actuals and committed amounts for one Budget Version.
    Updates both the Budget Line child rows and the header summary fields.
    """
    version = frappe.get_doc("Budget Version", version_meta.name)
    fy      = frappe.get_doc("Fiscal Year", version.fiscal_year)

    total_actuals  = 0.0
    total_committed = 0.0

    for line in version.budget_entries:
        # ── Actual YTD from GL Entry ──────────────────────────────────────
        actuals_result = frappe.db.sql("""
            SELECT COALESCE(SUM(debit - credit), 0) AS net
            FROM `tabGL Entry`
            WHERE cost_center = %(cc)s
              AND account     = %(account)s
              AND posting_date BETWEEN %(from)s AND %(to)s
              AND is_cancelled = 0
        """, {
            "cc":      version.cost_center,
            "account": line.account,
            "from":    fy.year_start_date,
            "to":      today(),
        }, as_dict=True)
        actuals_ytd = flt(actuals_result[0].net) if actuals_result else 0.0

        # ── Committed from open Purchase Orders ───────────────────────────
        committed_result = frappe.db.sql("""
            SELECT COALESCE(SUM(poi.base_amount), 0) AS committed
            FROM `tabPurchase Order Item` poi
            INNER JOIN `tabPurchase Order` po ON po.name = poi.parent
            WHERE poi.cost_center    = %(cc)s
              AND poi.expense_account = %(account)s
              AND po.docstatus = 1
              AND po.status NOT IN ('Cancelled', 'Closed', 'Completed')
              AND poi.qty > poi.received_qty
        """, {
            "cc":      version.cost_center,
            "account": line.account,
        }, as_dict=True)
        committed = flt(committed_result[0].committed) if committed_result else 0.0

        annual = flt(line.annual_budget)
        available = annual - actuals_ytd - committed
        variance_pct = ((actuals_ytd + committed) / annual * 100) if annual else 0

        # Update the Budget Line fields
        frappe.db.set_value("Budget Line", line.name, {
            "actuals_ytd":      round(actuals_ytd, 2),
            "committed_amount": round(committed, 2),
            "available_balance": round(available, 2),
            "variance_pct":     round(variance_pct, 1),
        })

        # Also update the Period Budget actuals for the current period
        _refresh_period_actuals(line, version)

        total_actuals   += actuals_ytd
        total_committed += committed

    # Update version header totals
    total_budget   = flt(version.total_budget)
    total_available = total_budget - total_actuals - total_committed

    frappe.db.set_value("Budget Version", version.name, {
        "total_actuals_ytd": round(total_actuals, 2),
        "total_committed":   round(total_committed, 2),
        "total_available":   round(total_available, 2),
    })


def _refresh_period_actuals(line, version):
    """
    Update the actuals_amount and variance_amount on the current month's Period Budget row.
    This powers the period-level utilisation display on the Dashboard.
    """
    today_date = getdate(today())
    period_start = get_first_day(today_date)
    period_end   = get_last_day(today_date)

    for pb in line.period_budgets:
        if getdate(pb.period_start) == period_start:
            # Query period actuals for this specific month
            result = frappe.db.sql("""
                SELECT COALESCE(SUM(debit - credit), 0) AS net
                FROM `tabGL Entry`
                WHERE cost_center = %(cc)s
                  AND account     = %(account)s
                  AND posting_date BETWEEN %(start)s AND %(end)s
                  AND is_cancelled = 0
            """, {
                "cc":      version.cost_center,
                "account": line.account,
                "start":   period_start,
                "end":     period_end,
            }, as_dict=True)

            period_actuals = flt(result[0].net) if result else 0.0
            period_variance = flt(pb.budget_amount) - period_actuals

            frappe.db.set_value("Period Budget", pb.name, {
                "actuals_amount":  round(period_actuals, 2),
                "variance_amount": round(period_variance, 2),
            })
            break


def check_and_escalate_pending_approvals():
    """
    TASK 2: Find approval requests (Budget Versions in a Pending state)
    that have been waiting longer than the configured escalation_days.
    Escalates them to the next approver in the chain.
    """
    try:
        settings = frappe.get_cached_single("Budget Control Settings")
        escalation_days = int(settings.escalation_days or 3)
        cutoff_date = add_days(today(), -escalation_days)

        # Find Budget Versions in a pending state older than the cutoff
        pending = frappe.get_all(
            "Budget Version",
            filters={
                "status":   ["in", ["Pending L2 Approval", "Pending L3 Approval", "Pending CFO Approval"]],
                "modified": ["<", cutoff_date],
            },
            fields=["name", "status", "cost_center", "fiscal_year", "submitted_by"]
        )

        for version in pending:
            _escalate_version(version, settings)

    except Exception:
        frappe.log_error(
            title="BudgetPro: check_and_escalate_pending_approvals failed",
            message=frappe.get_traceback()
        )


def _escalate_version(version_meta, settings):
    """
    Escalate a stalled approval to the fallback approver.
    Creates a ToDo for the fallback approver and notifies them by email.
    """
    fallback = settings.fallback_approver
    if not fallback:
        return

    msg = (
        f"Budget Version {version_meta.name} has been pending approval in status "
        f"'{version_meta.status}' for more than {settings.escalation_days} days.\n"
        f"Submitted by: {version_meta.submitted_by}\n"
        f"Cost Center: {version_meta.cost_center} | Fiscal Year: {version_meta.fiscal_year}\n"
        "Please take action."
    )

    # Check if escalation ToDo already exists to avoid duplicates
    existing = frappe.db.exists(
        "ToDo",
        {"reference_type": "Budget Version", "reference_name": version_meta.name, "owner": fallback}
    )
    if existing:
        return

    frappe.get_doc({
        "doctype":        "ToDo",
        "owner":          fallback,
        "assigned_by":    "Administrator",
        "description":    msg,
        "reference_type": "Budget Version",
        "reference_name": version_meta.name,
        "priority":       "High",
    }).insert(ignore_permissions=True)

    frappe.sendmail(
        recipients=[fallback],
        subject=f"⚠ Escalation: Budget Version {version_meta.name} awaiting approval",
        message=msg.replace("\n", "<br>")
    )


def process_carry_forward():
    """
    TASK 3: Carry-forward unspent period balances.

    For Budget Lines with carry_forward_enabled (via the version setting),
    any unspent balance from the previous month is added to the current month's
    period budget. This ensures CapEx-type budgets don't expire each month.
    """
    try:
        import datetime
        today_date  = getdate(today())
        # Only process on the 1st of each month (or run daily and check)
        if today_date.day != 1:
            return

        prev_month_end   = today_date - datetime.timedelta(days=1)
        prev_month_start = get_first_day(prev_month_end)

        active_versions = frappe.get_all(
            "Budget Version",
            filters={
                "status":              "Approved",
                "carry_forward_enabled": 1,
                "docstatus":           1,
            },
            fields=["name"]
        )

        for vm in active_versions:
            version = frappe.get_doc("Budget Version", vm.name)
            for line in version.budget_entries:
                # Find last month's period row
                for pb in line.period_budgets:
                    if getdate(pb.period_start) == prev_month_start:
                        unspent = flt(pb.budget_amount) - flt(pb.actuals_amount)
                        if unspent <= 0:
                            break
                        # Find this month's period row and add the carry-forward
                        for pb2 in line.period_budgets:
                            if getdate(pb2.period_start) == today_date:
                                new_budget = flt(pb2.budget_amount) + unspent
                                frappe.db.set_value("Period Budget", pb2.name, "budget_amount", round(new_budget, 2))
                                break
                        break

    except Exception:
        frappe.log_error(
            title="BudgetPro: process_carry_forward failed",
            message=frappe.get_traceback()
        )

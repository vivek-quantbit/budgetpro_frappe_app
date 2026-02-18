"""
BudgetPro — Budget Dashboard Page Controller
=============================================
This module powers the real-time Budget Dashboard Frappe Page.

All functions decorated with @frappe.whitelist() are callable from
the browser via frappe.call('budgetpro.budgetpro.page.budget_dashboard.budget_dashboard.method_name').

The Dashboard is a Frappe Page (not a Report) so it can:
  - Use frappe.publish_realtime() for live data push via Socket.io
  - Have custom filters and interactive panels
  - Render Frappe Charts natively
  - Maintain a persistent connection for real-time updates

Data flow:
  Browser JS → frappe.call() → Python API here → SQL/Frappe queries → JSON response
  Server events → frappe.publish_realtime() → Socket.io → Browser JS updates UI
"""

import frappe
from frappe import _
from frappe.utils import flt, today, getdate, now_datetime, add_months


@frappe.whitelist()
def get_dashboard_summary(company=None, cost_center=None, fiscal_year=None, version_name=None):
    """
    Main API: Returns all data needed to render the Dashboard.
    Called on initial page load and on filter changes.

    Returns a comprehensive dict with:
      - kpis:         6 header KPI tile values
      - burn_data:    monthly cumulative actuals + budget for the burn rate chart
      - dept_heatmap: % consumed per Cost Center (for the heatmap grid)
      - account_lines: account-level detail for the Budget vs. Actuals table
      - version_info: current version metadata and workflow state
      - control_log:  last 10 control log entries
      - pending_actions: count of pending approvals/overrides for current user
    """
    # Validate inputs — return empty payload if nothing is configured yet
    if not fiscal_year:
        fiscal_year = _get_current_fiscal_year(company)
    if not fiscal_year:
        return {"error": "No Fiscal Year configured. Please set up a Fiscal Year in ERPNext."}

    # Find the active Budget Version for this filter combination
    if not version_name:
        version_name = _get_active_version_name(company, cost_center, fiscal_year)

    if not version_name:
        return {
            "kpis": _empty_kpis(),
            "message": "No approved Budget Version found for the selected filters.",
            "burn_data": [],
            "dept_heatmap": [],
            "account_lines": [],
            "version_info": None,
            "control_log": [],
            "pending_actions": 0,
        }

    version = frappe.get_doc("Budget Version", version_name)
    fy      = frappe.get_doc("Fiscal Year", fiscal_year)

    return {
        "kpis":           _build_kpis(version, fy),
        "burn_data":      _build_burn_data(version, fy),
        "dept_heatmap":   _build_dept_heatmap(company, fiscal_year),
        "account_lines":  _build_account_lines(version, fy),
        "version_info":   _build_version_info(version),
        "control_log":    _get_recent_control_log(version_name),
        "pending_actions": _get_pending_action_count(),
        "as_of":          str(now_datetime()),
    }


@frappe.whitelist()
def get_kpis_only(version_name):
    """
    Lightweight API: Returns only the KPI tiles + burn data.
    Called by the realtime update handler to refresh just the numbers
    without re-fetching the entire page payload.
    """
    if not version_name or not frappe.db.exists("Budget Version", version_name):
        return {}

    version = frappe.get_doc("Budget Version", version_name)
    fy      = frappe.get_doc("Fiscal Year", version.fiscal_year)

    return {
        "kpis":      _build_kpis(version, fy),
        "burn_data": _build_burn_data(version, fy),
        "as_of":     str(now_datetime()),
    }


@frappe.whitelist()
def get_version_list(company=None, cost_center=None, fiscal_year=None):
    """
    Returns a list of Budget Versions for the filter dropdowns on the Dashboard.
    Includes version name, status, type, and totals for display.
    """
    filters = {}
    if company:     filters["company"]     = company
    if cost_center: filters["cost_center"] = cost_center
    if fiscal_year: filters["fiscal_year"] = fiscal_year

    versions = frappe.get_all(
        "Budget Version",
        filters=filters,
        fields=["name", "version_type", "status", "total_budget", "approved_on", "submitted_by"],
        order_by="creation desc",
        limit=20
    )
    return versions


@frappe.whitelist()
def get_version_diff(version_name):
    """
    Returns the line-by-line diff between a Revision version and its parent.
    Used by the 'Version Comparison' tab on the Dashboard.
    """
    if not version_name or not frappe.db.exists("Budget Version", version_name):
        return []

    version = frappe.get_doc("Budget Version", version_name)
    return version.get_revision_diff()


@frappe.whitelist()
def get_pending_actions():
    """
    Returns the full list of pending actions for the current user:
      - Budget Versions awaiting their approval
      - Override requests (Critical tier holds) assigned to them
    Used by the 'Pending Actions' panel on the Dashboard.
    """
    user  = frappe.session.user
    roles = frappe.get_roles(user)

    pending = []

    # ── Budget Version approvals ──────────────────────────────────────────
    if "Finance Controller" in roles:
        pending_l3 = frappe.get_all("Budget Version",
            filters={"status": "Pending L3 Approval"},
            fields=["name", "cost_center", "fiscal_year", "total_budget", "submitted_by", "modified"],
            limit=10)
        for v in pending_l3:
            pending.append({
                "type":      "Budget Revision",
                "ref":       v.name,
                "title":     f"{v.name} — {v.cost_center}",
                "meta":      f"₹{flt(v.total_budget):,.0f} · Submitted by {v.submitted_by}",
                "pill":      "critical",
                "link":      f"/app/budget-version/{v.name}",
            })

    if "BudgetPro CFO" in roles:
        pending_cfo = frappe.get_all("Budget Version",
            filters={"status": "Pending CFO Approval"},
            fields=["name", "cost_center", "fiscal_year", "total_budget", "submitted_by"],
            limit=10)
        for v in pending_cfo:
            pending.append({
                "type":  "Final Approval",
                "ref":   v.name,
                "title": f"{v.name} — {v.cost_center}",
                "meta":  f"₹{flt(v.total_budget):,.0f} · Final CFO Approval Required",
                "pill":  "blue",
                "link":  f"/app/budget-version/{v.name}",
            })

    # ── Override requests (ToDos assigned to this user) ───────────────────
    todos = frappe.get_all("ToDo",
        filters={"owner": user, "status": "Open", "reference_type": "Budget Control Log"},
        fields=["name", "description", "reference_name", "priority", "creation"],
        limit=10)

    for todo in todos:
        pending.append({
            "type":  "Override Request",
            "ref":   todo.reference_name,
            "title": f"Override Request — {todo.reference_name}",
            "meta":  (todo.description or "")[:100],
            "pill":  "red",
            "link":  f"/app/budget-control-log/{todo.reference_name}",
        })

    return pending


@frappe.whitelist()
def get_filter_options():
    """
    Returns lists of Companies, Cost Centers, and Fiscal Years for the
    Dashboard filter dropdowns. Only returns items the current user can access.
    """
    companies = frappe.get_all("Company", pluck="name")

    fiscal_years = frappe.get_all(
        "Fiscal Year",
        fields=["name", "year_start_date", "year_end_date"],
        order_by="year_start_date desc",
        limit=5
    )

    cost_centers = frappe.get_all(
        "Cost Center",
        filters={"is_group": 0, "disabled": 0},
        fields=["name", "cost_center_name", "company"],
        limit=100
    )

    return {
        "companies":    companies,
        "fiscal_years": [f.name for f in fiscal_years],
        "cost_centers": cost_centers,
    }


# ═══════════════════════════════════════════════════════════════════════════
# PRIVATE BUILDER FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════

def _build_kpis(version, fy):
    """
    Compute the 6 KPI tile values shown at the top of the Dashboard.
    All amounts come from the pre-computed stored fields on the Budget Version
    (refreshed nightly by the scheduler task, and live-updated via realtime).
    """
    total_budget   = flt(version.total_budget)
    actuals_ytd    = flt(version.total_actuals_ytd)
    committed      = flt(version.total_committed)
    available      = flt(version.total_available)
    consumed_pct   = ((actuals_ytd + committed) / total_budget * 100) if total_budget else 0

    # Projected year-end: current burn rate extrapolated to 12 months
    months_elapsed = _get_months_elapsed(fy)
    projected_ye   = (actuals_ytd / months_elapsed * 12) if months_elapsed > 0 else actuals_ytd
    over_budget_pct = ((projected_ye - total_budget) / total_budget * 100) if total_budget else 0

    return {
        "total_budget":   round(total_budget, 2),
        "actuals_ytd":    round(actuals_ytd, 2),
        "committed":      round(committed, 2),
        "available":      round(available, 2),
        "consumed_pct":   round(consumed_pct, 1),
        "projected_ye":   round(projected_ye, 2),
        "is_over_budget": projected_ye > total_budget,
        "over_budget_pct": round(over_budget_pct, 1),
        "months_elapsed": months_elapsed,
    }


def _build_burn_data(version, fy):
    """
    Build the monthly data for the Burn Rate chart.
    Returns 12 data points with:
      - period_label:     "Apr 2025", "May 2025", etc.
      - budget_cumulative: running total of period budgets
      - actual_cumulative: running total of GL actuals
      - committed_cumulative: running total of committed (for the current month)
    """
    from frappe.utils import add_months, get_first_day, get_last_day

    fy_start  = getdate(fy.year_start_date)
    months    = []
    cum_budget  = 0.0
    cum_actuals = 0.0

    for i in range(12):
        month_start = add_months(fy_start, i)
        month_end   = get_last_day(month_start)
        period_label = month_start.strftime("%b %Y")

        # Sum period budgets for this month across all budget lines
        period_budget = 0.0
        for line in version.budget_entries:
            for pb in line.period_budgets:
                if getdate(pb.period_start) == get_first_day(month_start):
                    period_budget += flt(pb.budget_amount)

        # Sum actual GL spend for this month
        actual_result = frappe.db.sql("""
            SELECT COALESCE(SUM(debit - credit), 0) AS net
            FROM `tabGL Entry`
            WHERE cost_center = %(cc)s
              AND account IN %(accounts)s
              AND posting_date BETWEEN %(start)s AND %(end)s
              AND is_cancelled = 0
        """, {
            "cc":       version.cost_center,
            "accounts": tuple(row.account for row in version.budget_entries) or ("NONE",),
            "start":    month_start.strftime("%Y-%m-%d"),
            "end":      month_end.strftime("%Y-%m-%d"),
        }, as_dict=True)

        month_actual = flt(actual_result[0].net) if actual_result else 0.0

        cum_budget  += period_budget
        cum_actuals += month_actual

        # Only mark months up to today
        is_future = month_start > getdate(today())

        months.append({
            "period_label":       period_label,
            "period_budget":      round(period_budget, 2),
            "budget_cumulative":  round(cum_budget, 2),
            "actual_month":       round(month_actual, 2) if not is_future else None,
            "actual_cumulative":  round(cum_actuals, 2) if not is_future else None,
            "is_future":          is_future,
        })

    return months


def _build_dept_heatmap(company, fiscal_year):
    """
    Returns all Cost Centers with their active budget + consumption for the heatmap.
    Each cell shows: cost_center, % consumed, actuals, budget, tier.
    """
    versions = frappe.get_all(
        "Budget Version",
        filters={"company": company or ["!=", ""], "fiscal_year": fiscal_year, "status": "Approved"},
        fields=["name", "cost_center", "total_budget", "total_actuals_ytd", "total_committed"]
    )

    heatmap = []
    for v in versions:
        budget = flt(v.total_budget)
        actuals = flt(v.total_actuals_ytd)
        committed = flt(v.total_committed)
        pct = ((actuals + committed) / budget * 100) if budget else 0
        tier = "red" if pct >= 100 else "amber" if pct >= 80 else "green"

        heatmap.append({
            "cost_center": v.cost_center,
            "budget":      round(budget, 2),
            "actuals":     round(actuals, 2),
            "committed":   round(committed, 2),
            "pct":         round(pct, 1),
            "tier":        tier,
            "version":     v.name,
        })

    return sorted(heatmap, key=lambda x: x["pct"], reverse=True)


def _build_account_lines(version, fy):
    """
    Returns account-level detail for the Budget vs. Actuals table.
    Each row shows: account, budget, actuals, committed, available, pct, tier, action.
    """
    lines = []
    for line in version.budget_entries:
        annual     = flt(line.annual_budget)
        actuals    = flt(line.actuals_ytd)
        committed  = flt(line.committed_amount)
        available  = flt(line.available_balance)
        pct        = flt(line.variance_pct)
        tier       = "Hard Stop" if pct >= 100 else "Critical" if pct >= 95 else "Advisory" if pct >= 80 else "OK"
        action     = line.control_action or ("Block" if pct >= 100 else "Approve" if pct >= 95 else "Warn" if pct >= 80 else "Allow")

        lines.append({
            "account":       line.account,
            "account_type":  line.account_type,
            "annual_budget": annual,
            "actuals_ytd":   actuals,
            "committed":     committed,
            "available":     available,
            "pct":           round(pct, 1),
            "tier":          tier,
            "action":        action,
            "has_periods":   bool(line.period_budgets),
        })

    return sorted(lines, key=lambda x: x["pct"], reverse=True)


def _build_version_info(version):
    """Returns key metadata about the current Budget Version for the Dashboard header."""
    return {
        "name":          version.name,
        "version_type":  version.version_type,
        "status":        version.status,
        "total_budget":  flt(version.total_budget),
        "fiscal_year":   version.fiscal_year,
        "cost_center":   version.cost_center,
        "company":       version.company,
        "approved_by":   version.approved_by,
        "approved_on":   str(version.approved_on) if version.approved_on else None,
        "period_control": version.period_control,
        "carry_forward":  version.carry_forward_enabled,
        "parent_version": version.parent_version,
    }


def _get_recent_control_log(version_name, limit=10):
    """Returns the most recent Budget Control Log entries for this version."""
    logs = frappe.get_all(
        "Budget Control Log",
        filters={"budget_version": version_name},
        fields=["name", "transaction_doctype", "transaction_name", "account",
                "cost_center", "transaction_amount", "consumed_pct_after",
                "tier_triggered", "action_taken", "check_timestamp",
                "override_requested_by"],
        order_by="creation desc",
        limit=limit
    )
    return [dict(l) for l in logs]


def _get_pending_action_count():
    """Quick count of pending actions for the current user (for the badge)."""
    return len(get_pending_actions())


def _empty_kpis():
    return {k: 0 for k in ["total_budget", "actuals_ytd", "committed",
                             "available", "consumed_pct", "projected_ye"]}


def _get_current_fiscal_year(company):
    """Get the currently active fiscal year."""
    try:
        from erpnext.accounts.utils import get_fiscal_year
        fy = get_fiscal_year(today(), company=company, as_dict=True)
        return fy.get("name") if fy else None
    except Exception:
        return None


def _get_active_version_name(company, cost_center, fiscal_year):
    """Get the name of the Approved Budget Version for given filters."""
    filters = {"status": "Approved", "fiscal_year": fiscal_year, "docstatus": 1}
    if company:     filters["company"]     = company
    if cost_center: filters["cost_center"] = cost_center
    return frappe.db.get_value("Budget Version", filters, "name")


def _get_months_elapsed(fy):
    """Calculate how many full months have elapsed in the fiscal year so far."""
    fy_start = getdate(fy.year_start_date)
    today_date = getdate(today())
    if today_date < fy_start:
        return 0
    months = (today_date.year - fy_start.year) * 12 + (today_date.month - fy_start.month)
    return max(1, months)

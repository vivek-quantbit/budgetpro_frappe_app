"""BudgetPro — Monthly Scheduler Tasks"""
import frappe
from frappe.utils import today, flt, get_first_day, get_last_day, getdate

def send_monthly_budget_digest():
    """
    Send the Finance Controller and CFO a monthly budget review report.
    Includes all Cost Centers, highlighting over-budget situations.
    """
    try:
        fc_users = frappe.get_all("Has Role",
            filters={"role": ["in", ["Finance Controller", "BudgetPro CFO"]], "parenttype": "User"},
            pluck="parent")

        if not fc_users:
            return

        active_versions = frappe.get_all("Budget Version",
            filters={"status": "Approved", "docstatus": 1},
            fields=["name", "cost_center", "fiscal_year", "total_budget",
                    "total_actuals_ytd", "total_committed", "total_available"])

        rows = ""
        for v in active_versions:
            budget = flt(v.total_budget)
            actuals = flt(v.total_actuals_ytd)
            committed = flt(v.total_committed)
            available = flt(v.total_available)
            pct = ((actuals + committed) / budget * 100) if budget else 0
            bg = "#FFF0F0" if pct >= 100 else "#FFFBEB" if pct >= 80 else "#F0FFF4"
            rows += f"""<tr style="background:{bg}">
              <td>{v.cost_center}</td><td>{v.fiscal_year}</td>
              <td>₹{budget:,.0f}</td><td>₹{actuals:,.0f}</td>
              <td>₹{committed:,.0f}</td><td>₹{available:,.0f}</td>
              <td><b>{pct:.1f}%</b></td></tr>"""

        frappe.sendmail(
            recipients=list(set(fc_users)),
            subject=f"📊 Monthly Budget Review — {today()}",
            message=f"""<h3>BudgetPro — Monthly Budget Review Report</h3>
            <table border="1" cellpadding="6" style="border-collapse:collapse">
            <thead><tr style="background:#0F2A4A;color:#fff">
              <th>Cost Center</th><th>FY</th><th>Budget</th>
              <th>Actuals</th><th>Committed</th><th>Available</th><th>% Used</th>
            </tr></thead><tbody>{rows}</tbody></table>"""
        )
    except Exception:
        frappe.log_error(title="BudgetPro: send_monthly_budget_digest failed",
                         message=frappe.get_traceback())


def lock_closed_periods():
    """
    Lock past fiscal month periods in all active Budget Versions.
    Only runs if lock_closed_periods is enabled in Budget Control Settings.
    """
    try:
        settings = frappe.get_cached_single("Budget Control Settings")
        if not settings.lock_closed_periods:
            return

        today_date = getdate(today())
        active_versions = frappe.get_all("Budget Version",
            filters={"status": "Approved", "docstatus": 1}, pluck="name")

        for vname in active_versions:
            version = frappe.get_doc("Budget Version", vname)
            for line in version.budget_entries:
                for pb in line.period_budgets:
                    if getdate(pb.period_end) < today_date and not pb.is_locked:
                        frappe.db.set_value("Period Budget", pb.name, "is_locked", 1)
    except Exception:
        frappe.log_error(title="BudgetPro: lock_closed_periods failed",
                         message=frappe.get_traceback())

"""
BudgetPro — Projected Year-End Spend Report
Extrapolates current YTD actuals at current burn rate to project full-year spend.
Flags accounts likely to exceed budget before fiscal year end.
"""
import frappe
from frappe.utils import flt, today, getdate

def execute(filters=None):
    from budgetpro.budgetpro.page.budget_dashboard.budget_dashboard import _get_months_elapsed

    columns = [
        {"label": "Cost Center",       "fieldname": "cost_center",  "fieldtype": "Link",     "options": "Cost Center", "width": 160},
        {"label": "Account",           "fieldname": "account",      "fieldtype": "Link",     "options": "Account",     "width": 200},
        {"label": "Annual Budget",     "fieldname": "annual_budget","fieldtype": "Currency", "width": 140},
        {"label": "Actuals YTD",       "fieldname": "actuals_ytd",  "fieldtype": "Currency", "width": 130},
        {"label": "Projected Y/E",     "fieldname": "projected",    "fieldtype": "Currency", "width": 140},
        {"label": "Over/Under",        "fieldname": "delta",        "fieldtype": "Currency", "width": 130},
        {"label": "Risk",              "fieldname": "risk",         "fieldtype": "Data",     "width": 120},
    ]

    versions = frappe.get_all("Budget Version",
        filters={"status": "Approved", "docstatus": 1},
        pluck="name")

    data = []
    for vname in versions:
        version = frappe.get_doc("Budget Version", vname)
        fy = frappe.get_doc("Fiscal Year", version.fiscal_year)
        months_elapsed = _get_months_elapsed(fy)
        if not months_elapsed:
            continue

        for line in version.budget_entries:
            actuals   = flt(line.actuals_ytd)
            annual    = flt(line.annual_budget)
            projected = (actuals / months_elapsed) * 12
            delta     = projected - annual
            risk      = "🔴 HIGH" if delta > 0 else "🟡 WATCH" if projected > annual * 0.9 else "🟢 OK"

            data.append({
                "cost_center":  version.cost_center,
                "account":      line.account,
                "annual_budget": annual,
                "actuals_ytd":  actuals,
                "projected":    round(projected, 2),
                "delta":        round(delta, 2),
                "risk":         risk,
            })

    return columns, sorted(data, key=lambda x: x["delta"], reverse=True)

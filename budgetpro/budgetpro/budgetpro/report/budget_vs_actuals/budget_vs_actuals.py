"""
BudgetPro — Budget vs. Actuals Script Report
Renders: Account, Budget, Actuals YTD, Committed, Available, Variance %, RAG
"""
import frappe
from frappe.utils import flt

def execute(filters=None):
    columns = [
        {"label": "Account",       "fieldname": "account",       "fieldtype": "Link",     "options": "Account",      "width": 200},
        {"label": "Cost Center",   "fieldname": "cost_center",   "fieldtype": "Link",     "options": "Cost Center",  "width": 150},
        {"label": "Annual Budget", "fieldname": "annual_budget", "fieldtype": "Currency", "width": 130},
        {"label": "Actuals YTD",   "fieldname": "actuals_ytd",   "fieldtype": "Currency", "width": 130},
        {"label": "Committed",     "fieldname": "committed",     "fieldtype": "Currency", "width": 120},
        {"label": "Available",     "fieldname": "available",     "fieldtype": "Currency", "width": 120},
        {"label": "Utilisation %", "fieldname": "pct",           "fieldtype": "Percent",  "width": 110},
        {"label": "Tier",          "fieldname": "tier",          "fieldtype": "Data",     "width": 100},
    ]

    filters = filters or {}
    version_filters = {"status": "Approved", "docstatus": 1}
    if filters.get("company"):     version_filters["company"]     = filters["company"]
    if filters.get("cost_center"): version_filters["cost_center"] = filters["cost_center"]
    if filters.get("fiscal_year"): version_filters["fiscal_year"] = filters["fiscal_year"]

    versions = frappe.get_all("Budget Version", filters=version_filters, pluck="name")

    data = []
    for vname in versions:
        version = frappe.get_doc("Budget Version", vname)
        for line in version.budget_entries:
            annual    = flt(line.annual_budget)
            actuals   = flt(line.actuals_ytd)
            committed = flt(line.committed_amount)
            available = flt(line.available_balance)
            pct       = flt(line.variance_pct)
            tier      = "🛑 Hard Stop" if pct >= 100 else "🔶 Critical" if pct >= 95 else "⚡ Advisory" if pct >= 80 else "✓ OK"
            data.append({
                "account":       line.account,
                "cost_center":   version.cost_center,
                "annual_budget": annual,
                "actuals_ytd":   actuals,
                "committed":     committed,
                "available":     available,
                "pct":           pct,
                "tier":          tier,
            })

    return columns, sorted(data, key=lambda x: x["pct"], reverse=True)

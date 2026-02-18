"""BudgetPro — Budget Utilisation Report: Cost Center level RAG summary."""
import frappe
from frappe.utils import flt

def execute(filters=None):
    columns = [
        {"label": "Cost Center",   "fieldname": "cost_center",  "fieldtype": "Link",     "options": "Cost Center", "width": 180},
        {"label": "Fiscal Year",   "fieldname": "fiscal_year",  "fieldtype": "Data",     "width": 100},
        {"label": "Total Budget",  "fieldname": "total_budget", "fieldtype": "Currency", "width": 140},
        {"label": "Actuals YTD",   "fieldname": "actuals_ytd",  "fieldtype": "Currency", "width": 130},
        {"label": "Committed",     "fieldname": "committed",    "fieldtype": "Currency", "width": 120},
        {"label": "Available",     "fieldname": "available",    "fieldtype": "Currency", "width": 120},
        {"label": "Utilisation %", "fieldname": "pct",          "fieldtype": "Percent",  "width": 110},
        {"label": "Status",        "fieldname": "status",       "fieldtype": "Data",     "width": 100},
        {"label": "Version",       "fieldname": "version",      "fieldtype": "Link",     "options": "Budget Version", "width": 160},
    ]
    versions = frappe.get_all("Budget Version",
        filters={"status": "Approved", "docstatus": 1},
        fields=["name", "cost_center", "fiscal_year", "total_budget",
                "total_actuals_ytd", "total_committed", "total_available"])
    data = []
    for v in versions:
        budget  = flt(v.total_budget)
        actuals = flt(v.total_actuals_ytd)
        committed = flt(v.total_committed)
        available = flt(v.total_available)
        pct = ((actuals + committed) / budget * 100) if budget else 0
        status = "🔴 Over Budget" if pct >= 100 else "🟡 Advisory" if pct >= 80 else "🟢 On Track"
        data.append({"cost_center": v.cost_center, "fiscal_year": v.fiscal_year,
            "total_budget": budget, "actuals_ytd": actuals, "committed": committed,
            "available": available, "pct": round(pct, 1), "status": status, "version": v.name})
    return columns, sorted(data, key=lambda x: x["pct"], reverse=True)

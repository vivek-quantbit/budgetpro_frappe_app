"""
BudgetPro — Committed vs. Actuals Report
Shows open PO commitment amounts vs. invoiced actuals per account + cost center.
Identifies at-risk commitments where available budget is near the commitment amount.
"""
import frappe
from frappe.utils import flt

def execute(filters=None):
    columns = [
        {"label": "Cost Center",    "fieldname": "cost_center",  "fieldtype": "Link",     "options": "Cost Center", "width": 160},
        {"label": "Account",        "fieldname": "account",      "fieldtype": "Link",     "options": "Account",     "width": 200},
        {"label": "Annual Budget",  "fieldname": "annual_budget","fieldtype": "Currency", "width": 140},
        {"label": "Actuals YTD",    "fieldname": "actuals_ytd",  "fieldtype": "Currency", "width": 130},
        {"label": "Committed (POs)","fieldname": "committed",    "fieldtype": "Currency", "width": 140},
        {"label": "Available",      "fieldname": "available",    "fieldtype": "Currency", "width": 120},
        {"label": "Risk",           "fieldname": "risk",         "fieldtype": "Data",     "width": 100},
    ]

    versions = frappe.get_all("Budget Version",
        filters={"status": "Approved", "docstatus": 1}, pluck="name")

    data = []
    for vname in versions:
        version = frappe.get_doc("Budget Version", vname)
        for line in version.budget_entries:
            if flt(line.committed_amount) <= 0:
                continue
            annual    = flt(line.annual_budget)
            actuals   = flt(line.actuals_ytd)
            committed = flt(line.committed_amount)
            available = flt(line.available_balance)
            pct       = ((actuals + committed) / annual * 100) if annual else 0
            risk      = "🔴 Over" if pct >= 100 else "🟡 Critical" if pct >= 95 else "🟢 OK"

            data.append({
                "cost_center":  version.cost_center,
                "account":      line.account,
                "annual_budget": annual,
                "actuals_ytd":  actuals,
                "committed":    committed,
                "available":    available,
                "risk":         risk,
            })

    return columns, sorted(data, key=lambda x: x["committed"], reverse=True)

"""
BudgetPro — Version Comparison Report
Side-by-side line diff between any two Budget Versions.
Shows Added / Increased / Decreased / Removed / Unchanged lines with delta amounts.
"""
import frappe
from frappe.utils import flt

def execute(filters=None):
    filters = filters or {}
    v1_name = filters.get("version_1")
    v2_name = filters.get("version_2")

    columns = [
        {"label": "Account",           "fieldname": "account",      "fieldtype": "Link", "options": "Account", "width": 200},
        {"label": "Version 1 Budget",  "fieldname": "v1_amount",    "fieldtype": "Currency", "width": 150},
        {"label": "Version 2 Budget",  "fieldname": "v2_amount",    "fieldtype": "Currency", "width": 150},
        {"label": "Change (₹)",        "fieldname": "change",       "fieldtype": "Currency", "width": 130},
        {"label": "Change (%)",        "fieldname": "change_pct",   "fieldtype": "Percent",  "width": 110},
        {"label": "Status",            "fieldname": "status",       "fieldtype": "Data",     "width": 110},
    ]

    if not v1_name or not v2_name:
        return columns, []

    v1 = frappe.get_doc("Budget Version", v1_name)
    v2 = frappe.get_doc("Budget Version", v2_name)

    v1_map = {row.account: flt(row.annual_budget) for row in v1.budget_entries}
    v2_map = {row.account: flt(row.annual_budget) for row in v2.budget_entries}
    all_accounts = sorted(set(list(v1_map.keys()) + list(v2_map.keys())))

    data = []
    for acc in all_accounts:
        a1 = v1_map.get(acc, 0)
        a2 = v2_map.get(acc, 0)
        change = a2 - a1
        change_pct = (change / a1 * 100) if a1 else 0

        if a1 == 0 and a2 > 0:   status = "➕ Added"
        elif a2 == 0 and a1 > 0: status = "➖ Removed"
        elif change > 0:          status = "⬆ Increased"
        elif change < 0:          status = "⬇ Decreased"
        else:                     status = "= Unchanged"

        data.append({
            "account": acc, "v1_amount": a1, "v2_amount": a2,
            "change": change, "change_pct": round(change_pct, 1), "status": status
        })

    return columns, data

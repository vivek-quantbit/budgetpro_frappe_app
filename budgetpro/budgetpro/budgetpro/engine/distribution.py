"""
BudgetPro — Distribution Engine
=================================
Handles TOP-DOWN budget distribution from a parent Cost Center to its children.

When a Budget Version is approved with distribution_required = 1, this engine:
  1. Finds all child Cost Centers in the ERPNext Cost Center tree
  2. Calculates how much of the parent budget each child should receive
     (using one of 5 distribution methods)
  3. Creates a child Budget Version for each child CC (already Approved)
  4. Runs period spreading on each child version
     (spreading annual amounts across 12 monthly periods)

Distribution Methods (Hierarchy Level):
  - Equal Split:       parent_total / number_of_children
  - Headcount-Based:   proportional to employee count per child CC
  - Prior Year Spend:  proportional to last FY's GL actuals per child CC
  - Manual Weights:    Finance Controller sets % weight per child CC

Period Spreading Methods (per Budget Line):
  - Equal Monthly:     annual / 12
  - Equal Quarterly:   annual / 4, evenly within quarter
  - Seasonal Template: user-defined % weights from Distribution Template
  - Prior Year Actuals: spread matches last year's monthly GL pattern
  - Manual:            user enters each month directly (no spreading)
  - Carry-Forward:     unspent period balance rolls to next month
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, add_months, get_first_day, get_last_day
from dateutil.relativedelta import relativedelta
import calendar


def run_top_down_distribution(version_doc):
    """
    Main entry point. Called from Budget Version on_workflow_action when
    the version is approved and distribution_required = 1.

    Creates one child Budget Version per child Cost Center, then runs
    period spreading on each child version.
    """
    parent_cc = version_doc.cost_center

    # Find direct child Cost Centers in the ERPNext Cost Center tree
    children = frappe.get_all(
        "Cost Center",
        filters={
            "parent_cost_center": parent_cc,
            "company":            version_doc.company,
            "disabled":           0,
        },
        fields=["name", "cost_center_name"]
    )

    if not children:
        # No children — this is a leaf node; just run period spreading on itself
        run_period_spreading(version_doc)
        return

    # Calculate distribution weights based on the selected method
    weights = _get_hierarchy_weights(version_doc, children)

    created_versions = []

    for child in children:
        weight = flt(weights.get(child.name, 0))
        if weight <= 0:
            continue

        # Create the child Budget Version
        child_version = _create_child_version(version_doc, child.name, weight)
        if child_version:
            created_versions.append(child_version.name)
            # Run period spreading on the child version
            run_period_spreading(child_version)

    frappe.logger().info(
        f"BudgetPro Distribution: Created {len(created_versions)} child versions "
        f"from parent {version_doc.name}"
    )

    return created_versions


def _create_child_version(parent_version, child_cc, weight):
    """
    Create a new Budget Version for a child Cost Center.
    Each Budget Line amount is scaled by the distribution weight.
    The child version is immediately set to Approved status.
    """
    child_version = frappe.new_doc("Budget Version")
    child_version.update({
        "company":          parent_version.company,
        "cost_center":      child_cc,
        "fiscal_year":      parent_version.fiscal_year,
        "version_type":     "Original",
        "status":           "Approved",
        "docstatus":        1,
        "parent_version":   parent_version.name,
        "period_control":   parent_version.period_control,
        "carry_forward_enabled": parent_version.carry_forward_enabled,
        "approved_by":      frappe.session.user,
        "approved_on":      frappe.utils.now_datetime(),
    })

    # Scale each budget line by the distribution weight
    for line in parent_version.budget_entries:
        child_amount = flt(line.annual_budget) * flt(weight)
        child_version.append("budget_entries", {
            "account":              line.account,
            "annual_budget":        round(child_amount, 2),
            "distribution_method":  line.distribution_method,
            "distribution_template": line.distribution_template,
            "control_action":       line.control_action,
            "notes":                f"Distributed from {parent_version.name} ({weight*100:.1f}% weight)",
        })

    # Re-compute totals
    child_version.total_budget = sum(flt(r.annual_budget) for r in child_version.budget_entries)

    try:
        child_version.flags.ignore_permissions = True
        child_version.flags.ignore_mandatory   = True
        child_version.insert()
        child_version.submit()
        return child_version
    except Exception:
        frappe.log_error(
            title=f"BudgetPro: Failed to create child version for {child_cc}",
            message=frappe.get_traceback()
        )
        return None


def _get_hierarchy_weights(version_doc, children):
    """
    Calculate the distribution weight (0.0–1.0) for each child CC.
    The weights must sum to approximately 1.0 (100%).

    Returns: dict { child_cc_name: weight_float }
    """
    method = version_doc.hierarchy_distribution_method

    if method == "Equal Split":
        return _equal_split_weights(children)

    elif method == "Headcount-Based":
        return _headcount_weights(version_doc.company, children)

    elif method == "Prior Year Spend":
        return _prior_year_spend_weights(version_doc, children)

    elif method == "Manual Weights":
        return _manual_weights(version_doc, children)

    else:
        # Default fallback: equal split
        return _equal_split_weights(children)


def _equal_split_weights(children):
    """Each child gets an equal share: 1 / n."""
    n = len(children)
    if n == 0:
        return {}
    weight = 1.0 / n
    return {child.name: weight for child in children}


def _headcount_weights(company, children):
    """
    Distribute proportionally to active employee count per Cost Center.
    Uses ERPNext's Employee doctype. Falls back to equal split if no employees found.
    """
    weights = {}
    total_employees = 0

    for child in children:
        count = frappe.db.count(
            "Employee",
            filters={
                "company":     company,
                "cost_center": child.name,
                "status":      "Active",
            }
        )
        weights[child.name] = count
        total_employees += count

    if total_employees == 0:
        return _equal_split_weights(children)

    return {cc: count / total_employees for cc, count in weights.items()}


def _prior_year_spend_weights(version_doc, children):
    """
    Distribute proportionally to last fiscal year's actual GL spend per child CC.
    Queries GL Entry for the previous FY. Falls back to equal split if no data.
    """
    # Get the previous fiscal year's date range
    current_fy = frappe.get_doc("Fiscal Year", version_doc.fiscal_year)
    prev_fy_start = add_months(getdate(current_fy.year_start_date), -12)
    prev_fy_end   = add_months(getdate(current_fy.year_end_date),   -12)

    child_names = [c.name for c in children]
    accounts    = [row.account for row in version_doc.budget_entries]

    if not accounts:
        return _equal_split_weights(children)

    # Query previous year's spend per child CC
    results = frappe.db.sql("""
        SELECT cost_center, SUM(debit - credit) AS net_spend
        FROM `tabGL Entry`
        WHERE company = %(company)s
          AND cost_center IN %(ccs)s
          AND account IN %(accounts)s
          AND posting_date BETWEEN %(start)s AND %(end)s
          AND is_cancelled = 0
        GROUP BY cost_center
    """, {
        "company":  version_doc.company,
        "ccs":      tuple(child_names) if len(child_names) > 1 else (child_names[0],),
        "accounts": tuple(accounts) if len(accounts) > 1 else (accounts[0],),
        "start":    prev_fy_start,
        "end":      prev_fy_end,
    }, as_dict=True)

    if not results:
        return _equal_split_weights(children)

    spend_map   = {r.cost_center: flt(r.net_spend) for r in results}
    total_spend = sum(spend_map.values())

    if total_spend <= 0:
        return _equal_split_weights(children)

    return {
        child.name: spend_map.get(child.name, 0) / total_spend
        for child in children
    }


def _manual_weights(version_doc, children):
    """
    Read manually configured weights from a child table on the Budget Version.
    Expects a 'distribution_weights' table with fields: cost_center, weight_pct.
    Falls back to equal split if not configured.
    """
    weights = {}
    if hasattr(version_doc, "distribution_weights") and version_doc.distribution_weights:
        total = sum(flt(r.weight_pct) for r in version_doc.distribution_weights)
        for row in version_doc.distribution_weights:
            if row.cost_center:
                weights[row.cost_center] = flt(row.weight_pct) / (total or 100)
    if not weights:
        return _equal_split_weights(children)
    return weights


# ═══════════════════════════════════════════════════════════════════════════
# PERIOD SPREADING
# ═══════════════════════════════════════════════════════════════════════════

def run_period_spreading(version_doc):
    """
    For each Budget Line, generate 12 monthly Period Budget rows
    by spreading the annual amount according to the line's distribution_method.

    This is called automatically on approval for all affected versions.
    """
    fy = frappe.get_doc("Fiscal Year", version_doc.fiscal_year)
    fy_start = getdate(fy.year_start_date)

    for line in version_doc.budget_entries:
        method = line.distribution_method or "Equal Monthly"

        # Generate monthly amounts using the appropriate method
        monthly_amounts = _calculate_monthly_amounts(
            annual       = flt(line.annual_budget),
            method       = method,
            template_name = line.distribution_template,
            fy_start     = fy_start,
            version_doc  = version_doc,
            account      = line.account,
        )

        # Clear any existing period rows and replace with new ones
        line.period_budgets = []

        for i, (month_start, month_end, amount) in enumerate(monthly_amounts):
            line.append("period_budgets", {
                "period_label":   month_start.strftime("%b %Y"),
                "period_start":   month_start.strftime("%Y-%m-%d"),
                "period_end":     month_end.strftime("%Y-%m-%d"),
                "budget_amount":  round(amount, 2),
                "actuals_amount": 0,
                "variance_amount": round(amount, 2),  # Will be updated by scheduler
                "is_locked":      0,
            })

    version_doc.save(ignore_permissions=True)


def _calculate_monthly_amounts(annual, method, template_name, fy_start, version_doc, account):
    """
    Generate a list of 12 (period_start, period_end, amount) tuples.
    The amounts sum to the annual budget (with minor rounding adjustments).
    """
    months = _get_12_months(fy_start)

    if method == "Equal Monthly":
        # Simple: annual / 12 for every month
        monthly = annual / 12
        amounts = [monthly] * 12

    elif method == "Equal Quarterly":
        # Divide into 4 equal quarters; within each quarter, months are equal
        quarterly = annual / 4
        monthly_in_quarter = quarterly / 3
        amounts = [monthly_in_quarter] * 12

    elif method == "Seasonal Template" and template_name:
        # Look up the template and apply % weights
        amounts = _apply_seasonal_template(annual, template_name)

    elif method == "Prior Year Actuals":
        # Mirror last year's monthly spend pattern
        amounts = _prior_year_monthly_pattern(
            annual, account, version_doc.cost_center, version_doc.fiscal_year, fy_start
        )

    elif method in ("Manual", "Carry-Forward"):
        # Manual or Carry-Forward: distribute equally as starting point
        # The user or scheduler will adjust carry-forward amounts nightly
        monthly = annual / 12
        amounts = [monthly] * 12

    else:
        monthly = annual / 12
        amounts = [monthly] * 12

    # Adjust the last month to absorb any rounding difference
    # so amounts always sum EXACTLY to the annual budget
    if amounts:
        rounding_diff = annual - sum(amounts)
        amounts[-1] += rounding_diff

    return [
        (month_start, month_end, max(0, amounts[i]))
        for i, (month_start, month_end) in enumerate(months)
    ]


def _get_12_months(fy_start):
    """
    Generate (period_start, period_end) for 12 consecutive months
    starting from the fiscal year start date.
    """
    months = []
    current = fy_start
    for _ in range(12):
        first = get_first_day(current)
        last  = get_last_day(current)
        months.append((first, last))
        current = add_months(current, 1)
    return months


def _apply_seasonal_template(annual, template_name):
    """Apply a Distribution Template's percentage weights to the annual amount."""
    template = frappe.get_doc("Distribution Template", template_name)
    if not template.details:
        return [annual / 12] * 12

    # Sort by month_number to ensure correct order
    details = sorted(template.details, key=lambda d: d.month_number)

    total_weight = sum(flt(d.weight_pct) for d in details)
    if total_weight <= 0:
        return [annual / 12] * 12

    amounts = []
    for d in details[:12]:
        amounts.append(annual * (flt(d.weight_pct) / total_weight))

    # Pad to 12 if template has fewer months
    while len(amounts) < 12:
        amounts.append(0)

    return amounts[:12]


def _prior_year_monthly_pattern(annual, account, cost_center, fiscal_year, fy_start):
    """
    Mirror last year's monthly spending pattern.
    Queries GL Entry for the previous fiscal year, normalized to the annual budget.
    """
    # Calculate previous year date range
    prev_start = add_months(fy_start, -12)
    prev_end   = add_months(fy_start, 0)

    results = frappe.db.sql("""
        SELECT
            MONTH(posting_date)     AS month_num,
            SUM(debit - credit)     AS net_amount
        FROM `tabGL Entry`
        WHERE cost_center = %(cc)s
          AND account = %(account)s
          AND posting_date BETWEEN %(start)s AND %(end)s
          AND is_cancelled = 0
        GROUP BY MONTH(posting_date)
        ORDER BY MONTH(posting_date)
    """, {
        "cc":      cost_center,
        "account": account,
        "start":   prev_start,
        "end":     prev_end,
    }, as_dict=True)

    if not results:
        return [annual / 12] * 12

    # Build a month→amount dict (fiscal year may not start in Jan)
    month_map  = {r.month_num: flt(r.net_amount) for r in results}
    total_prev = sum(month_map.values())

    if total_prev <= 0:
        return [annual / 12] * 12

    # Map to 12 fiscal months in order
    amounts = []
    for i in range(12):
        month_num = ((fy_start.month - 1 + i) % 12) + 1
        prev_amount = month_map.get(month_num, 0)
        amounts.append(annual * (prev_amount / total_prev))

    return amounts

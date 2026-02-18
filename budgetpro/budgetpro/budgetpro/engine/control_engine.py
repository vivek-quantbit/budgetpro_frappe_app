"""
BudgetPro — Budget Control Engine
===================================
This is the heart of BudgetPro. Every transaction that could consume budget
runs through this module before being committed to the GL.

The engine implements a THREE-TIER enforcement model:

  TIER 1 — ADVISORY  (≥80%)  : Warn user, allow transaction, log + notify
  TIER 2 — CRITICAL  (≥95%)  : Hold transaction, route for override approval
  TIER 3 — HARD STOP (≥100%) : Block submission entirely via frappe.throw()

Key design principles:
  - COMMITTED spend (open POs) is tracked alongside ACTUAL spend
  - Available Balance = Annual Budget - Actuals YTD - Committed
  - All checks are logged immutably in Budget Control Log for audit
  - Thresholds are configurable globally and overridable per-line
  - Period control can enforce MONTHLY limits, not just annual totals

All functions are registered in hooks.py as document event handlers.
They run in the Frappe request lifecycle BEFORE the GL entries are written.
"""

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime, add_days, today
from frappe.utils.data import get_first_day, get_last_day


# ═══════════════════════════════════════════════════════════════════════════
# PUBLIC ENTRY POINTS — called from hooks.py
# ═══════════════════════════════════════════════════════════════════════════

def check_budget_before_submit(doc, method=None):
    """
    Main entry point for all 'before_submit' hooks.
    Called for: Purchase Invoice, Journal Entry, Expense Claim, Payment Entry.

    This function:
      1. Checks if the engine is enabled in Budget Control Settings
      2. Extracts all expense lines from the document
      3. For each line, finds the active Budget Version
      4. Computes current consumption + this transaction's impact
      5. Determines which tier is triggered
      6. Enforces the appropriate action (warn / hold / block)
    """
    settings = _get_settings()

    # Master switch — if control is off, skip everything
    if not settings.enable_budget_control:
        return

    # Extract the expense lines from whichever doctype is submitting
    expense_lines = _extract_expense_lines(doc)

    for line in expense_lines:
        account     = line.get("account") or line.get("expense_account")
        cost_center = line.get("cost_center")
        amount      = flt(line.get("debit") or line.get("amount") or line.get("base_amount"))

        # Skip lines without the required fields — they're not budget-relevant
        if not account or not cost_center or amount <= 0:
            continue

        # Determine the fiscal year from the document's posting date
        posting_date = getdate(doc.get("posting_date") or today())
        fiscal_year  = _get_fiscal_year(posting_date, doc.company)

        if not fiscal_year:
            continue  # No fiscal year configured — can't check

        # Find the Active, Approved Budget Version for this CC + FY
        version = _get_active_version(doc.company, cost_center, fiscal_year)

        if not version:
            # No budget defined for this CC — configurable: skip or warn
            if settings.get("warn_on_no_budget"):
                frappe.msgprint(
                    _("No active budget found for {0} in {1}. "
                      "Transaction will proceed without budget check.").format(
                        cost_center, fiscal_year),
                    indicator="orange"
                )
            continue

        # Find the specific Budget Line for this account within the version
        budget_line = _get_budget_line(version, account)

        if not budget_line:
            continue  # Account not budgeted in this version — skip

        # ── Compute current consumption ──────────────────────────────────
        actuals_ytd  = _get_actuals_ytd(cost_center, account, fiscal_year, posting_date, doc.name, doc.doctype)
        committed    = _get_committed(cost_center, account, doc.name, doc.doctype) if settings.enable_committed_tracking else 0
        annual_budget = flt(budget_line.annual_budget)

        # What % would be consumed AFTER this transaction?
        consumed_after = actuals_ytd + committed + amount
        consumed_pct   = (consumed_after / annual_budget * 100) if annual_budget else 0

        # ── Optional: Period-level check ─────────────────────────────────
        if version.period_control:
            period_pct = _check_period_budget(
                budget_line, posting_date, cost_center, account, fiscal_year, amount, doc
            )
            # Use the WORSE of annual vs. period consumption
            consumed_pct = max(consumed_pct, period_pct)

        # ── Determine which tier is triggered ────────────────────────────
        tier = _resolve_tier(settings, consumed_pct)

        # ── Resolve the effective action for this specific line ───────────
        # Line-level override > account-level > global setting
        action = _resolve_action(settings, budget_line, tier)

        # ── Create the immutable audit log entry ─────────────────────────
        log_name = _create_control_log(
            doc         = doc,
            account     = account,
            cost_center = cost_center,
            amount      = amount,
            version_name= version.name,
            annual_budget    = annual_budget,
            actuals_before   = actuals_ytd,
            committed_before = committed,
            consumed_pct     = round(consumed_pct, 1),
            tier        = tier,
            action      = _map_action_to_log(action, tier),
        )

        # ── Enforce the action ───────────────────────────────────────────
        if tier == "OK":
            continue  # Under threshold — no action needed

        elif tier == "Advisory":
            # TIER 1: Warn but allow
            _fire_advisory_notification(doc, account, cost_center, consumed_pct, version, settings)
            frappe.msgprint(
                _get_message(settings.advisory_message, consumed_pct, annual_budget - actuals_ytd - committed),
                indicator="orange",
                title=_("⚡ Budget Advisory")
            )

        elif tier == "Critical":
            if action == "Warn":
                # Critical zone but this line is configured as warn-only
                _fire_critical_notification(doc, account, cost_center, consumed_pct, version, settings)
                frappe.msgprint(
                    _get_message(settings.critical_message, consumed_pct, annual_budget - actuals_ytd - committed),
                    indicator="orange",
                    title=_("🔶 Budget Critical — Warning")
                )
            else:
                # TIER 2: Hold and route for override approval
                _fire_critical_notification(doc, account, cost_center, consumed_pct, version, settings)
                _create_override_request(doc, account, cost_center, amount, consumed_pct, version, log_name)
                frappe.throw(
                    _get_message(settings.critical_message, consumed_pct, annual_budget - actuals_ytd - committed) +
                    _("<br><br>An override request has been created (Ref: {0}). "
                      "The Finance Controller has been notified.").format(log_name),
                    title=_("🔶 Budget Critical — Override Required")
                )

        elif tier == "Hard Stop":
            # TIER 3: Block completely
            _fire_hardstop_notification(doc, account, cost_center, consumed_pct, version, settings)
            available = annual_budget - actuals_ytd - committed
            frappe.throw(
                _get_message(settings.hard_stop_message, consumed_pct, available),
                title=_("🛑 Budget Exceeded — Transaction Blocked")
            )


def encumber_purchase_order(doc, method=None):
    """
    Called on Purchase Order on_submit.
    Records the PO value as COMMITTED spend on the matching Budget Line.
    This is 'encumbrance accounting' — the budget is reserved before the invoice arrives.

    Effect: Available Balance = Budget - Actuals - Committed
            The committed amount is deducted from available balance immediately on PO submit.
    """
    settings = _get_settings()
    if not settings.enable_budget_control or not settings.enable_committed_tracking:
        return

    for item in doc.items:
        account     = item.get("expense_account")
        cost_center = item.get("cost_center")
        amount      = flt(item.base_amount)

        if not account or not cost_center or amount <= 0:
            continue

        fiscal_year = _get_fiscal_year(getdate(doc.transaction_date), doc.company)
        if not fiscal_year:
            continue

        version = _get_active_version(doc.company, cost_center, fiscal_year)
        if not version:
            continue

        budget_line = _get_budget_line(version, account)
        if not budget_line:
            continue

        # Increase committed amount on the Budget Line
        new_committed = flt(budget_line.committed_amount) + amount
        frappe.db.set_value(
            "Budget Line", budget_line.name, {
                "committed_amount": new_committed,
                "available_balance": flt(budget_line.annual_budget) - flt(budget_line.actuals_ytd) - new_committed,
                "variance_pct": round(
                    ((flt(budget_line.actuals_ytd) + new_committed) / flt(budget_line.annual_budget) * 100)
                    if flt(budget_line.annual_budget) else 0, 1
                )
            }
        )

    # Push realtime update so the Dashboard reflects the new committed amount
    _push_realtime_update(doc.company)


def release_purchase_order(doc, method=None):
    """
    Called on Purchase Order on_cancel.
    Reverses the committed spend that was encumbered on PO submit.
    This frees up the budget for other transactions.
    """
    settings = _get_settings()
    if not settings.enable_budget_control or not settings.enable_committed_tracking:
        return

    for item in doc.items:
        account     = item.get("expense_account")
        cost_center = item.get("cost_center")
        amount      = flt(item.base_amount)

        if not account or not cost_center or amount <= 0:
            continue

        fiscal_year = _get_fiscal_year(getdate(doc.transaction_date), doc.company)
        if not fiscal_year:
            continue

        version = _get_active_version(doc.company, cost_center, fiscal_year)
        if not version:
            continue

        budget_line = _get_budget_line(version, account)
        if not budget_line:
            continue

        # Decrease committed amount — floor at 0 to avoid negative committed
        new_committed = max(0, flt(budget_line.committed_amount) - amount)
        frappe.db.set_value(
            "Budget Line", budget_line.name, {
                "committed_amount": new_committed,
                "available_balance": flt(budget_line.annual_budget) - flt(budget_line.actuals_ytd) - new_committed,
            }
        )

    _push_realtime_update(doc.company)


def flag_material_request(doc, method=None):
    """
    Called on Material Request on_submit (optional feature).
    Creates an advisory log entry only — does not block or encumber.
    Useful for early visibility of upcoming spend.
    """
    settings = _get_settings()
    if not settings.enable_budget_control or not settings.include_material_request:
        return

    for item in doc.items:
        if item.get("expense_account") and item.get("cost_center"):
            frappe.msgprint(
                _("Material Request {0} noted against budget for {1}.").format(
                    doc.name, item.cost_center),
                indicator="blue"
            )


# ═══════════════════════════════════════════════════════════════════════════
# PRIVATE HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def _get_settings():
    """Cache and return Budget Control Settings single doctype."""
    return frappe.get_cached_single("Budget Control Settings")


def _get_active_version(company, cost_center, fiscal_year):
    """
    Fetch the currently Active (Approved) Budget Version for a given
    Company + Cost Center + Fiscal Year combination.

    We use a direct DB query (not frappe.get_doc) for performance — this
    function is called for every line of every submitted transaction.
    """
    version_name = frappe.db.get_value(
        "Budget Version",
        {
            "company":     company,
            "cost_center": cost_center,
            "fiscal_year": fiscal_year,
            "status":      "Approved",
            "docstatus":   1,
        },
        "name"
    )
    if version_name:
        return frappe.get_doc("Budget Version", version_name)
    return None


def _get_budget_line(version_doc, account):
    """
    Find the Budget Line row within a version that matches the given account.
    Returns the child doc row or None if this account is not budgeted.
    """
    for line in version_doc.budget_entries:
        if line.account == account:
            return line
    return None


def _get_actuals_ytd(cost_center, account, fiscal_year, posting_date, exclude_docname, exclude_doctype):
    """
    Query actual GL spend for this cost center + account from the start of
    the fiscal year up to (but not including) the current transaction.

    We exclude the current document to get the 'before' figure, which lets
    us show exactly what the consumption will be AFTER this transaction.
    """
    fy_start = frappe.db.get_value("Fiscal Year", fiscal_year, "year_start_date")
    if not fy_start:
        return 0.0

    result = frappe.db.sql("""
        SELECT COALESCE(SUM(gle.debit - gle.credit), 0) AS net_amount
        FROM `tabGL Entry` gle
        WHERE gle.cost_center = %(cc)s
          AND gle.account = %(account)s
          AND gle.posting_date BETWEEN %(from_date)s AND %(to_date)s
          AND gle.is_cancelled = 0
          AND NOT (gle.voucher_type = %(ex_type)s AND gle.voucher_no = %(ex_name)s)
    """, {
        "cc":        cost_center,
        "account":   account,
        "from_date": fy_start,
        "to_date":   posting_date,
        "ex_type":   exclude_doctype,
        "ex_name":   exclude_docname,
    }, as_dict=True)

    return flt(result[0].net_amount) if result else 0.0


def _get_committed(cost_center, account, exclude_docname, exclude_doctype):
    """
    Sum of open Purchase Order line amounts for this cost_center + account.
    'Open' means: submitted, not cancelled, not fully received/invoiced.

    This gives us the ENCUMBERED amount — spend committed but not yet invoiced.
    """
    result = frappe.db.sql("""
        SELECT COALESCE(SUM(poi.base_amount), 0) AS committed
        FROM `tabPurchase Order Item` poi
        INNER JOIN `tabPurchase Order` po ON po.name = poi.parent
        WHERE poi.cost_center = %(cc)s
          AND poi.expense_account = %(account)s
          AND po.docstatus = 1
          AND po.status NOT IN ('Cancelled', 'Closed', 'Completed')
          AND poi.qty > poi.received_qty
          AND po.name != %(ex_name)s
    """, {
        "cc":      cost_center,
        "account": account,
        "ex_name": exclude_docname or "NONE",
    }, as_dict=True)

    return flt(result[0].committed) if result else 0.0


def _get_fiscal_year(posting_date, company):
    """Look up the fiscal year name for a given posting date and company."""
    try:
        from erpnext.accounts.utils import get_fiscal_year
        fy = get_fiscal_year(posting_date, company=company, as_dict=True)
        return fy.get("name") if fy else None
    except Exception:
        return None


def _check_period_budget(budget_line, posting_date, cost_center, account, fiscal_year, amount, doc):
    """
    When period_control is enabled, check the MONTHLY budget, not just annual.
    Returns the period consumption percentage after this transaction.
    """
    period_start = get_first_day(posting_date)
    period_end   = get_last_day(posting_date)

    # Find the Period Budget row for this month
    period_row = None
    for pb in budget_line.period_budgets:
        if getdate(pb.period_start) == period_start:
            period_row = pb
            break

    if not period_row or not flt(period_row.budget_amount):
        return 0.0  # No period budget defined — skip period check

    # Get period actuals (just this month)
    period_actuals_result = frappe.db.sql("""
        SELECT COALESCE(SUM(debit - credit), 0) AS net
        FROM `tabGL Entry`
        WHERE cost_center = %(cc)s
          AND account = %(account)s
          AND posting_date BETWEEN %(start)s AND %(end)s
          AND is_cancelled = 0
          AND NOT (voucher_type = %(dt)s AND voucher_no = %(name)s)
    """, {
        "cc":      cost_center,
        "account": account,
        "start":   period_start,
        "end":     period_end,
        "dt":      doc.doctype,
        "name":    doc.name,
    }, as_dict=True)

    period_actuals = flt(period_actuals_result[0].net) if period_actuals_result else 0.0
    period_budget  = flt(period_row.budget_amount)
    period_pct     = ((period_actuals + amount) / period_budget * 100) if period_budget else 0

    return period_pct


def _resolve_tier(settings, consumed_pct):
    """
    Determine which enforcement tier applies based on the consumption percentage.
    Tiers are checked from most severe to least severe.
    """
    if consumed_pct >= flt(settings.hard_stop_threshold):
        return "Hard Stop"
    elif consumed_pct >= flt(settings.critical_threshold):
        return "Critical"
    elif consumed_pct >= flt(settings.advisory_threshold):
        return "Advisory"
    return "OK"


def _resolve_action(settings, budget_line, tier):
    """
    Determine the effective action for a given tier.
    Priority: Budget Line override > global settings default.

    For Advisory tier: always Warn
    For Critical tier: Warn, Approve (hold), or Block (configurable)
    For Hard Stop: always Block
    """
    if tier == "Advisory":
        return "Warn"
    elif tier == "Hard Stop":
        return "Block"
    elif tier == "Critical":
        # Line-level override takes precedence
        if budget_line.control_action:
            return budget_line.control_action
        return "Approve"  # Default: hold for approval
    return "Allow"


def _map_action_to_log(action, tier):
    """Convert internal action name to the Budget Control Log 'action_taken' value."""
    if tier == "OK":
        return "Allowed"
    mapping = {
        "Warn":    "Warned",
        "Approve": "Held for Override",
        "Block":   "Blocked",
        "Allow":   "Allowed",
    }
    return mapping.get(action, "Allowed")


def _extract_expense_lines(doc):
    """
    Extract budget-relevant lines from different document types.
    Each doctype stores expense account and cost center in different child tables.
    Returns a standardised list of dicts with 'account', 'cost_center', 'amount'.
    """
    doctype = doc.doctype
    lines   = []

    if doctype == "Purchase Invoice":
        # PI items have expense_account + cost_center
        for item in doc.items:
            lines.append({
                "account":     item.get("expense_account"),
                "cost_center": item.get("cost_center"),
                "amount":      flt(item.base_amount),
            })

    elif doctype == "Journal Entry":
        # JE accounts table — only debit lines consume budget
        for acc in doc.accounts:
            if flt(acc.debit_in_account_currency) > 0:
                lines.append({
                    "account":     acc.account,
                    "cost_center": acc.cost_center,
                    "amount":      flt(acc.debit_in_account_currency),
                })

    elif doctype == "Expense Claim":
        # Expense Claim details table
        for expense in doc.expenses:
            lines.append({
                "account":     expense.get("default_account"),
                "cost_center": doc.cost_center,
                "amount":      flt(expense.amount),
            })

    elif doctype == "Payment Entry":
        # Payment Entry — deductions / charges table
        for ded in doc.get("deductions") or []:
            if flt(ded.amount) > 0:
                lines.append({
                    "account":     ded.account,
                    "cost_center": ded.get("cost_center") or doc.cost_center,
                    "amount":      flt(ded.amount),
                })

    return lines


def _create_control_log(doc, account, cost_center, amount, version_name,
                         annual_budget, actuals_before, committed_before,
                         consumed_pct, tier, action):
    """
    Create an immutable Budget Control Log entry for every check performed.
    This is the audit trail — Finance teams can see exactly what was checked,
    what the consumption was, and what action was taken.
    """
    try:
        log = frappe.new_doc("Budget Control Log")
        log.update({
            "transaction_doctype": doc.doctype,
            "transaction_name":    doc.name,
            "posting_date":        doc.get("posting_date") or today(),
            "company":             doc.company,
            "cost_center":         cost_center,
            "account":             account,
            "budget_version":      version_name,
            "annual_budget":       annual_budget,
            "actuals_before":      actuals_before,
            "committed_before":    committed_before,
            "transaction_amount":  amount,
            "consumed_pct_after":  consumed_pct,
            "tier_triggered":      tier,
            "action_taken":        action,
            "override_requested_by": frappe.session.user if tier == "Critical" else None,
            "check_timestamp":     now_datetime(),
        })
        log.flags.ignore_permissions = True
        log.insert()
        return log.name
    except Exception:
        # Log errors should never block the transaction check
        frappe.log_error(title="BudgetPro: Control Log Insert Error", message=frappe.get_traceback())
        return None


def _create_override_request(doc, account, cost_center, amount, consumed_pct, version, log_name):
    """
    For CRITICAL tier: create a formal override request notification
    and assign it to the Finance Controller for approval.
    """
    finance_controller = _get_finance_controller(version.company)
    if not finance_controller:
        return

    # Create a ToDo for the Finance Controller
    frappe.get_doc({
        "doctype":       "ToDo",
        "owner":         finance_controller,
        "assigned_by":   frappe.session.user,
        "description":   f"Budget Override Required: {doc.doctype} {doc.name}\n"
                         f"Account: {account} | Cost Center: {cost_center}\n"
                         f"Amount: {amount:,.2f} | Budget consumed: {consumed_pct:.1f}%\n"
                         f"Control Log: {log_name}",
        "reference_type": "Budget Control Log",
        "reference_name": log_name,
        "priority":       "High",
    }).insert(ignore_permissions=True)


def _get_finance_controller(company):
    """Find a user with Finance Controller role for the given company."""
    users = frappe.get_all(
        "Has Role",
        filters={"role": "Finance Controller", "parenttype": "User"},
        pluck="parent",
        limit=1
    )
    return users[0] if users else None


def _get_message(template, consumed_pct, available):
    """
    Render a notification message template with actual values.
    Supports {pct} and {available} placeholders.
    """
    import locale
    try:
        avail_fmt = f"₹{available:,.0f}"
    except Exception:
        avail_fmt = str(available)

    return (template or "").\
        replace("{pct}", f"{consumed_pct:.1f}").\
        replace("{available}", avail_fmt)


def _fire_advisory_notification(doc, account, cost_center, consumed_pct, version, settings):
    """Send advisory notification to Cost Center owner."""
    if not settings.notify_cc_owner_on_advisory:
        return
    cc_owner = frappe.db.get_value("Cost Center", cost_center, "budget_owner")
    if cc_owner:
        frappe.sendmail(
            recipients=[cc_owner],
            subject=_("⚡ Budget Advisory: {0} at {1:.0f}%").format(account, consumed_pct),
            message=_(
                "Budget Advisory for <b>{0}</b> in Cost Center <b>{1}</b>.<br><br>"
                "Current consumption: <b>{2:.1f}%</b><br>"
                "Budget Version: {3}<br>"
                "Triggered by: {4} {5}<br><br>"
                "No action required — this is for your awareness."
            ).format(account, cost_center, consumed_pct, version.name, doc.doctype, doc.name)
        )


def _fire_critical_notification(doc, account, cost_center, consumed_pct, version, settings):
    """Send critical notification to Finance Controller."""
    if not settings.notify_finance_on_critical:
        return
    fc = _get_finance_controller(version.company)
    if fc:
        frappe.sendmail(
            recipients=[fc],
            subject=_("🔶 Budget Critical: {0} at {1:.0f}%").format(account, consumed_pct),
            message=_(
                "Budget Critical hold for <b>{0}</b> in Cost Center <b>{1}</b>.<br><br>"
                "Consumption: <b>{2:.1f}%</b><br>"
                "Transaction: {3} {4} has been held.<br>"
                "Please review and approve or reject the override request."
            ).format(account, cost_center, consumed_pct, doc.doctype, doc.name)
        )


def _fire_hardstop_notification(doc, account, cost_center, consumed_pct, version, settings):
    """Send hard stop notification to CFO."""
    if not settings.notify_cfo_on_hardstop:
        return
    cfo_users = frappe.get_all(
        "Has Role",
        filters={"role": "BudgetPro CFO", "parenttype": "User"},
        pluck="parent",
        limit=3
    )
    if cfo_users:
        frappe.sendmail(
            recipients=cfo_users,
            subject=_("🛑 Budget Hard Stop: {0} BLOCKED").format(account),
            message=_(
                "A transaction was BLOCKED by the Budget Control Engine.<br><br>"
                "Account: <b>{0}</b> | Cost Center: <b>{1}</b><br>"
                "Consumption: <b>{2:.1f}%</b><br>"
                "Blocked: {3} {4}<br>"
                "Requested by: {5}<br><br>"
                "A Budget Revision is required to proceed."
            ).format(account, cost_center, consumed_pct, doc.doctype, doc.name, frappe.session.user)
        )


def _push_realtime_update(company):
    """
    Broadcast a realtime event via Frappe's Socket.io.
    The Dashboard JavaScript subscribes to this event and refreshes KPIs
    without requiring a page reload.
    """
    frappe.publish_realtime(
        event="budgetpro_data_changed",
        message={"company": company, "ts": str(now_datetime())},
        room="budget_dashboard"
    )

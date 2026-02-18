"""
BudgetPro — Budget Line Controller
=====================================
Validates individual budget line entries within a Budget Version.
Called by Frappe when the parent Budget Version is saved.
"""
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class BudgetLine(Document):

    def validate(self):
        """
        Validate this budget line row before the parent version is saved.
        Ensures account type compatibility and non-negative amounts.
        """
        self._validate_account_type()
        self._validate_positive_budget()
        self._validate_distribution_template()
        self._compute_available_balance()

    def _validate_account_type(self):
        """
        Budget lines should only track expense or income accounts.
        Asset/liability/equity accounts don't belong in operational budgets.
        """
        if not self.account:
            return
        account_type = frappe.db.get_value("Account", self.account, "account_type")
        allowed_types = ["Expense Account", "Income Account", "Direct Expense",
                         "Indirect Expense", "Direct Income", "Indirect Income", "Cost of Goods Sold"]
        if account_type and account_type not in allowed_types:
            frappe.throw(
                _("Account {0} (type: {1}) is not an expense or income account. "
                  "Budget lines should only reference P&L accounts.").format(
                    self.account, account_type),
                title=_("Invalid Account Type")
            )

    def _validate_positive_budget(self):
        """Annual budget amount must be positive."""
        if flt(self.annual_budget) < 0:
            frappe.throw(
                _("Annual budget for account {0} cannot be negative. "
                  "Use 0 if this account should not be budgeted.").format(self.account),
                title=_("Negative Budget Amount")
            )

    def _validate_distribution_template(self):
        """If Seasonal Template is selected, a template must be specified."""
        if self.distribution_method == "Seasonal Template" and not self.distribution_template:
            frappe.throw(
                _("Please select a Distribution Template for account {0} "
                  "when using 'Seasonal Template' distribution method.").format(self.account),
                title=_("Distribution Template Required")
            )

    def _compute_available_balance(self):
        """
        Recompute the available balance from stored actuals + committed.
        This runs on every save to keep the field in sync.
        Note: actuals_ytd and committed_amount are updated by the scheduler
              and the control engine — this just re-derives available_balance.
        """
        annual    = flt(self.annual_budget)
        actuals   = flt(self.actuals_ytd)
        committed = flt(self.committed_amount)
        self.available_balance = annual - actuals - committed
        self.variance_pct = round(
            ((actuals + committed) / annual * 100) if annual else 0, 1
        )

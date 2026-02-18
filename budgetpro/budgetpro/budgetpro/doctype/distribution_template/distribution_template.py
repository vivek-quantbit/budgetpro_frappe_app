"""
BudgetPro — Distribution Template Controller
Validates that monthly weight percentages sum to 100%.
"""
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class DistributionTemplate(Document):

    def validate(self):
        """Ensure all monthly weights sum to exactly 100%."""
        if not self.details:
            frappe.throw(_("A Distribution Template must have at least one monthly weight entry."))

        total = sum(flt(row.weight_pct) for row in self.details)
        self.total_weight = round(total, 2)

        if abs(total - 100.0) > 0.01:
            frappe.throw(
                _("Monthly weights must sum to 100%. Current total: {0}%. "
                  "Please adjust the weights to sum to exactly 100.").format(round(total, 2)),
                title=_("Weights Must Sum to 100%")
            )

        # Populate month labels if blank
        month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        for row in self.details:
            if row.month_number and not row.month_label:
                idx = (int(row.month_number) - 1) % 12
                row.month_label = month_names[idx]

"""
BudgetPro — Budget Control Settings Controller
Validates threshold ordering (Advisory < Critical < Hard Stop).
"""
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class BudgetControlSettings(Document):

    def validate(self):
        """Ensure thresholds are logically ordered: Advisory < Critical < Hard Stop."""
        advisory  = flt(self.advisory_threshold)
        critical  = flt(self.critical_threshold)
        hard_stop = flt(self.hard_stop_threshold)

        if advisory >= critical:
            frappe.throw(
                _("Advisory Threshold ({0}%) must be less than Critical Threshold ({1}%).").format(
                    advisory, critical),
                title=_("Invalid Threshold Configuration")
            )

        if critical >= hard_stop:
            frappe.throw(
                _("Critical Threshold ({0}%) must be less than Hard Stop Threshold ({1}%).").format(
                    critical, hard_stop),
                title=_("Invalid Threshold Configuration")
            )

        if hard_stop > 200:
            frappe.throw(
                _("Hard Stop Threshold cannot exceed 200%. Typical setting is 100%."),
                title=_("Unrealistic Hard Stop Threshold")
            )

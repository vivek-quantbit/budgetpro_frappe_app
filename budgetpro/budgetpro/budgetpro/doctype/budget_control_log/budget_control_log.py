"""
BudgetPro — Budget Control Log Controller
==========================================
The Budget Control Log is an IMMUTABLE audit trail.
No field should ever be edited after creation.
This controller enforces that guarantee.
"""
import frappe
from frappe import _
from frappe.model.document import Document


class BudgetControlLog(Document):

    def validate(self):
        """
        On save, block any attempt to edit an existing log entry.
        New entries (not yet saved) are allowed through.
        Immutability is the core value of this doctype.
        """
        if not self.is_new() and not frappe.flags.in_patch:
            frappe.throw(
                _("Budget Control Log entries are immutable and cannot be edited. "
                  "This is an audit trail record. Contact your System Administrator "
                  "if you believe there is an error."),
                title=_("Audit Log is Read-Only")
            )

    def on_trash(self):
        """Prevent deletion of log entries — they must be retained for compliance."""
        frappe.throw(
            _("Budget Control Log entries cannot be deleted. "
              "They are permanent audit records required for financial compliance."),
            title=_("Deletion Not Permitted")
        )

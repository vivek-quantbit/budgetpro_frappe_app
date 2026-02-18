"""
BudgetPro — Budget Version Controller
======================================
This is the main controller for the Budget Version doctype. It handles:

  1. Auto-naming:        Generates readable version codes like FY2526-OPS-001
  2. Validation:         Ensures only one Active version per CC + Fiscal Year
  3. Totals computation: Sums all budget line amounts into the header fields
  4. Workflow actions:   On final approval triggers distribution + activation
  5. Revision diff:      Computes line-by-line changes vs the parent version
  6. Realtime push:      Notifies the Dashboard via Socket.io on state changes

Frappe calls these methods automatically based on document lifecycle events.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime, getdate, flt, cstr


class BudgetVersion(Document):

    # ── Auto-naming ──────────────────────────────────────────────────────────
    def autoname(self):
        """
        Generate a human-readable version code.
        Format: FY{year_short}-{CC_abbreviation}-{sequence}
        Example: FY2526-OPS-001, FY2526-OPS-R01 (for revisions)

        This replaces the default numeric naming so Finance teams can
        reference versions in emails and meetings by a meaningful code.
        """
        fy = self.fiscal_year or ""
        # Shorten fiscal year: "2025-2026" → "2526"
        fy_short = fy.replace("-", "")[-4:] if "-" in fy else fy[-4:]

        # Abbreviate cost center: take first 3 chars of the leaf name
        cc_name  = (self.cost_center or "").split(" - ")[0]
        cc_abbr  = cc_name[:3].upper().replace(" ", "")

        # Prefix for revisions vs originals
        prefix   = "R" if self.version_type in ("Revision", "Emergency") else ""

        # Find the next sequential number for this CC + FY + type
        existing = frappe.db.count(
            "Budget Version",
            filters={
                "company":     self.company,
                "cost_center": self.cost_center,
                "fiscal_year": self.fiscal_year,
            }
        )
        seq = str(existing + 1).zfill(2)

        self.name         = f"FY{fy_short}-{cc_abbr}-{prefix}{seq}"
        self.version_name = self.name

    # ── Validate ─────────────────────────────────────────────────────────────
    def validate(self):
        """
        Called every time the document is saved (Draft or otherwise).
        Runs all data integrity checks before the record is written to DB.
        """
        self._validate_cost_center_company_match()
        self._validate_no_duplicate_active_version()
        self._validate_revision_has_parent()
        self._validate_budget_lines_not_empty()
        self._compute_totals()
        self._validate_distribution_method_selected()

    def _validate_cost_center_company_match(self):
        """Ensure the selected Cost Center belongs to the selected Company."""
        if self.cost_center and self.company:
            cc_company = frappe.db.get_value("Cost Center", self.cost_center, "company")
            if cc_company and cc_company != self.company:
                frappe.throw(
                    _("Cost Center {0} belongs to company {1}, not {2}. "
                      "Please select the correct Cost Center.").format(
                        self.cost_center, cc_company, self.company),
                    title=_("Company Mismatch")
                )

    def _validate_no_duplicate_active_version(self):
        """
        Only one Approved/Active version is allowed per Company + Cost Center + Fiscal Year.
        This prevents accidental double-budgeting. Revisions supersede, not duplicate.
        """
        if self.status in ("Draft", "Rejected", "Superseded", "Locked"):
            return  # Only check for versions heading toward approval

        duplicate = frappe.db.get_value(
            "Budget Version",
            {
                "company":     self.company,
                "cost_center": self.cost_center,
                "fiscal_year": self.fiscal_year,
                "status":      "Approved",
                "name":        ("!=", self.name),
            },
            "name"
        )
        if duplicate and self.version_type == "Original":
            frappe.throw(
                _("An Approved version {0} already exists for Cost Center {1} "
                  "in Fiscal Year {2}. Please create a Revision instead of a new Original.").format(
                    duplicate, self.cost_center, self.fiscal_year),
                title=_("Duplicate Active Version")
            )

    def _validate_revision_has_parent(self):
        """
        Revisions and Emergency versions must reference the version they are amending.
        This maintains the audit chain — you always know what each revision changes.
        """
        if self.version_type in ("Revision", "Emergency") and not self.parent_version:
            frappe.throw(
                _("A Revision or Emergency version must reference the Parent Version it amends. "
                  "Please set the 'Parent / Superseded Version' field."),
                title=_("Parent Version Required")
            )

    def _validate_budget_lines_not_empty(self):
        """Budget Version must have at least one Budget Line to be meaningful."""
        if not self.budget_entries:
            frappe.throw(
                _("Budget Version must have at least one Budget Line. "
                  "Please add accounts and amounts in the Budget Lines table."),
                title=_("No Budget Lines")
            )

    def _compute_totals(self):
        """
        Auto-compute the header summary fields from the child Budget Lines.
        These are displayed prominently in the form and in the Dashboard.
        Users should never manually enter these — they always reflect the lines.
        """
        self.total_budget = sum(flt(row.annual_budget) for row in self.budget_entries)

    def _validate_distribution_method_selected(self):
        """If top-down distribution is requested, the method must be specified."""
        if self.distribution_required and not self.hierarchy_distribution_method:
            frappe.throw(
                _("Please select a Hierarchy Distribution Method when 'Run Top-Down Distribution' is enabled."),
                title=_("Distribution Method Required")
            )

    # ── Before Submit ─────────────────────────────────────────────────────────
    def before_submit(self):
        """
        Called when the Budget Owner clicks Submit.
        Records who submitted and when, then triggers the approval workflow.
        """
        self.submitted_by = frappe.session.user
        self.submitted_on = now_datetime()
        self.status       = "Submitted"

        frappe.msgprint(
            _("Budget Version {0} submitted for approval. "
              "The assigned approvers have been notified.").format(self.name),
            indicator="blue",
            title=_("Submitted for Approval")
        )

    # ── Workflow Action ───────────────────────────────────────────────────────
    def on_workflow_action(self, action):
        """
        Frappe calls this method every time a workflow button is clicked.
        We handle the critical transition: Final Approval → Activate the version.

        action is one of the workflow transition labels defined in the workflow JSON.
        """
        approval_actions = ("Final Approve", "Approve (L3 Final)", "Approve")

        if action in approval_actions and self.status == "Approved":
            self._activate_version()

        elif action in ("Reject", "Send Back"):
            # Capture who rejected and notify the submitter
            self.status = "Rejected"
            self._notify_rejection()

    def _activate_version(self):
        """
        Core activation sequence executed when a Budget Version reaches Approved status.
        Steps:
          1. Supersede any previously active version for this CC + FY
          2. Record approval metadata
          3. Run top-down distribution if enabled
          4. Push realtime event to Dashboard so it refreshes immediately
        """
        from budgetpro.engine.distribution import run_top_down_distribution

        # Step 1 — Supersede previous active version
        previous = frappe.db.get_all(
            "Budget Version",
            filters={
                "company":     self.company,
                "cost_center": self.cost_center,
                "fiscal_year": self.fiscal_year,
                "status":      "Approved",
                "name":        ("!=", self.name),
            },
            fields=["name"]
        )
        for prev in previous:
            frappe.db.set_value("Budget Version", prev.name, "status", "Superseded")
            frappe.db.set_value("Budget Version", prev.name, "docstatus", 2)  # cancelled

        # Step 2 — Record approval metadata
        self.db_set("approved_by",  frappe.session.user)
        self.db_set("approved_on",  now_datetime())

        # Step 3 — Run distribution if configured
        if self.distribution_required:
            try:
                run_top_down_distribution(self)
                frappe.msgprint(
                    _("Top-down distribution completed. Child Cost Center budgets have been created."),
                    indicator="green"
                )
            except Exception as e:
                # Log but don't block — distribution failure shouldn't block approval
                frappe.log_error(
                    title="BudgetPro: Distribution Error",
                    message=frappe.get_traceback()
                )
                frappe.msgprint(
                    _("Budget approved successfully, but distribution encountered an error: {0}. "
                      "Please run distribution manually.").format(str(e)),
                    indicator="orange"
                )

        # Step 4 — Push realtime event to Dashboard listeners
        frappe.publish_realtime(
            event="budget_version_activated",
            message={
                "version":     self.name,
                "cost_center": self.cost_center,
                "fiscal_year": self.fiscal_year,
                "company":     self.company,
                "total_budget": self.total_budget,
            },
            room="budget_dashboard"
        )

        frappe.msgprint(
            _("Budget Version {0} is now Active. "
              "The Budget Control Engine will enforce this budget immediately.").format(self.name),
            indicator="green",
            title=_("Budget Activated")
        )

    def _notify_rejection(self):
        """Notify the original submitter that their budget was rejected."""
        if not self.submitted_by:
            return
        frappe.sendmail(
            recipients=[self.submitted_by],
            subject=_("Budget Version {0} — Rejected").format(self.name),
            message=_("Your Budget Version {0} for {1} ({2}) has been rejected.<br><br>"
                      "Reason: {3}<br><br>"
                      "Please review and resubmit.").format(
                self.name, self.cost_center, self.fiscal_year,
                self.rejection_reason or _("No reason provided")
            )
        )

    # ── Utility: Get Revision Diff ────────────────────────────────────────────
    def get_revision_diff(self):
        """
        Returns a structured diff between this version and its parent_version.
        Used by the Dashboard and the Version Comparison report.

        Returns a list of dicts:
          [{ account, parent_amount, this_amount, change, change_pct, status }, ...]
        where status is one of: 'increased', 'decreased', 'added', 'removed', 'unchanged'
        """
        if not self.parent_version:
            return []

        parent_doc = frappe.get_doc("Budget Version", self.parent_version)

        # Build lookup maps: account → amount
        parent_map = {row.account: flt(row.annual_budget) for row in parent_doc.budget_entries}
        this_map   = {row.account: flt(row.annual_budget) for row in self.budget_entries}

        all_accounts = set(list(parent_map.keys()) + list(this_map.keys()))
        diff = []

        for acc in sorted(all_accounts):
            parent_amt = parent_map.get(acc, 0)
            this_amt   = this_map.get(acc, 0)
            change     = this_amt - parent_amt

            if parent_amt == 0 and this_amt > 0:
                status = "added"
            elif this_amt == 0 and parent_amt > 0:
                status = "removed"
            elif change > 0:
                status = "increased"
            elif change < 0:
                status = "decreased"
            else:
                status = "unchanged"

            change_pct = (change / parent_amt * 100) if parent_amt else 0

            diff.append({
                "account":       acc,
                "parent_amount": parent_amt,
                "this_amount":   this_amt,
                "change":        change,
                "change_pct":    round(change_pct, 1),
                "status":        status,
            })

        return [d for d in diff if d["status"] != "unchanged"]


# ── Row-level permission helpers ─────────────────────────────────────────────
def get_permission_query_conditions(user):
    """
    Budget Owners can only query Budget Versions for their own Cost Centers.
    Finance Controllers and CFO role users can see everything.

    This function is registered in hooks.py under permission_query_conditions.
    """
    if not user:
        user = frappe.session.user

    # Super users — see all
    if "Finance Controller" in frappe.get_roles(user) or \
       "BudgetPro CFO" in frappe.get_roles(user) or \
       "System Manager" in frappe.get_roles(user):
        return ""

    # Budget Owners — only see their own cost center's versions
    # The budget_owner custom field on Cost Center stores the responsible user
    owned_ccs = frappe.db.get_all(
        "Cost Center",
        filters={"budget_owner": user},
        pluck="name"
    )
    if not owned_ccs:
        return "1=0"  # No cost centers owned — see nothing

    cc_list = ", ".join([f"'{cc}'" for cc in owned_ccs])
    return f"`tabBudget Version`.cost_center IN ({cc_list})"


def has_permission(doc, ptype="read", user=None):
    """Fine-grained permission check called on individual document access."""
    if not user:
        user = frappe.session.user
    if "Finance Controller" in frappe.get_roles(user) or \
       "BudgetPro CFO" in frappe.get_roles(user):
        return True
    # Check if user owns this cost center
    owner = frappe.db.get_value("Cost Center", doc.cost_center, "budget_owner")
    return owner == user

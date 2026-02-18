"""
BudgetPro — After Install / After Migrate Hook
Runs automatically after `bench migrate` to set up roles,
custom fields on Cost Center, and default Settings.
"""
import frappe
from frappe.utils import nowdate


def after_install():
    """Called once when the app is installed via bench install-app."""
    _create_roles()
    _add_cost_center_custom_fields()
    _create_default_settings()
    _create_workspace()
    frappe.db.commit()
    print("✅ BudgetPro installed successfully.")
    print("   Next steps:")
    print("   1. Assign roles to users: Budget Owner, Finance Controller, BudgetPro CFO")
    print("   2. Set 'budget_owner' on each Cost Center")
    print("   3. Review Budget Control Settings (Finance > BudgetPro > Budget Control Settings)")
    print("   4. Create your first Budget Version")


def after_migrate():
    """Called on every `bench migrate` — safe to run multiple times."""
    _add_cost_center_custom_fields()
    frappe.db.commit()


def _create_roles():
    """Create the four BudgetPro roles if they don't already exist."""
    roles = [
        {"role_name": "Budget Owner",        "desk_access": 1},
        {"role_name": "Finance Controller",   "desk_access": 1},
        {"role_name": "BudgetPro CFO",        "desk_access": 1},
    ]
    for role_data in roles:
        if not frappe.db.exists("Role", role_data["role_name"]):
            role = frappe.get_doc({"doctype": "Role", **role_data})
            role.insert(ignore_permissions=True)
            print(f"   Created role: {role_data['role_name']}")


def _add_cost_center_custom_fields():
    """
    Add 'budget_owner' custom field to the ERPNext Cost Center doctype.
    This links each Cost Center to its responsible Budget Owner user.
    Used for row-level security, notifications, and approval routing.
    """
    if not frappe.db.exists("Custom Field", "Cost Center-budget_owner"):
        frappe.get_doc({
            "doctype":      "Custom Field",
            "dt":           "Cost Center",
            "fieldname":    "budget_owner",
            "label":        "Budget Owner",
            "fieldtype":    "Link",
            "options":      "User",
            "insert_after": "cost_center_name",
            "description":  "BudgetPro: The user responsible for this Cost Center's budget. "
                            "They receive advisory notifications and can create/submit Budget Versions.",
            "module":       "BudgetPro",
        }).insert(ignore_permissions=True)
        print("   Added 'budget_owner' custom field to Cost Center")


def _create_default_settings():
    """Create the default Budget Control Settings record if not present."""
    if not frappe.db.exists("Budget Control Settings", "Budget Control Settings"):
        settings = frappe.get_doc({
            "doctype":                   "Budget Control Settings",
            "enable_budget_control":     1,
            "disable_erpnext_native_check": 1,
            "advisory_threshold":        80,
            "critical_threshold":        95,
            "hard_stop_threshold":       100,
            "l3_approval_above":         1000000,
            "cfo_approval_above":        5000000,
            "escalation_days":           3,
            "enable_committed_tracking": 1,
            "notify_cc_owner_on_advisory": 1,
            "notify_finance_on_critical": 1,
            "notify_cfo_on_hardstop":    1,
        })
        settings.insert(ignore_permissions=True)
        print("   Created default Budget Control Settings")


def _create_workspace():
    """Create the BudgetPro workspace shortcut in the Finance module sidebar."""
    if frappe.db.exists("Workspace", "BudgetPro"):
        return
    try:
        workspace = frappe.get_doc({
            "doctype":          "Workspace",
            "name":             "BudgetPro",
            "title":            "BudgetPro",
            "module":           "BudgetPro",
            "icon":             "accounting",
            "indicator_color":  "blue",
            "public":           1,
            "shortcuts": [
                {"type": "Page",    "label": "Budget Dashboard", "link_to": "budget-dashboard"},
                {"type": "DocType", "label": "Budget Version",   "link_to": "Budget Version"},
                {"type": "DocType", "label": "Control Settings", "link_to": "Budget Control Settings"},
                {"type": "DocType", "label": "Distribution Templates", "link_to": "Distribution Template"},
                {"type": "DocType", "label": "Control Log",      "link_to": "Budget Control Log"},
            ],
        })
        workspace.insert(ignore_permissions=True)
        print("   Created BudgetPro workspace")
    except Exception:
        pass  # Workspace creation is non-critical

/**
 * BudgetPro — Budget Version Form JavaScript
 * ============================================
 * Client-side controller for the Budget Version doctype form.
 * Adds custom action buttons, dynamic field visibility, and form UX enhancements.
 *
 * Frappe loads this file automatically when the Budget Version form is opened.
 */

frappe.ui.form.on("Budget Version", {

    // ── On form refresh (every render) ──────────────────────────────
    refresh: function(frm) {
        frm.trigger("setup_custom_buttons");
        frm.trigger("setup_field_visibility");
        frm.trigger("show_summary_section");
    },

    // ── Custom action buttons ────────────────────────────────────────
    setup_custom_buttons: function(frm) {
        // Only show action buttons on saved, non-draft versions
        if (frm.is_new()) return;

        // "View Dashboard" — opens the Budget Dashboard filtered to this version
        frm.add_custom_button(__("View in Dashboard"), function() {
            frappe.set_route("budget-dashboard");
            // After navigation, the dashboard will load this version
            frappe.after_ajax(() => {
                localStorage.setItem("budgetpro_version", frm.doc.name);
            });
        }, __("BudgetPro"));

        // "View Control Log" — opens filtered Budget Control Log
        frm.add_custom_button(__("Control Log"), function() {
            frappe.set_route("List", "Budget Control Log", {
                budget_version: frm.doc.name
            });
        }, __("BudgetPro"));

        // "Create Revision" — pre-fills a new version linked to this one
        if (frm.doc.status === "Approved" || frm.doc.status === "Locked") {
            frm.add_custom_button(__("Create Revision"), function() {
                frappe.model.with_doctype("Budget Version", function() {
                    const new_doc = frappe.model.get_new_doc("Budget Version");
                    new_doc.company         = frm.doc.company;
                    new_doc.cost_center     = frm.doc.cost_center;
                    new_doc.fiscal_year     = frm.doc.fiscal_year;
                    new_doc.version_type    = "Revision";
                    new_doc.parent_version  = frm.doc.name;
                    new_doc.period_control  = frm.doc.period_control;
                    // Copy budget lines as starting point
                    frm.doc.budget_entries.forEach(line => {
                        const new_line = frappe.model.add_child(new_doc, "Budget Line", "budget_entries");
                        new_line.account             = line.account;
                        new_line.annual_budget        = line.annual_budget;
                        new_line.distribution_method  = line.distribution_method;
                        new_line.control_action       = line.control_action;
                    });
                    frappe.set_route("Form", "Budget Version", new_doc.name);
                });
            }, __("BudgetPro"));
        }

        // "Run Distribution" — manually trigger top-down distribution
        if (frm.doc.status === "Approved" && frm.doc.distribution_required) {
            frm.add_custom_button(__("Run Distribution"), function() {
                frappe.confirm(
                    __("This will create or update child Budget Versions for all child Cost Centers. Continue?"),
                    function() {
                        frappe.call({
                            method: "budgetpro.engine.distribution.run_top_down_distribution",
                            args:   { version_doc: frm.doc },
                            freeze: true,
                            freeze_message: __("Running distribution…"),
                            callback: function(r) {
                                frappe.show_alert({
                                    message: __("Distribution completed successfully"),
                                    indicator: "green"
                                });
                            }
                        });
                    }
                );
            }, __("BudgetPro"));
        }

        // "Refresh Actuals" — manually trigger the actuals cache refresh
        frm.add_custom_button(__("Refresh Actuals"), function() {
            frappe.call({
                method: "budgetpro.tasks.daily.refresh_actuals_cache",
                freeze: true,
                freeze_message: __("Refreshing actuals from GL…"),
                callback: function() {
                    frm.reload_doc();
                    frappe.show_alert({ message: __("Actuals refreshed"), indicator: "green" });
                }
            });
        }, __("BudgetPro"));
    },

    // ── Dynamic field visibility ─────────────────────────────────────
    setup_field_visibility: function(frm) {
        // Show revision fields only when version_type is Revision or Emergency
        const is_revision = ["Revision", "Emergency"].includes(frm.doc.version_type);
        frm.toggle_reqd("revision_reason",  is_revision);
        frm.toggle_reqd("parent_version",   is_revision);

        // Distribution method required only when distribution is enabled
        frm.toggle_reqd("hierarchy_distribution_method", frm.doc.distribution_required);

        // Make summary fields clearly read-only with a note
        if (frm.doc.total_budget) {
            frm.set_df_property("total_budget",     "description", "Auto-computed from Budget Lines");
            frm.set_df_property("total_actuals_ytd","description", "Refreshed daily by scheduler");
            frm.set_df_property("total_committed",  "description", "Updated on PO submit/cancel");
            frm.set_df_property("total_available",  "description", "Budget − Actuals − Committed");
        }
    },

    // ── Summary section ───────────────────────────────────────────────
    show_summary_section: function(frm) {
        if (!frm.doc.total_budget || frm.is_new()) return;

        const pct = frm.doc.total_budget > 0
            ? (((frm.doc.total_actuals_ytd || 0) + (frm.doc.total_committed || 0))
               / frm.doc.total_budget * 100).toFixed(1)
            : 0;

        // Add a visual summary banner at the top of the form
        const colour = pct >= 100 ? "#FEF2F2" : pct >= 80 ? "#FFFBEB" : "#F0FDF4";
        const border  = pct >= 100 ? "#EF4444" : pct >= 80 ? "#F59E0B" : "#22C55E";
        const label   = pct >= 100 ? "🛑 Over Budget" : pct >= 80 ? "⚡ Advisory" : "✅ On Track";

        frm.set_intro(
            `<div style="background:${colour};border-left:4px solid ${border};padding:10px 14px;border-radius:4px">
                <strong>${label}</strong> &nbsp;·&nbsp; ${pct}% consumed &nbsp;·&nbsp;
                Available: ₹${frappe.format(frm.doc.total_available, {fieldtype:"Currency"})}
            </div>`,
            colour === "#FEF2F2" ? "red" : colour === "#FFFBEB" ? "orange" : "green"
        );
    },

    // ── Field change handlers ─────────────────────────────────────────
    version_type: function(frm) { frm.trigger("setup_field_visibility"); },
    distribution_required: function(frm) { frm.trigger("setup_field_visibility"); },

    company: function(frm) {
        // Filter cost centers to the selected company
        frm.set_query("cost_center", function() {
            return { filters: { company: frm.doc.company, disabled: 0 } };
        });
    },

    cost_center: function(frm) {
        // Suggest budget owner from the cost center's custom field
        if (frm.doc.cost_center) {
            frappe.db.get_value("Cost Center", frm.doc.cost_center, "budget_owner", (r) => {
                if (r && r.budget_owner) {
                    frappe.show_alert({
                        message: __("Budget Owner for {0}: {1}", [frm.doc.cost_center, r.budget_owner]),
                        indicator: "blue"
                    });
                }
            });
        }
    },

    fiscal_year: function(frm) {
        // Show existing versions for this CC + FY to warn of duplicates
        if (frm.doc.cost_center && frm.doc.fiscal_year) {
            frappe.db.count("Budget Version", {
                cost_center: frm.doc.cost_center,
                fiscal_year: frm.doc.fiscal_year,
                name:       ["!=", frm.doc.name || ""]
            }).then(count => {
                if (count > 0) {
                    frappe.show_alert({
                        message: __("{0} existing version(s) for this Cost Center + Fiscal Year", [count]),
                        indicator: "orange"
                    });
                }
            });
        }
    },

    // ── Budget Lines table sum ───────────────────────────────────────
    budget_entries_add: function(frm) { frm.trigger("recompute_total"); },
    budget_entries_remove: function(frm) { frm.trigger("recompute_total"); },

    recompute_total: function(frm) {
        let total = 0;
        (frm.doc.budget_entries || []).forEach(line => { total += flt(line.annual_budget); });
        frm.set_value("total_budget", total);
    },
});

// ── Budget Line child table events ─────────────────────────────────
frappe.ui.form.on("Budget Line", {
    annual_budget: function(frm) { frm.trigger("recompute_total"); },

    account: function(frm, cdt, cdn) {
        // When an account is selected, auto-suggest distribution method
        const row = frappe.get_doc(cdt, cdn);
        if (!row.account || row.distribution_method) return;
        frappe.db.get_value("Account", row.account, "account_type", (r) => {
            if (r && r.account_type) {
                const is_fixed = ["Salary", "Rent", "Depreciation"].some(
                    k => row.account.toLowerCase().includes(k.toLowerCase())
                );
                if (is_fixed) {
                    frappe.model.set_value(cdt, cdn, "distribution_method", "Equal Monthly");
                }
            }
        });
    },
});

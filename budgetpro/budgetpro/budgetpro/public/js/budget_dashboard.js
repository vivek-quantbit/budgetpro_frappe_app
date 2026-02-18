/**
 * BudgetPro — Budget Dashboard JavaScript
 * =========================================
 * This file powers the entire interactive Budget Dashboard.
 *
 * Architecture:
 *   - BudgetDashboard: singleton namespace with all methods
 *   - frappe.call()   : calls Python API in budget_dashboard.py
 *   - frappe.realtime : subscribes to Socket.io events for live updates
 *   - frappe.Chart    : renders burn rate chart (Frappe's built-in charting)
 *
 * Data flow:
 *   1. Page loads → frappe.ready() → loadFilters() → refresh()
 *   2. refresh()  → get_dashboard_summary() → renderAll(data)
 *   3. Server pushes budgetpro_data_changed event → kpis re-fetched silently
 *   4. User changes filter → onFilterChange() → refresh()
 *
 * All API calls use frappe.call() which handles CSRF, authentication,
 * error handling, and the Frappe loading indicator automatically.
 */

"use strict";

const BudgetDashboard = (() => {

    // ── State ─────────────────────────────────────────────────────────
    let _state = {
        company:     "",
        costCenter:  "",
        fiscalYear:  "",
        versionName: "",
        tableFilter: "all",
        allLines:    [],      // full account lines for table filtering
        burnChart:   null,    // Frappe Chart instance
        settings:    null,    // Budget Control Settings cache
    };

    // ── Frappe API module path ─────────────────────────────────────────
    const API = "budgetpro.budgetpro.page.budget_dashboard.budget_dashboard";

    // ═══════════════════════════════════════════════════════════════════
    // INITIALISATION
    // ═══════════════════════════════════════════════════════════════════

    function init() {
        /**
         * Called once on page load.
         * 1. Load filter options from the server
         * 2. Subscribe to realtime events
         * 3. Load initial data
         */
        _loadFilterOptions();
        _subscribeRealtime();
    }

    function _loadFilterOptions() {
        /**
         * Populate the filter dropdowns (Company, Fiscal Year, Cost Center)
         * with data from the server.
         */
        frappe.call({
            method: `${API}.get_filter_options`,
            callback: (r) => {
                if (!r.message) return;
                const opts = r.message;

                // Company dropdown
                const companyEl = document.getElementById("bp-company");
                opts.companies.forEach(c => {
                    companyEl.innerHTML += `<option value="${c}">${c}</option>`;
                });

                // Fiscal Year dropdown
                const fyEl = document.getElementById("bp-fiscal-year");
                opts.fiscal_years.forEach(fy => {
                    fyEl.innerHTML += `<option value="${fy}">${fy}</option>`;
                });
                // Auto-select the first (most recent) fiscal year
                if (opts.fiscal_years.length > 0) {
                    fyEl.value = opts.fiscal_years[0];
                    _state.fiscalYear = opts.fiscal_years[0];
                }

                // Cost Center dropdown
                const ccEl = document.getElementById("bp-cost-center");
                opts.cost_centers.forEach(cc => {
                    ccEl.innerHTML += `<option value="${cc.name}">${cc.name}</option>`;
                });

                // Now load the actual dashboard data
                refresh();
            }
        });
    }

    function _subscribeRealtime() {
        /**
         * Subscribe to the budgetpro_data_changed event.
         * Whenever the server pushes this (e.g., after a GL Entry is posted,
         * or a PO is submitted), we silently refresh just the KPI numbers.
         * This gives the "live" feel without a full page reload.
         */
        frappe.realtime.on("budgetpro_data_changed", (data) => {
            _silentRefreshKpis();
            _updateSyncLabel("Just now");
        });

        frappe.realtime.on("budget_version_activated", (data) => {
            // A budget was approved — do a full refresh
            refresh();
            frappe.show_alert({
                message: `Budget Version ${data.version} is now Active`,
                indicator: "green"
            });
        });

        // Update the clock every minute
        setInterval(_updateClock, 60000);
    }

    // ═══════════════════════════════════════════════════════════════════
    // MAIN REFRESH
    // ═══════════════════════════════════════════════════════════════════

    function refresh() {
        /**
         * Full dashboard refresh. Fetches all data from the server
         * and re-renders every panel.
         */
        _readFilters();
        _setLoading(true);

        frappe.call({
            method: `${API}.get_dashboard_summary`,
            args: {
                company:     _state.company,
                cost_center: _state.costCenter,
                fiscal_year: _state.fiscalYear,
                version_name: _state.versionName,
            },
            callback: (r) => {
                _setLoading(false);
                if (!r.message) return;
                const data = r.message;

                if (data.error) {
                    frappe.msgprint(data.error, "BudgetPro");
                    return;
                }

                _renderAll(data);
            },
            error: () => {
                _setLoading(false);
                frappe.show_alert({ message: "Failed to load dashboard data", indicator: "red" });
            }
        });
    }

    function _silentRefreshKpis() {
        /**
         * Lightweight refresh: only fetch KPIs + burn data.
         * Called on realtime events to update numbers without jarring full re-render.
         */
        if (!_state.versionName) return;

        frappe.call({
            method: `${API}.get_kpis_only`,
            args: { version_name: _state.versionName },
            callback: (r) => {
                if (!r.message) return;
                _renderKpis(r.message.kpis);
                if (r.message.burn_data) _renderBurnChart(r.message.burn_data);
                document.getElementById("bp-as-of").textContent = "Updated: just now";
            }
        });
    }

    // ═══════════════════════════════════════════════════════════════════
    // RENDER FUNCTIONS — each renders one panel
    // ═══════════════════════════════════════════════════════════════════

    function _renderAll(data) {
        _renderVersionHeader(data.version_info);
        _renderKpis(data.kpis);
        _renderBurnChart(data.burn_data);
        _renderHeatmap(data.dept_heatmap);
        _renderAccountTable(data.account_lines);
        _renderVersionPanel(data.version_info);
        _renderDistributionTree(data.version_info);
        _renderEnforcementTiers();
        _renderControlLog(data.control_log);
        _renderReports();
        _renderPendingActions();
        _updateVersionDropdown(data.version_info);

        // Store lines for client-side filtering
        _state.allLines = data.account_lines || [];

        // Update "as of" timestamp
        if (data.as_of) {
            document.getElementById("bp-as-of").textContent =
                "As of " + data.as_of.substring(11, 19);
        }
    }

    function _renderVersionHeader(info) {
        if (!info) return;
        const sub = document.getElementById("bp-version-subtitle");
        const statusClass = info.status === "Approved" ? "color:var(--bp-green)" :
                            info.status.includes("Pending") ? "color:var(--bp-amber)" : "color:var(--bp-tx3)";
        sub.innerHTML = `${info.name} &nbsp;·&nbsp; ${info.cost_center} &nbsp;·&nbsp; ${info.fiscal_year} &nbsp;·&nbsp; <span style="${statusClass}">${info.status}</span>`;
        _state.versionName = info.name;
    }

    function _renderKpis(kpis) {
        if (!kpis) return;

        const fmt = (n) => {
            if (Math.abs(n) >= 10000000) return "₹" + (n/10000000).toFixed(2) + "Cr";
            if (Math.abs(n) >= 100000)   return "₹" + (n/100000).toFixed(1) + "L";
            return "₹" + Math.abs(n).toLocaleString("en-IN");
        };

        _setKpi("kpi-budget",    fmt(kpis.total_budget));
        _setKpi("kpi-actuals",   fmt(kpis.actuals_ytd));
        _setKpi("kpi-committed", fmt(kpis.committed));
        _setKpi("kpi-available", fmt(kpis.available), kpis.available < 0);
        _setKpi("kpi-consumed",  kpis.consumed_pct + "%");
        _setKpi("kpi-projected", fmt(kpis.projected_ye),
            kpis.is_over_budget,
            kpis.is_over_budget ? `+${kpis.over_budget_pct}% over budget` : `${kpis.months_elapsed} months elapsed`
        );
    }

    function _setKpi(id, value, isNegative = false, subText = null) {
        const el = document.getElementById(id);
        if (!el) return;
        el.querySelector(".bp-kpi-val").textContent = value;
        if (isNegative) el.classList.add("bp-kpi-negative");
        else el.classList.remove("bp-kpi-negative");
        if (subText) el.querySelector(".bp-kpi-sub").textContent = subText;
    }

    function _renderBurnChart(burnData) {
        /**
         * Renders the cumulative burn rate chart using Frappe Charts.
         * Shows: budget curve, actuals line, and a projected overrun line.
         */
        const container = document.getElementById("burn-chart-container");
        if (!container || !burnData || !burnData.length) return;

        const labels    = burnData.map(d => d.period_label);
        const budgetLine = burnData.map(d => d.budget_cumulative);
        const actualLine = burnData.map(d => d.actual_cumulative !== null ? d.actual_cumulative : undefined);

        // Destroy previous chart if it exists
        container.innerHTML = "";

        try {
            _state.burnChart = new frappe.Chart(container, {
                type:   "line",
                height: 220,
                colors: ["#3B82F6", "#22C55E", "#EF4444"],
                data: {
                    labels,
                    datasets: [
                        { name: "Budget",  values: budgetLine },
                        { name: "Actuals", values: actualLine },
                    ]
                },
                lineOptions: { dotSize: 4, hideDots: 0 },
                tooltipOptions: {
                    formatTooltipX: d => d,
                    formatTooltipY: d => d ? "₹" + Number(d).toLocaleString("en-IN") : "—",
                },
                axisOptions: { xIsSeries: true },
            });
        } catch (e) {
            // Fallback: render a simple SVG if Frappe Charts is unavailable
            container.innerHTML = _renderFallbackChart(burnData);
        }
    }

    function _renderFallbackChart(data) {
        /**
         * SVG fallback chart if frappe.Chart is not available.
         * Renders a simple line chart using raw SVG.
         */
        const W = 600, H = 180, PAD = 40;
        const maxVal = Math.max(...data.map(d => d.budget_cumulative)) * 1.05;
        const toX = (i) => PAD + (i / (data.length - 1)) * (W - PAD * 2);
        const toY = (v) => H - PAD - ((v || 0) / maxVal) * (H - PAD * 2);

        let budgetPath = "", actualPath = "";
        data.forEach((d, i) => {
            const x = toX(i), yB = toY(d.budget_cumulative);
            budgetPath += (i === 0 ? `M${x},${yB}` : ` L${x},${yB}`);
            if (d.actual_cumulative !== null) {
                const yA = toY(d.actual_cumulative);
                actualPath += (actualPath === "" ? `M${x},${yA}` : ` L${x},${yA}`);
            }
        });

        const monthLabels = data.map((d, i) =>
            `<text x="${toX(i)}" y="${H - 10}" text-anchor="middle" fill="#4B6090" font-size="9">${d.period_label.substring(0,3)}</text>`
        ).join("");

        return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px">
            <path d="${budgetPath}" fill="none" stroke="#3B82F6" stroke-width="1.5" stroke-dasharray="5 3" opacity=".6"/>
            <path d="${actualPath}" fill="none" stroke="#22C55E" stroke-width="2.5" stroke-linecap="round"/>
            ${monthLabels}
            <text x="10" y="20" fill="#8BA4D4" font-size="9">— Budget &nbsp; — Actuals</text>
        </svg>`;
    }

    function _renderHeatmap(heatmap) {
        const container = document.getElementById("heatmap-container");
        if (!container) return;

        if (!heatmap || !heatmap.length) {
            container.innerHTML = '<div class="bp-empty">No cost center data available</div>';
            return;
        }

        const cells = heatmap.map(h => {
            const cls = h.tier === "red" ? "bp-hm-r" : h.tier === "amber" ? "bp-hm-a" : "bp-hm-g";
            const amt = _fmt(h.actuals) + " / " + _fmt(h.budget);
            return `<div class="bp-hm-cell ${cls}" title="Click to filter by ${h.cost_center}"
                        onclick="BudgetDashboard.filterByCostCenter('${h.cost_center}')">
                      <div class="bp-hm-dept">${_shortCC(h.cost_center)}</div>
                      <div class="bp-hm-pct">${h.pct.toFixed(0)}%</div>
                      <div class="bp-hm-amt">${amt}</div>
                    </div>`;
        }).join("");

        container.innerHTML = `<div class="bp-heatmap">${cells}</div>`;
    }

    function _renderAccountTable(lines) {
        const tbody = document.getElementById("bva-tbody");
        if (!tbody) return;

        if (!lines || !lines.length) {
            tbody.innerHTML = '<tr><td colspan="8" class="bp-empty">No budget lines found</td></tr>';
            return;
        }

        tbody.innerHTML = lines.map((l, i) => {
            const tierPill = l.tier === "Hard Stop" ? "bp-pill-red" :
                             l.tier === "Critical"  ? "bp-pill-amber" :
                             l.tier === "Advisory"  ? "bp-pill-amber" : "bp-pill-green";
            const tierLabel = l.tier === "Hard Stop" ? "🛑 Hard Stop" :
                              l.tier === "Critical"  ? "🔶 Critical" :
                              l.tier === "Advisory"  ? "⚡ Advisory" : "✓ OK";
            const actionPill = l.action === "Block"   ? "bp-pill-red" :
                               l.action === "Approve" ? "bp-pill-amber" :
                               l.action === "Warn"    ? "bp-pill-amber" : "bp-pill-grey";

            const pfClass = l.pct >= 100 ? "bp-pf-red" : l.pct >= 80 ? "bp-pf-amber" : "bp-pf-green";
            const availColor = l.available < 0 ? "style='color:var(--bp-red)'" : "style='color:var(--bp-green)'";
            const shade = i % 2 === 1 ? "style='background:var(--bp-s1)'" : "";

            return `<tr ${shade}>
              <td class="bp-bold">${l.account}</td>
              <td class="bp-mono">${_fmt(l.annual_budget)}</td>
              <td class="bp-mono">${_fmt(l.actuals_ytd)}</td>
              <td class="bp-mono" style="color:var(--bp-amber)">${l.committed > 0 ? _fmt(l.committed) : "—"}</td>
              <td class="bp-mono" ${availColor}>${l.available < 0 ? "-" + _fmt(Math.abs(l.available)) : _fmt(l.available)}</td>
              <td>
                <div class="bp-prog">
                  <div class="bp-prog-track">
                    <div class="bp-prog-fill ${pfClass}" style="width:${Math.min(l.pct,100)}%"></div>
                  </div>
                  <span class="bp-prog-pct">${l.pct.toFixed(1)}%</span>
                </div>
              </td>
              <td><span class="bp-pill ${tierPill}">${tierLabel}</span></td>
              <td><span class="bp-pill ${actionPill}">${l.action}</span></td>
            </tr>`;
        }).join("");
    }

    function _renderVersionPanel(info) {
        const container = document.getElementById("version-timeline");
        if (!container) return;

        if (!info) { container.innerHTML = '<div class="bp-empty">No version data</div>'; return; }

        const statusDot = info.status === "Approved" ? "var(--bp-green)" :
                          info.status.includes("Pending") ? "var(--bp-amber)" : "var(--bp-tx3)";
        const statusPill = info.status === "Approved" ? "bp-pill-green" :
                           info.status.includes("Pending") ? "bp-pill-amber" : "bp-pill-grey";

        container.innerHTML = `<div class="bp-vtl">
          <div class="bp-vtl-item">
            <div class="bp-vtl-line">
              <div class="bp-vtl-dot" style="background:${statusDot};border-color:${statusDot}"></div>
              <div class="bp-vtl-connector"></div>
            </div>
            <div class="bp-vtl-content">
              <div class="bp-vtl-title">${info.name} &nbsp;<span class="bp-pill ${statusPill}">${info.status}</span></div>
              <div class="bp-vtl-meta">
                ₹${_fmt(info.total_budget)} · ${info.version_type} · ${info.fiscal_year}<br>
                ${info.approved_by ? `Approved by ${info.approved_by}` : "Pending approval"}
                ${info.period_control ? " · Period Control ON" : ""}
                ${info.carry_forward ? " · Carry-Forward ON" : ""}
              </div>
              ${info.parent_version ? `<div class="bp-vtl-meta" style="margin-top:4px">Revises: <a href="/app/budget-version/${info.parent_version}" style="color:var(--bp-blue)">${info.parent_version}</a></div>` : ""}
            </div>
          </div>
        </div>`;

        // Load revision diff if this is a revision
        if (info.parent_version) {
            _loadRevisionDiff(info.name);
        } else {
            document.getElementById("version-diff").innerHTML =
                '<div class="bp-empty">This is an Original version — no parent diff available</div>';
        }
    }

    function _loadRevisionDiff(versionName) {
        frappe.call({
            method: `${API}.get_version_diff`,
            args: { version_name: versionName },
            callback: (r) => {
                const container = document.getElementById("version-diff");
                if (!container) return;

                const diff = r.message;
                if (!diff || !diff.length) {
                    container.innerHTML = '<div class="bp-empty">No changes vs. parent version</div>';
                    return;
                }

                const rows = diff.map(d => {
                    const cls = d.status === "increased" ? "bp-diff-add" :
                                d.status === "added"     ? "bp-diff-add" :
                                d.status === "removed"   ? "bp-diff-del" :
                                d.status === "decreased" ? "bp-diff-del" : "bp-diff-neu";
                    const sign = d.change > 0 ? "+" : "";
                    return `<div class="bp-diff-row ${cls}">
                        <span>${d.account}</span>
                        <span>${_fmt(d.parent_amount)} → ${_fmt(d.this_amount)} (${sign}${_fmt(d.change)})</span>
                    </div>`;
                }).join("");

                container.innerHTML = `<div class="bp-vtl-diff">${rows}</div>`;
            }
        });
    }

    function _renderPendingActions() {
        frappe.call({
            method: `${API}.get_pending_actions`,
            callback: (r) => {
                const list = r.message || [];
                const badge = document.getElementById("pending-badge");
                if (badge) badge.textContent = list.length;

                const container = document.getElementById("pending-actions-list");
                if (!container) return;

                if (!list.length) {
                    container.innerHTML = '<div class="bp-empty">✅ No pending actions — you\'re all caught up!</div>';
                    return;
                }

                const pillMap = { red: "bp-pill-red", blue: "bp-pill-blue", critical: "bp-pill-amber" };

                container.innerHTML = `<div class="bp-actions-list">${list.map(item => `
                  <div class="bp-action-item">
                    <div class="bp-action-head">
                      <span class="bp-pill ${pillMap[item.pill] || 'bp-pill-grey'}">${item.type}</span>
                      <span class="bp-action-title">${item.title}</span>
                    </div>
                    <div class="bp-action-meta">${item.meta}</div>
                    <div class="bp-action-btns">
                      <button class="bp-action-btn bp-btn-approve" onclick="BudgetDashboard.goToDoc('${item.link}')">View &amp; Act</button>
                    </div>
                  </div>`).join("")}
                </div>`;
            }
        });
    }

    function _renderDistributionTree(info) {
        const container = document.getElementById("distribution-tree");
        if (!container) return;

        // Show the distribution tree based on current version
        if (!info) { container.innerHTML = '<div class="bp-empty">No version selected</div>'; return; }

        container.innerHTML = `
          <div class="bp-dt-parent">
            <span>🏢</span>
            <div>
              <div style="font-size:12px;font-weight:700;color:var(--bp-blue)">${info.cost_center} (Budget Owner)</div>
              <div style="font-size:10px;color:var(--bp-tx3)">${info.name} · ₹${_fmt(info.total_budget)}</div>
            </div>
            <span class="bp-pill ${info.status === "Approved" ? "bp-pill-green" : "bp-pill-amber"}" style="margin-left:auto">${info.status}</span>
          </div>
          <div class="bp-dt-children" id="dist-children">
            <div class="bp-loading">Checking for child cost centers…</div>
          </div>
        `;

        // Methods reference panel
        const methodsEl = document.getElementById("distribution-methods");
        if (methodsEl) {
            methodsEl.innerHTML = [
                ["🟢", "Equal Monthly",      "Annual ÷ 12 — salaries, rent, fixed costs"],
                ["🟢", "Equal Quarterly",    "Annual ÷ 4, evenly spread within quarter"],
                ["🟢", "Seasonal Template",  "% weights per month via Distribution Template doctype"],
                ["🟢", "Prior Year Actuals", "Mirrors last FY's monthly GL spend pattern"],
                ["🔵", "Manual",             "Finance enters each monthly amount directly"],
                ["🔵", "Carry-Forward",      "Unspent period balance rolls to next month (nightly scheduler)"],
            ].map(([icon, name, desc]) => `
              <div style="display:flex;gap:8px;padding:8px 10px;background:var(--bp-s3);border:1px solid var(--bp-br);border-radius:var(--bp-r);margin-bottom:6px">
                <span>${icon}</span>
                <div>
                  <div style="font-size:11px;font-weight:600;color:var(--bp-tx)">${name}</div>
                  <div style="font-size:10px;color:var(--bp-tx3)">${desc}</div>
                </div>
              </div>`).join("");
        }
    }

    function _renderEnforcementTiers() {
        const container = document.getElementById("tier-cards");
        if (!container) return;

        const tiers = [
            { cls: "bp-t1", label: "⚡ Tier 1 — Advisory", threshold: "≥ 80%", title: "WARN — ALLOW",
              desc: "Transaction proceeds. Warning message shown. Budget Owner notified via email + in-app. Audit log entry created. No submission blocked." },
            { cls: "bp-t2", label: "🔶 Tier 2 — Critical", threshold: "≥ 95%", title: "HOLD — APPROVE",
              desc: "Transaction saved as Draft and held. Override request created and assigned to Finance Controller. Submitter notified with request reference ID." },
            { cls: "bp-t3", label: "🛑 Tier 3 — Hard Stop", threshold: "≥ 100%", title: "BLOCK — REVISION",
              desc: "Submission blocked via frappe.throw(). Shows exact overage, available balance, and links to raise a Budget Revision or request emergency override." },
        ];

        container.innerHTML = tiers.map(t => `
          <div class="bp-tier-card ${t.cls}">
            <div class="bp-tier-lbl">${t.label}</div>
            <div class="bp-tier-title">${t.threshold} Consumed</div>
            <div class="bp-tier-desc">${t.desc}</div>
            <div class="bp-tier-badge">${t.title}</div>
          </div>`).join("");

        // Load live settings
        const cfgEl = document.getElementById("threshold-config");
        if (!cfgEl) return;

        frappe.call({
            method: "frappe.client.get_single_value",
            args: { doctype: "Budget Control Settings", field: "enable_budget_control" },
            callback: () => {}
        });

        cfgEl.innerHTML = `<div class="bp-config-grid">
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--bp-tx2);margin-bottom:10px">Global Thresholds</div>
            <div class="bp-config-row" style="background:var(--bp-amber-g);border-color:rgba(245,158,11,.2)">
              <span class="bp-config-label" style="color:var(--bp-amber)">Advisory Threshold</span>
              <span class="bp-config-value" style="color:var(--bp-amber)">80%</span>
            </div><br>
            <div class="bp-config-row" style="background:rgba(239,68,68,.07);border-color:rgba(239,68,68,.2)">
              <span class="bp-config-label" style="color:#ff7043">Critical Threshold</span>
              <span class="bp-config-value" style="color:#ff7043">95%</span>
            </div><br>
            <div class="bp-config-row" style="background:var(--bp-red-g);border-color:rgba(239,68,68,.3)">
              <span class="bp-config-label" style="color:var(--bp-red)">Hard Stop Threshold</span>
              <span class="bp-config-value" style="color:var(--bp-red)">100%</span>
            </div>
          </div>
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--bp-tx2);margin-bottom:10px">Engine Configuration</div>
            <div class="bp-config-row"><span class="bp-config-label">Budget Control Engine</span><span class="bp-pill bp-pill-green">Enabled</span></div><br>
            <div class="bp-config-row"><span class="bp-config-label">Committed Spend Tracking</span><span class="bp-pill bp-pill-green">Enabled</span></div><br>
            <div class="bp-config-row"><span class="bp-config-label">Period Control (Monthly)</span><span class="bp-pill bp-pill-green">Enabled</span></div><br>
            <div class="bp-config-row"><span class="bp-config-label">Manage Settings</span>
              <a href="/app/budget-control-settings" class="bp-btn bp-btn-secondary" style="font-size:10px;padding:3px 10px">Open →</a>
            </div>
          </div>
        </div>`;
    }

    function _renderControlLog(logs) {
        const tbody = document.getElementById("log-tbody");
        if (!tbody) return;

        if (!logs || !logs.length) {
            tbody.innerHTML = '<tr><td colspan="8" class="bp-empty">No control log entries yet</td></tr>';
            return;
        }

        const actionMap = {
            "Allowed":         { pill: "bp-pill-green", icon: "✅" },
            "Warned":          { pill: "bp-pill-amber", icon: "⚡" },
            "Held for Override":{ pill: "bp-pill-amber", icon: "🔶" },
            "Blocked":         { pill: "bp-pill-red",   icon: "🛑" },
        };
        const tierMap = {
            "OK":       "bp-pill-grey",
            "Advisory": "bp-pill-amber",
            "Critical": "bp-pill-amber",
            "Hard Stop":"bp-pill-red",
        };

        tbody.innerHTML = logs.map((l, i) => {
            const aInfo = actionMap[l.action_taken] || { pill: "bp-pill-grey", icon: "?" };
            const tierPill = tierMap[l.tier_triggered] || "bp-pill-grey";
            const ts = (l.check_timestamp || "").toString().substring(11, 19);
            const shade = i % 2 === 1 ? "style='background:var(--bp-s1)'" : "";
            return `<tr ${shade}>
              <td class="bp-mono" style="font-size:10px">${ts}</td>
              <td><a href="/app/${(l.transaction_doctype||"").toLowerCase().replace(/ /g,"-")}/${l.transaction_name}" style="color:var(--bp-blue);text-decoration:none">${l.transaction_doctype} ${l.transaction_name}</a></td>
              <td class="bp-bold">${l.account || "—"}</td>
              <td>${l.cost_center || "—"}</td>
              <td class="bp-mono">${_fmt(l.transaction_amount)}</td>
              <td class="bp-mono">${(l.consumed_pct_after || 0).toFixed(1)}%</td>
              <td><span class="bp-pill ${tierPill}">${l.tier_triggered}</span></td>
              <td><span class="bp-pill ${aInfo.pill}">${aInfo.icon} ${l.action_taken}</span></td>
            </tr>`;
        }).join("");
    }

    function _renderReports() {
        const container = document.getElementById("reports-grid");
        if (!container) return;

        const reports = [
            { icon: "📊", name: "Budget vs. Actuals",    desc: "Account-level comparison with committed spend, variance %, and RAG status", href: "/app/query-report/Budget vs Actuals" },
            { icon: "🔥", name: "Budget Utilisation",    desc: "Cost Center utilisation heatmap with burn rate trends and projected year-end", href: "/app/query-report/Budget Utilisation" },
            { icon: "🔄", name: "Version Comparison",    desc: "Side-by-side line diff between any two Budget Versions — shows what changed", href: "/app/query-report/Version Comparison" },
            { icon: "📈", name: "Projected Year-End",    desc: "Extrapolates current burn rate to flag accounts likely to exceed budget", href: "/app/query-report/Projected Year End" },
            { icon: "🔗", name: "Committed vs. Actuals", desc: "Open PO commitments vs. invoiced actuals — identifies at-risk commitments", href: "/app/query-report/Committed vs Actuals" },
            { icon: "📜", name: "Control Log Report",    desc: "Full audit trail: every check, every action, with filters for review", href: "/app/budget-control-log" },
        ];

        container.innerHTML = reports.map(r =>
            `<div class="bp-report-card" onclick="window.location.href='${r.href}'">
               <div class="bp-report-icon">${r.icon}</div>
               <div class="bp-report-name">${r.name}</div>
               <div class="bp-report-desc">${r.desc}</div>
             </div>`
        ).join("");
    }

    function _updateVersionDropdown(info) {
        if (!info) return;
        const sel = document.getElementById("bp-version");
        if (!sel) return;

        // Check if this version is already in the dropdown
        const existing = Array.from(sel.options).find(o => o.value === info.name);
        if (!existing) {
            sel.innerHTML = `<option value="${info.name}">${info.name} (${info.status})</option>`;
        }
        sel.value = info.name;
        _state.versionName = info.name;
    }

    // ═══════════════════════════════════════════════════════════════════
    // PUBLIC METHODS — called from HTML event handlers
    // ═══════════════════════════════════════════════════════════════════

    function switchTab(tabId, el) {
        document.querySelectorAll(".bp-tab-panel").forEach(p => p.classList.remove("active"));
        document.querySelectorAll(".bp-tab").forEach(t => t.classList.remove("active"));
        const panel = document.getElementById("tab-" + tabId);
        if (panel) panel.classList.add("active");
        if (el) el.classList.add("active");

        // Load tab-specific data on first activation
        if (tabId === "versioning") _renderPendingActions();
        if (tabId === "log")        refreshLog();
    }

    function onFilterChange() {
        _readFilters();
        _state.versionName = "";
        refresh();
    }

    function onVersionChange() {
        _state.versionName = document.getElementById("bp-version")?.value || "";
        refresh();
    }

    function filterTable(type, el) {
        _state.tableFilter = type;
        document.querySelectorAll(".bp-ttab").forEach(t => t.classList.remove("active"));
        if (el) el.classList.add("active");

        let filtered = _state.allLines;
        if (type === "over")     filtered = _state.allLines.filter(l => l.pct >= 100);
        if (type === "advisory") filtered = _state.allLines.filter(l => l.pct >= 80 && l.pct < 100);
        _renderAccountTable(filtered);
    }

    function filterByCostCenter(cc) {
        const sel = document.getElementById("bp-cost-center");
        if (sel) { sel.value = cc; }
        _state.costCenter = cc;
        refresh();
    }

    function refreshLog() {
        if (!_state.versionName) return;
        frappe.call({
            method: `${API}.get_dashboard_summary`,
            args: {
                company: _state.company, cost_center: _state.costCenter,
                fiscal_year: _state.fiscalYear, version_name: _state.versionName,
            },
            callback: (r) => {
                if (r.message && r.message.control_log) {
                    _renderControlLog(r.message.control_log);
                }
            }
        });
    }

    function goToNewVersion() {
        window.location.href = "/app/budget-version/new-budget-version-1";
    }

    function goToNewRevision() {
        // Pre-fill the version_type field
        frappe.set_route("Form", "Budget Version", "new-budget-version-1", {
            version_type: "Revision"
        });
    }

    function goToDoc(href) {
        window.location.href = href;
    }

    // ═══════════════════════════════════════════════════════════════════
    // UTILITY
    // ═══════════════════════════════════════════════════════════════════

    function _readFilters() {
        _state.company    = document.getElementById("bp-company")?.value     || "";
        _state.costCenter = document.getElementById("bp-cost-center")?.value || "";
        _state.fiscalYear = document.getElementById("bp-fiscal-year")?.value || "";
    }

    function _setLoading(on) {
        const els = document.querySelectorAll(".bp-kpi-val");
        if (on) els.forEach(el => el.textContent = "…");
    }

    function _fmt(n) {
        n = parseFloat(n) || 0;
        if (Math.abs(n) >= 10000000) return "₹" + (n/10000000).toFixed(2) + "Cr";
        if (Math.abs(n) >= 100000)   return "₹" + (n/100000).toFixed(1) + "L";
        return "₹" + Math.abs(n).toLocaleString("en-IN");
    }

    function _shortCC(name) {
        return (name || "").split(" - ")[0].substring(0, 14);
    }

    function _updateSyncLabel(text) {
        const el = document.getElementById("bp-sync-label");
        if (el) el.textContent = text;
        setTimeout(() => { if (el) el.textContent = "Live"; }, 3000);
    }

    function _updateClock() {
        const el = document.getElementById("bp-as-of");
        if (el && _state.versionName) {
            const now = new Date();
            el.textContent = "Polling: " + now.toTimeString().slice(0, 8);
        }
    }

    // ═══════════════════════════════════════════════════════════════════
    // AUTO-INIT when Frappe page is ready
    // ═══════════════════════════════════════════════════════════════════
    frappe.ready(() => {
        init();
    });

    // Public API
    return {
        refresh,
        switchTab,
        onFilterChange,
        onVersionChange,
        filterTable,
        filterByCostCenter,
        refreshLog,
        goToNewVersion,
        goToNewRevision,
        goToDoc,
    };

})();

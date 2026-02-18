## Custom Doctypes

| Doctype | Type | Purpose |
|---------|------|---------|
| Budget Version | Main | Master version control record — one per CC + FY |
| Budget Line | Child Table | One row per GL Account with annual budget + distribution |
| Period Budget | Child Table | 12 monthly rows per Budget Line (auto-generated) |
| Budget Control Log | Main | Immutable audit log of every budget check |
| Budget Control Settings | Single | Global thresholds, feature flags, approval rules |
| Distribution Template | Main | Reusable seasonal spread patterns (% per month) |
| Distribution Template Detail | Child Table | Monthly weight rows |

## Enforcement Tiers

| Tier | Threshold | Action | What Happens |
|------|-----------|--------|--------------|
| Advisory | ≥ 80% | WARN | Transaction allowed. Warning shown. CC Owner notified. |
| Critical | ≥ 95% | HOLD | Transaction held. Override request created. FC notified. |
| Hard Stop | ≥ 100% | BLOCK | frappe.throw() — submission blocked. Revision required. |

## Document Events Wired

| Doctype | Hook | Action |
|---------|------|--------|
| Purchase Order | on_submit | Encumber committed spend on budget line |
| Purchase Order | on_cancel | Release commitment — restore available balance |
| Purchase Invoice | before_submit | 3-tier budget check against actuals + committed |
| Journal Entry | before_submit | Check manual debit entries against budget |
| Expense Claim | before_submit | Check expenses against department budget |
| Payment Entry | before_submit | Check advance payments |

## Scheduler Tasks

| Frequency | Task |
|-----------|------|
| Daily | Refresh YTD actuals cache on all active versions |
| Daily | Check and escalate stalled approval requests |
| Daily | Process carry-forward unspent period balances |
| Weekly | Send utilisation digest to Cost Center owners |
| Monthly | Send budget review report to Finance Controller + CFO |
| Monthly | Lock closed fiscal periods (if enabled) |

## Reports

- Budget vs. Actuals (Script Report)
- Budget Utilisation (Script Report)
- Version Comparison (Script Report)
- Projected Year-End (Script Report)
- Committed vs. Actuals (Script Report)

## App Structure

```
budgetpro/
  budgetpro/
    hooks.py                         ← All event wiring
    doctype/
      budget_version/                ← Main version controller
      budget_line/                   ← Account-level budget amounts
      period_budget/                 ← Monthly period rows
      budget_control_log/            ← Immutable audit trail
      budget_control_settings/       ← Global config (Single)
      distribution_template/         ← Seasonal spread templates
    engine/
      control_engine.py              ← 3-tier enforcement logic
      distribution.py                ← Top-down distribution + period spreading
    page/
      budget_dashboard/              ← Real-time Frappe Page
        budget_dashboard.py          ← Python API (whitelisted methods)
        budget_dashboard.html        ← Frappe Page template
    public/
      css/budget_dashboard.css       ← Dashboard stylesheet
      js/budget_dashboard.js         ← Interactive frontend
    tasks/
      daily.py                       ← Daily scheduler tasks
      weekly.py                      ← Weekly digest
      monthly.py                     ← Monthly report + period lock
    setup/
      install.py                     ← after_install / after_migrate hooks
    report/
      budget_vs_actuals/
      budget_utilisation/
      version_comparison/
      projected_yearend/
      committed_vs_actuals/
    fixtures/
      role.json                      ← Pre-created roles
```

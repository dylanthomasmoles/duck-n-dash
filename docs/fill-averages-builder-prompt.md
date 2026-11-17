# Builder prompt: fill policies and average references

Historical plan: rolling and missing-value semantics here are superseded by
[rolling-metrics.md](rolling-metrics.md). Do not reintroduce dataset coverage or additive filling.

Read docs/HANDOFF.md, README.md, docs/dashboard-engine.md and
docs/time-series-fill-averages-plan.md. Inspect git status and current code first.

Goal: make time-series reference lines meaningful for both period volumes and
ratios, and prevent automatic filling from inventing inactive group histories.
Implement the agreed plan with activity filling as the default, explicit all-axis
filling, mean/overall reference modes and inward-positioned labels.

Preserve existing local edits, particularly trading_dashboard.py and
demand_dashboard.py. Plot implementations now live in duckndash/plots/. Do not
overwrite dashboard experiments or repair unrelated unfinished work silently.

Implement, test and document the complete plan. Run the full suite, relevant
benchmark checks and visual checks for the reported trading chart. If unrelated
local work prevents a check, report the exact limitation and run unaffected checks.
Update the guide and handoff with actual results and migration guidance. No
commit, publishing, broad refactor, translucent boxes or automatic denominator
inference is requested.

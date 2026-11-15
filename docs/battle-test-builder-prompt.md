# Builder prompt: battle-test authoring improvements

Read docs/HANDOFF.md, README.md, docs/dashboard-engine.md,
docs/ROADMAP.md and docs/battle-test-improvements-plan.md. Inspect current code,
tests and git status before making changes. The repository and existing local
edits are the implementation source of truth.

Overall goal: make it possible for a dashboard author or coding agent to express
the Duck and Cover battle-test analyses with reusable DuckNDash components and
public APIs, reducing custom SQL/Plotly/Streamlit plumbing without obscuring
which population is filtered, transformed or aggregated.

Implement the complete agreed plan in order:
1. Derived columns and metric helpers.
2. Public extensions and row-level scatter/line plots.
3. Exact binary ROC/AUC.
4. In-app runner and Streamlit-theme integration.

Treat these as sequential verified checkpoints, not four alternatives. After each
checkpoint, run the full suite plus relevant tests, update authoring examples/docs
and handoff, then continue. Do not stop at a plan or a partial implementation.

Preserve existing local edits and dashboard starters; inspect rather than overwrite
them. Keep general helpers at metrics.Count/Sum/Mean, and model helpers under
metrics.model. Do not add a basic namespace or ratio helpers. Post-filter columns
use shared filtered populations, before scopes; prohibit filtering on them and
using them in rolling metrics.

Use the existing generated datasets. At completion, exercise the four starters,
record remaining friction, report tests/benchmarks and any unavailable checks,
and mark plan status accurately. Do not automatically implement newly discovered
requirements, packaging, deployment, MCP, new datasets or a separate style system.

No commit, release or publishing is requested. Preserve the final changes for review.

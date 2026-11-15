# DuckNDash battle-test improvements

Status: all four builds implemented and verified 15 November 2026.

Checkpoint 1: 119 tests pass (including 9 focused column/helper tests); the
million-row benchmark passes, including filtered-statistic equivalence and cache
reuse (7 output rows, 0.0192 s query / 0.0045 s cached in this local run).
Competitor and demand starters render against full committed data. Column stages,
helper signatures and population guidance are documented in dashboard-engine.md
and authoring.md. The author's no_activity default and solid one-way lines remain.

Checkpoint 2: 123 tests pass, including four extension/row tests. Dataclass custom
Plotly and native displays, applied controls, hidden suppression, grids, duplicate
x, null gaps, line ordering, projection and derived values are covered. Demand's
residual scatter renders on full data. Million-row benchmark passes; an explicitly
filtered one-day scatter sends 2,740 rows / 66,689 JSON bytes (0.0043 s query).
No sampling or payload limit is implied. Public extension/row APIs and recipes are
documented in dashboard-engine.md and authoring.md.

Checkpoint 3: 130 tests pass, including seven exact ROC tests. AUC is verified
against independent weighted pairwise concordance and the saved sklearn OOT/Silver
evaluation (logistic 0.6015718752, GBM 0.6040630778). Full-data ROC preserves 99,655
threshold rows across those two models. Million-row weighted tied-score benchmark
passes (101 points, 0.0339 s query / 0.0007 s cached). Demand renders five charts,
including ROC. Exact thresholds, validation/exclusions, undefined classes, frame
contracts and payload costs are documented. No runtime fitting/dependency added.

Checkpoint 4: all 142 tests pass, including seven runner/theme tests, four
full-dataset starter integration tests and an additional reporting/rolling edge
test. Million-row benchmark passes (filtered stats 0.0163 s, exact weighted ROC
0.0357 s with all 101 thresholds). Both TOML themes were visually inspected in
separate local Streamlit processes, including reference, grouped and histogram/box
colour coordination. All four starters and demo use run without losing authored
defaults/content; custom main remains supported. Generated data are byte-unchanged.

The consolidated manual is authoring.md, with complete API/frame contracts in
dashboard-engine.md and runnable root-level recipes. Per-checkpoint evidence,
final commands, limitations and remaining friction are in battle-test-verification.md.
No packaging, deployment, MCP, new datasets, commit or publishing was performed.

## Goal and order

Enable authors and coding agents to assemble useful analytical dashboards through
reusable public components, reducing custom SQL/Plotly/Streamlit glue while keeping
population and aggregation semantics explicit.

Four sequential, independently verified builds:
1. Derived columns and metric helpers.
2. Public extensions and row-level plots.
3. ROC/AUC support.
4. App runner and Streamlit-theme integration.

Update authoring documentation/examples at each build, then consolidate the
agent-friendly manual. Preserve local edits and starters. Packaging, deployment,
MCP, new datasets and a separate styling system are excluded.

## Build 1: derived columns and metric helpers

### Column stages

```python
dataset = dnd.Dataset(
    ...,
    columns=(dnd.Column("residual", "purchased - prediction_gbm"),),
    post_filter_columns=(dnd.Column(
        "relative_premium", "premium / NULLIF(AVG(premium) OVER (), 0)"),),
)
```

Add immutable Column(name, expression), with execution order:
preparation SQL -> upfront columns -> shared dashboard/display filters including
reporting bounds -> post-filter columns -> scoped aggregation or row rendering.

- Trusted author SQL, evaluated in declaration order. Reject duplicate names,
  source collisions and unresolved forward references.
- Upfront columns are ordinary prepared columns, usable everywhere.
- Post-filter columns allow window expressions/ranks/percentiles. Their population
  is selected by shared filters only; metric scopes never redefine them.
- They cannot be filter columns, including scoped/static filters, or rolling
  inputs. Detect indirect metric dependencies too.
- Preserve rolling history for source/upfront columns using a separate reporting
  population where needed; do not truncate history to implement this feature.
- Apply stages consistently to metrics, one-/two-way aggregations, distributions,
  scenarios, row plots and model diagnostics.
- Source/upfront metadata provides filter options. Post-filter factor bins use
  their filtered population, not unfiltered source edges.
- Include definitions/populations in cache signatures and preserve session isolation.

### Metric helper families

```python
from duckndash import metrics

metrics.Count("quotes")
metrics.Sum("gwp", "written_premium")
metrics.Mean("average_price", "premium")
metrics.model.BrierScore("brier", actual="purchased", prediction="prediction_gbm")
metrics.model.Accuracy("accuracy", actual="purchased", prediction="prediction_gbm",
                       threshold=0.5)
```

- Count/Sum/Mean live directly under duckndash.metrics; no public basic namespace.
- Helpers return existing Metric objects and support familiar alias, format, scope
  and applicable null/additive options.
- Count defaults to rows, optionally non-null column counting. Sum/Mean use SQL
  null semantics. Quote column identifiers; arbitrary expressions use Column/Metric SQL.
- BrierScore averages squared probability error; Accuracy averages correct binary
  classifications using prediction >= threshold. Exclude missing actual/prediction
  pairs, document binary requirements and use overridable default formatting.
- No ratio helpers: use DerivedMetric for ratios of aggregates and custom SQL for
  mean-of-ratios/bespoke calculations. No LogLoss or weighting API in this build.

## Build 2: extensions and row-level plots

### Public extension contract

- Export BaseDisplay (name, optional title, render(engine, filters=..., key=...)).
- BasePlot adds data(), figure_from_data(), customise, default figure() and
  Streamlit Plotly rendering.
- Document dataclass-based extensions compatible with recursive control resolution.
- Replace fixed built-in acceptance lists in Dashboard/PlotGroup with the contract.
  Preserve constructors, unique names, filters, hidden-query suppression and grids.
- Batching is optional for extensions; preserve existing supported batching.
- BaseDisplay allows non-Plotly rendering; BasePlot defaults to Plotly.
- Document data contracts and compatibility with plot-derived tables.

### ScatterPlot and LinePlot

```python
dnd.ScatterPlot("Residuals", x="prediction_gbm", y="residual",
                group_by="cover_level", hover_columns=("quote_id",))
```

- x/y are source/upfront/post-filter columns, not metrics. Support one/multiple y.
- Project only required columns after shared filtering/post-filter calculations.
  Reject scoped predicates.
- Preserve individual rows and duplicate x; groups split traces without aggregation.
- Scatter uses markers. Line sorts by x within series, with order_by for tie ordering.
- Omit null x; keep null y gaps and do not connect across them.
- No implicit sampling, deduplication or row caps; document browser-payload costs.
- Use extension defaults and frame rendering. Keep histograms server-aggregated:
  derived residual/error columns feed existing HistogramPlot.

## Build 3: exact binary ROC/AUC

- ROCPlot accepts binary actual, prediction column(s) and optional weight column.
- Apply shared/static filters and post-filter stages; reject scoped predicates.
- Compute in DuckDB, returning exact tied-score thresholds/endpoints plus per-model
  AUC and diagnostics. Verify AUC against an independent implementation.
- Require finite binary targets, finite probabilities in [0,1], finite nonnegative
  weights. Exclude null pairs/zero weights; raise clearly for other invalid values.
- Eligibility is per model; expose eligible/excluded counts and weight totals.
- Single-class populations have undefined AUC and explanatory empty curves, not crashes.
- Plot FPR vs TPR, chance diagonal and AUC legend labels. No silent approximation
  or point reduction.
- Integrate BasePlot, grids/dashboard, caches and DataTable.from_plot; document
  primary ROC data versus auxiliary AUC/diagnostics.
- Add demand examples without introducing runtime model fitting.

## Build 4: in-app runner and themes

### Runner

```python
dnd.run(build_dashboard, page_title="Duck and Cover · Trading", caption="...")
```

- Accept Dashboard or zero-argument factory; recommend factories for construction errors.
- Configure page before construction/rendering; default wide layout; expose title,
  icon and caption.
- Show useful expected configuration/data errors. Log unexpected exceptions and
  show concise messages. Preserve Streamlit stop/rerun control flow.
- Allow author missing-data messages; no hardcoded generator command.
- Replace starter/demo boilerplate without overwriting content/local edits. Custom
  main functions remain supported. No CLI launcher/subprocess/theme-selection API.

### Theme integration

- Use Streamlit TOML/chart palettes by default; remove unnecessary hardcoded colours.
- Preserve coordinated series/reference, grouped bar/line and histogram/box colours,
  plus intentionally neutral elements.
- Document render-time theme behaviour and native fallback outside Streamlit; do
  not promise standalone exports automatically inherit the theme.
- Add trace metadata identifying role, metric/source and grouping identities so
  customise need not parse labels. Keep author overrides last and preserve them.
- Defer semantic colour maps, style classes and an independent theme system.
- Supply two theme-file examples and separate-process launch commands; no promised
  per-page themes in a multipage app.

## Verification and documentation

Run the full existing suite plus focused checks after each build:

- Columns: dependencies, filtered statistics, scopes, reporting/history bounds,
  prohibited uses, consuming query paths, bins, caching and session isolation.
- Helpers: explicit SQL equivalence, nulls, Count variants, scopes, thresholds and
  formats. Include DerivedMetric/custom SQL ratio examples.
- Extensions/rows: custom subclass, controls, hidden queries, grids, duplicate x,
  ordering, gaps, projection and derived values.
- ROC: perfect/reversed/tied/constant scores, weights, exclusions, invalid inputs,
  single classes, independent AUC results and aggregate payloads.
- Runner/themes: normal/error paths, widget state, overrides and coordinated
  colours; visually inspect browser output, not just serialized figures.
- Extend benchmarks for filtered statistics and ROC. Document raw payload costs
  without arbitrary performance thresholds.
- Update API docs, runnable recipes, migration notes and handoff throughout. Revisit
  all four battle-test starters and record remaining friction without auto-expansion.

Completion means all four builds work together, existing behaviour remains covered,
and authors/agents can discover and use the new public APIs from documentation.
Record actual validation and limitations; do not claim completion merely because
the new classes/functions exist.

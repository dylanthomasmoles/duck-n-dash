# Heatmaps, tables, KPI cards and double lift

Status: agreed and implemented on 12 November 2026. Read HANDOFF.md and the
current usage guide first. Preserve existing local edits.

## Summary and sequence

1. This build: two-way heatmaps, independent data/scenario tables, KPI cards and
   double-lift plots.
2. Next wave: time-series key-date annotations and other existing-plot
   enhancements, to be specified separately.
3. Afterwards: convincing synthetic datasets and battle testing across different
   data shapes and analytical objectives.

Continue using DuckDB for analytical processing, Polars for results, Plotly
graph_objects for figures and Streamlit for dashboard composition. Do not
implement the later waves in this build.

## Public interfaces and behaviour

### Two-way heatmaps

```python
HeatmapPlot(
    "Conversion by age and premium", x="age", y="premium", z="conversion",
    x_bins=BinSpec(n=10), y_bins=BinSpec(n=10), hover_metrics=("quotes",),
)
```

- Require two distinct source factors and one registered colour metric. Optional
  registered hover metrics supply exposure or other context.
- Each axis supports numeric bins or categorical levels. Expose x_levels,
  y_levels, max_categories=20 and show_other=True.
- Automatic categorical selection requires an explicit rank_by registered
  metric. Select each axis independently over the shared-filter population using
  that metric. Explicit levels bypass ranking for that axis.
- Reuse source-stable bins, category identities, Missing/Other handling and
  deterministic ordering. Map both factors before aggregating original rows.
- Calculate scoped aggregates, ratios and derived metrics per cell, never by
  averaging preaggregated values. Absent cells remain null gaps.
- Hover includes factor labels, colour metric and supporting metrics. No further
  grouping/faceting or automatic exposure thresholds in this version.

### Independent tables and plot-data utility

```python
DataTable("Weekly trading", query=QuerySpec(
    ("quotes", "nipq"), grain="weekly", group_by=("product",),
))
ScenarioTable(
    "Models versus base", scenario_column="rating_version", base="current",
    metrics=("quotes", "nipq"), group_by=("product",),
)
```

- DataTable independently executes a concrete QuerySpec, intersecting dashboard
  filters with its query filters. Display dimensions and metrics using metric
  aliases/formats. Keep numeric values numeric; formatting is presentation only.
- Add DataTable.from_plot(name, plot): store the plot definition and obtain its
  analytical data using applied controls/filters without rendering it.
- Expose data(engine, filters=...) on all plot wrappers, returning their primary
  analytical Polars frame. For auxiliary data (shared bars, box margins), the
  table utility displays the primary frame only; document this limitation.
- Use Streamlit dataframe facilities without pandas processing.
- ScenarioTable compares scenario-column values against a named base, not
  arbitrary filter-defined populations. Aggregate registered metrics by scenario
  and optional grouping dimensions, then align each scenario with the base.
- Return a long table with grouping columns, scenario, metric, scenario value,
  base value, absolute difference and relative difference (scenario-base)/base.
- Omit base-versus-itself rows. Retain scenarios with absent matching bases and
  null comparisons. Zero base gives null relative difference.
- No automatic deduplication, significance tests, totals rows or interactive
  scenario selector. Authors prepare data and use existing filters.

### KPI cards

```python
KPICard("Total quotes", metric="quotes")
```

- One overall registered metric under dashboard and static card filters.
- Metric label/formatting with optional title override; null displays as an em dash.
- Render using Streamlit metrics, including inside PlotGroup. No delta, baseline
  selection or trend sparkline.

### Double lift

```python
DoubleLiftPlot(
    "Candidate versus current", actual="observed_rate",
    base_prediction="current_prediction", candidate_prediction="candidate_prediction",
    exposure="exposure", ranking="ratio", buckets=10,
)
```

- Inputs are paired numeric source columns on one row. Actual and predictions
  are per-unit values, suitable for probabilities or continuous model responses.
- Plot exposure-weighted actual/base/candidate means in original units. Exposure
  is optional and defaults to weight 1. No automatic calibration/normalisation.
- ranking="ratio" (default) orders ascending by candidate/base; require base > 0
  and candidate >= 0. ranking="difference" orders by candidate-base and permits
  negative predictions. Do not automatically shift predictions.
- Exclude rows with null/non-finite actuals, predictions or weights, non-positive
  weights, or undefined/non-finite ranking values. Expose eligible/excluded row
  counts and exposure diagnostics. Report unknown/non-finite exposure separately
  rather than including it in an exposure total.
- Use approximately equal-exposure buckets. Keep identical scores together:
  assign each distinct score block by its cumulative exposure midpoint. Never
  arbitrarily split ties; buckets can be empty or imperfectly balanced.
- Return occupied buckets in order with score bounds, row count, exposure and
  three weighted means. Include them in hover and render three line traces over muted exposure bars
  on separate left (exposure) and right (mean) axes, as agreed in follow-up.
- Shared dashboard/static filters apply before ranking/bucketing. Reject scoped
  predicates: inputs are source columns, not scoped metrics.
- No automatic pairing, deduplication, confidence intervals or extra grouping.
  Authors prepare paired model predictions upstream.

## Implementation and integration

- Add cached engine operations for two-factor aggregation and double lift.
  Reuse focused bin/category and metric-expression helpers; do not derive
  heatmaps by joining one-way aggregates.
- Scenario tables reuse grouped aggregation before aligned comparisons.
  Preserve null grouping keys during alignment.
- Heatmap/scenario/KPI caches depend on resolved metric definitions. Double lift
  depends on source columns, filters, ranking and buckets, not metric definitions.
- Add consistent data() access without breaking existing figure() or
  figure_from_data(); reuse it in figure construction where practical.
- Export new classes and support standalone displays and PlotGroup members.
  Preserve unique names, session isolation and hidden-display query suppression.
- Extend compatible QuerySpec batching to independent DataTables and KPI cards.
  Plot-derived tables reuse plot caches; their source plot need not be visible.
- Resolve controls before queries. Do not expand supported control-binding
  fields in this wave.
- Plotly additions retain figure(), figure_from_data() and customise. Tables and
  KPI cards expose data()/render(), without manufacturing Plotly figures.
- Keep Dashboard.plots and PlotGroup names for compatibility. Change sidebar
  selection label from "Plots" to "Displays".

## Tests and acceptance

- Heatmaps: direct row-level aggregates, both-axis bins/categories, pooled
  ranking, levels, Other/Missing, scopes, derived ratios, sparse cells and hover.
- Tables: independent queries, plot-data equivalence, applied control resolution,
  filter intersection, numeric formatting and hidden-source-plot reuse.
- Scenarios: alignment, null keys, absent bases, zero/negative denominators,
  absolute/relative differences and correctly recalculated ratios.
- KPIs: overall aggregation, scopes, formatting, nulls, grids and query reuse.
- Double lift: both ranking modes, negative predictions under difference mode,
  weighted means, ties, bucket balance, exclusions, diagnostics, empty data and
  conservation of eligible exposure/counts.
- Verify cache reuse/invalidation, session isolation, unique names, mixed grids
  and hidden-display query suppression.
- Run the full unittest suite. Extend the million-row benchmark with heatmap and
  double-lift smoke checks; verify analytical totals and aggregate-only payloads.
- Update demo, README, usage guide and handoff. Retain the later annotation/
  enhancement wave and synthetic-data battle testing as future work.


## Completion and validation

All planned displays, primary data() access, query batching and PlotGroup
integration are implemented. Existing local handoff edits and demo changes were
preserved. Streamlit tables use Arrow inputs with numeric values retained;
scenario rendering uses per-metric sections to support different units/formats.
DoubleLiftResult exposes bucket data and separate row/exposure diagnostics.

Validation: 86 tests pass. The million-row benchmark verifies heatmap totals,
double-lift row/exposure conservation and weighted means, cache reuse and bounded
payloads (84 heatmap cells/~13 KB, ten lift buckets/~11 KB). README and the usage
guide document the interfaces and limitations. The later annotation/enhancement
and synthetic-data battle-testing waves remain future work.

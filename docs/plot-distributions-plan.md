# Bar, histogram and box plots — agreed build plan

Status: agreed and implemented on 12 November 2026. Read HANDOFF.md and the
current usage guide first. Preserve existing local edits and PlotGroup support.

## Summary

Add independent Plotly graph_objects wrappers: BarPlot for aggregated metrics,
HistogramPlot for binned distributions, and BoxPlot for distribution summaries.
DuckDB performs all aggregation/statistics. Only bins and summaries reach the
browser. Native histogram traces, KDE, violins, sampling and individual sample
or outlier points are excluded.

## Public API

All wrappers expose name, x, group_by, filters, title, customise, figure(),
figure_from_data() and render(). Accept a string or collection for group_by.
Return go.Figure; call customise after constructing the complete figure.

```python
BarPlot("Quotes by age", x="age", y="quotes", bins=BinSpec(n=10),
        group_by="product", stacked=False)
HistogramPlot("Premium distribution", x="premium", bins=BinSpec(n=10),
              group_by="product", stacked=False,
              normalization="count", marginal="box")
BoxPlot("Premium by product", x="premium", group_by="product")
```

### BarPlot

- Require one registered metric as y.
- Support existing one-way bins, levels, max_categories=20 and show_other=True.
  Without bins, aggregate distinct/category values; with bins, use numeric bins.
- Default stacked=False: side-by-side groups. True: additive stacking. With no
  grouping, stacking has no effect. Authors decide whether stacking is meaningful.
- Retain scope, derived-metric, ranking, Other and missing-category semantics.
- No percentage normalisation or plot-owned controls.

### HistogramPlot

- Require numeric source x; count one observation per filtered source row.
  No y metric or weights.
- Default bins=BinSpec(n=10); support existing equal-width, quantile and explicit
  bins. Source-derived boundaries are stable and shared across groups.
- normalization is "count" (default) or "probability_density". Density equals
  count / (group_count * bin_width), separately per group. Each group integrates
  to one; stacked density is not pooled normalisation.
- stacked=False overlays groups at opacity 0.5; True stacks at opacity 1.
- marginal is None (default) or "box". Boxes sit above the histogram with a
  shared numeric x-axis and matching group colours.

### BoxPlot

- Numeric source x, horizontal boxes, one per grouping combination.
- DuckDB continuous quartiles at 0.25, 0.5 and 0.75.
- Whiskers are actual minimum/maximum observations within the inclusive interval
  [Q1 - 1.5*IQR, Q3 + 1.5*IQR]. No sample or outlier points.
- Histogram margins reuse summary calculation and trace helpers; wrappers do not
  construct or render through one another.

## Analytical implementation

### Bars

Reuse engine.one_way() with y as its bar metric and no line metrics. Render a
single y-axis. Preserve category identities/order, including actual labels named
Other/Missing versus synthetic buckets. Use Plotly group mode by default and
relative mode for additive stacks, separating negative values below zero.

### Histograms

Add engine.histogram(column, *, filters=(), bins=BinSpec(n=10), group_by=()).
Return a Polars frame with group columns, bin_index, bin_left, bin_right, count.

- Apply shared dashboard and static plot predicates in DuckDB. Reject scoped
  predicates for histogram/box queries, which have no metric scope.
- Exclude null/non-finite numeric values; retain null grouping values as a group.
- Reuse bin boundaries, converting automatic unbounded tails to finite source
  minimum/maximum boundaries. Explicit bins exclude observations outside their
  declared range.
- Intervals are left-closed/right-open, final upper boundary included. Constant
  data uses a single finite width-1 bin centred on the value.
- Return all bins for each observed group, filling empty counts with zero. Omit
  groups with no eligible observations.
- Render go.Bar on a numeric axis using actual centres/widths. Hover shows bin
  boundaries and counts, plus density when selected.
- Density denominators count observations inside displayed bins. No categorical
  top-N or Other transformations.

### Box summaries and margins

Add engine.box_summary(column, *, filters=(), group_by=()). Return group columns,
count, q1, median, q3, lower_fence, upper_fence; fence values are observed whisker
endpoints. Exclude null/non-finite values and omit empty groups. Singleton and
constant groups have coincident quartiles/whiskers.

Render precomputed go.Box traces without raw samples. Histogram margins summarise
all eligible filtered observations, including those outside explicit histogram
edges; document this and ensure the shared axis includes both distributions.
Use compact top subplots with separate group positions, one legend entry per
group, and linked histogram/box legend toggling.

### Caching and integration

- Cache summaries/counts in the existing bounded cache using columns, filters,
  grouping and bins where applicable. Dataset refresh invalidates entries.
  Keep metric-independent queries independent of metric-registry fingerprints.
- Use deterministic group ordering and matching colours within each figure.
- Export all classes; support standalone Dashboard plots and PlotGroup members.
  Preserve unique-name checks, session isolation and hidden-plot query suppression.
- Leave XY/time-series query batching unchanged. Share focused helpers without
  introducing wrapper inheritance.
- figure_from_data() consumes the engine frames above; histograms accept an
  optional separate box-summary frame for margins.

## Tests and acceptance

- Compare bar aggregates with one-way results: scoped/derived metrics, top-N,
  Other/Missing, bins and sparse groups. Assert rendering modes, negative stacks,
  labels, formatting and customization.
- Verify histogram counts, shared edges, interval endpoints, empty bins, explicit
  exclusions, constant data and null/non-finite handling. Verify per-group density
  integrates to one with unequal widths and is unchanged by stack mode.
- Verify quartiles/observed whiskers with outliers, singletons, constants and null
  groups. Margins match standalone summaries, share colours/axes and send no samples.
- Empty filters produce valid empty figures; scoped distribution predicates raise
  clear errors. Check cache reuse/invalidation, hidden plots, selection and grids.
- Run the full unittest suite. Extend the million-row benchmark with histogram
  and box smoke checks; confirm payload scales with bins/groups, not source rows.
- Update demo, README, usage guide and handoff with examples, normalization and
  finite-bin semantics. Preserve pre-existing edits.


## Completion and validation

Implemented all three independent wrappers, DuckDB histogram/box endpoints,
metric-independent distribution caches, PlotGroup integration, demo examples and
usage documentation. Existing local handoff/plan edits and prior plot behaviour
were preserved.

Validation: 73 tests pass. The million-row benchmark verifies histogram and box
counts, cached summaries and bin/group-bounded payloads (84 histogram rows, seven
box rows and approximately 22 KB for the marginal figure). Equal-width rare tails
are retained when central boundaries collapse. Explicit bins require finite,
positive widths at floating-point precision; automatic constant sources use the
specified width-1 bin. See dashboard-engine.md for the current API and limits.

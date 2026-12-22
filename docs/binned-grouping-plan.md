# DuckNDash binned grouping and reusable columns

## Objective

Make numeric banding available throughout DuckNDash, using the existing
`BinSpec` rules and the shared analytical backend. Authors should be able to
define a band once for a dashboard or request it directly in a display's
grouping. Both forms should produce equivalent results and reuse compatible
DataViews and cached results.

Build the named-column support first, then use the same implementation for
inline grouping. Deliver both forms across the supported grouping APIs before
closing this plan.

## Agreed authoring API

Extend `BinSpec` with an optional keyword-only `column` argument. Keep its
existing positional mode argument, `n`, quantile bounds, explicit edges,
labels and tail settings. Existing calls such as `BinSpec(n=10)` and
`BinSpec("explicit", edges=(0, 25, 50))` remain valid for an axis whose
source column is supplied separately.

### Reusable column

Allow `Column.expression` to accept either a SQL string or a column-bound
`BinSpec`.

```python
import duckndash as dnd

dataset = dnd.Dataset(
    "quotes.parquet",
    columns=(
        dnd.Column("age_band", dnd.BinSpec(column="age", n=10)),
        dnd.Column(
            "premium_band",
            dnd.BinSpec(
                column="premium",
                mode="explicit",
                edges=(0, 100, 250, 500),
                labels=("0 to under 100", "100 to under 250", "250–500"),
                show_tails=False,
            ),
        ),
    ),
)

trend = dnd.TimeSeriesPlot(
    "Quotes by age", x="quote_date", y="quotes",
    group_by="age_band",
)
age_filter = dnd.Filter("age_band", widget="multiselect")
```

An upfront binned column is a regular named categorical column. It can be
grouped, plotted, filtered, included in data tables and exports, referenced in
later SQL column definitions, and used in explicit DataViews. Authors can
declare multiple independent bandings of one source using unique column names.
Declarations follow the existing dependency and stage rules of `Dataset.columns`
and `Dataset.post_filter_columns`.

### Inline grouping

```python
age = dnd.BinSpec(column="age", n=10)

bars = dnd.BarPlot(
    "Channel by region and age", x="channel", y="quotes",
    group_by=["region", age],
)

view = dnd.DataView(
    "Age-band trend",
    dnd.QuerySpec(
        metrics=("quotes", "sales", "conversion"),
        x="quote_date", grain="daily", group_by=("region", age),
    ),
)
trend = dnd.TimeSeriesPlot.from_view("Conversion", view, y="conversion")
```

Every public `group_by` input should accept a column name, a column-bound
`BinSpec`, or an iterable of either, including mixed lists, tuples and
one-shot generators. Normalize inputs to immutable tuples once at the API
boundary, preserving their declared order. Empty groupings keep their current
meaning. Use this normalization in direct engine APIs, request models and
display constructors.

An inline `BinSpec(column="age", ...)` produces the result column `age_band`.
Use that name in tables, legends, hover fields, ordering selectors and result
metadata. A DataView can expose this name as a grouping or select it as the
category of a view-backed bar plot. The inline band is local to its request and
does not become a dashboard filter option automatically. Authors who want a
filter on the band can declare a reusable column.

Recognize an existing named column with the same output name and matching
`BinSpec` as the same grouping. Reject an ambiguous name or conflicting
definition in the same request, including case-insensitive clashes with source
columns, other grouping dimensions, the axis, metric outputs or reserved
columns. Independent requests can use different bin settings for `age` and
expose their own `age_band` without interfering with each other. Authors who
need both settings in one grouping can declare named columns with distinct names.

## Binning semantics

Use the boundary and label rules already documented in
[category-ordering.md](category-ordering.md) for equal-width, quantile and
explicit bins. The `n` argument counts interior intervals. Low and high tails
are additional when enabled. Preserve the established interval endpoint rules,
duplicate-edge collapse, point bins, and author-specified labels. Maintain
numeric interval order, including custom labels, in group presentation and
filter choices. Keep null groups distinct from a literal label such as `Missing`.

For both reusable and inline grouping columns, every original row is retained.

| Input | Result |
| --- | --- |
| Finite value in an interval | Interval label |
| Finite value outside the edges, `show_tails=True` | Corresponding tail label |
| Finite value outside the edges, `show_tails=False` | Null band |
| Null or non-finite input | Null band |

This is the agreed `show_tails=False` behavior for new grouping/column uses.
It assigns an unclassified row a null band, so grouping does not alter the
underlying population or total. DuckNDash's existing missing-group convention
applies. Authors can select the bands they want using ordinary predicates on a
named column. Existing plot-axis `bins=` operations keep their original
out-of-range exclusion and visualization behavior.

Ordinary source and upfront-column automatic bin boundaries are stable for a
dataset version, independent of dashboard filters, metric scopes, plot
viewports and requested metrics. Explicit edges need no discovery scan.
Recalculate automatic boundaries when the dataset or relevant column definition
changes, including an explicit Refresh data action. An empty or all-nonfinite
source must still yield valid nullable band columns.

Keep the existing stage rules for post-filter columns. Where a bin source is a
post-filter numeric column, use the shared filtered population available at that
stage, consistent with existing post-filter binning. Its edges and cache key
must reflect that population. Post-filter bands inherit the existing restrictions
on filter predicates and rolling inputs/groupings. A bin on an upfront numeric
source continues to use source-stable edges even when evaluated later. Add
coverage for declaration-order dependencies in both stages. See
[derived columns and metric helpers](dashboard-engine.md#derived-columns-and-metric-helpers).

## 1. Implement shared bin classification and reusable columns

Relevant code includes `models.py` (`Column`, `BinSpec`), `populations.py`
(`PopulationStages._append_columns`) and `engine.py` (`_refresh`, `bin_edges`,
`_bin_intervals`, `_bin_label`, `filter_options`).

- Validate a bound spec's source name, numeric source type, settings, labels and
  dependencies. Keep specs immutable and hashable and preserve existing SQL
  column validation. For existing axis `bins=` arguments, a supplied bound
  source must agree with the axis.
- Reuse the existing interval discovery and labeling logic. Extract the common
  interval-to-SQL classification code where useful so endpoint comparisons are
  implemented once. Existing one-way, histogram and heatmap paths can retain
  their own result identities and population rules. Preserve their current
  results through the refactor.
- Compile the band at the engine's column preparation stage, using a typed
  nullable categorical label (a string suitable for normal filters and result
  frames). Keep the small ordered interval metadata alongside its definition.
  Bind or quote column names, labels and boundaries safely.
- Resolve automatic edges on the appropriate relation after preceding column
  declarations are available. During `_refresh`, obtain boundaries from the
  relation currently being built; calling the existing public `bin_edges()`
  through `_refresh()` can recurse or use stale prepared data. Share the
  underlying edge calculation with a dataset/version-aware metadata cache.
  Reuse that metadata in both named and inline definitions.
- Preserve declaration order, source/declaration collision checks, schema
  introspection, refresh invalidation and filter options. A named upfront band
  is part of the prepared schema. Its values and grouping labels use the same
  interval metadata. Avoid transferring raw source rows into Python or
  unconditionally materializing a separate copy of the dataset.

## 2. Resolve inline grouping before planning and execution

The desired flow is:

```text
Column("age_band", BinSpec(...))     group_by=("region", BinSpec(...))
                |                                    |
                +----- shared band definition -------+
                                  |
               canonical query shape and output names
                                  |
                 shared DataView / cache lookup
                          /               \
                        hit               miss
                         |                  |
                         |        resolve/reuse edges and
                         |        named or query-local SQL band
                         |                  |
                         |            execute query
                         |                  |
                         +--------+---------+
                                  |
                        result frame with bands
                                  |
                    plots, tables, report export
```

Retain the complete bound spec in the logical request until the resolver can
account for the dataset and population. Normalize the group dimensions to
their effective string names for SQL compilation and result projection. Use
the resolved band definitions and names in query identities. Do not use the
generated name alone as the cache key, since several charts may use different
age boundaries.

Prefer the existing prepared column for a matching named band. For an inline
band that has no prepared equivalent, extend the applicable population with
the same SQL expression. Keep the projection local to the operation. Apply
the same band definition to the reporting and history stages when both are
required. Complete cache lookup and planning of compatible logical requests
before performing unnecessary boundary discovery or materialization. Ensure
temporary population state is restored on exceptions and nested operations.

The logical plan, group output names and interval metadata should accompany
resolved results so all consumers can use ordinary grouping fields. Reuse the
existing population and request lifecycle. A common normalization/resolution
path should handle each group input; the individual plots must consume the
grouped result and must not classify raw rows independently.

Key integration points include `QuerySpec`, `ViewResults._plan`,
`ViewResults.resolve` and `_frame`, `engine._query_shape`, `engine.query`,
reference requests, the cached metric augmentation path, and the group metadata
used by figure and table construction. Preserve query shape batching, metric
superset and derived/rolling metric reuse, and the existing combined-query OOM
fallback. Maintain existing ordering behavior for ordinary string groupings.

## 3. Cover the grouping entry points

Use the same grouping contract in all existing public `group_by` entry points,
including standalone engine calls and custom displays using a `QuerySpec`.
Implement progressively and close out this inventory before handover.

| Path | Required behavior |
| --- | --- |
| `QuerySpec`, explicit `DataView`, `TimeSeriesPlot`, `XYPlot` | Shared aggregate shape, normal `.from_view(...)` and output projection, rolling and reference-line parity |
| `BarPlot`, `OneWayPlot`, `engine.one_way` | Preserve the existing x-factor selection, `Other`, shared bars, ranking selectors and original-row reaggregation |
| `HistogramPlot`, `BoxPlot`, `engine.histogram`, `engine.box_summary` | Group by band while retaining the distribution's own x-axis bins/statistics and marginal-box alignment |
| `ScatterPlot`, `LinePlot`, `engine.rows` | Include the band in row projection and grouping, preserve sampling, ordering, hover alignment and duplicate observations |
| `BootstrapSpec`, `BootstrapDisplay`, `engine.bayesian_bootstrap` | Group contributions by the resolved bands before resampling, preserve sampling-unit and scoped-filter rules, use the real band name in draws and diagnostics |
| `ScenarioTable`, `engine.scenario_table` | Use the same edges across scenario and baseline populations and preserve their comparison alignment |
| Plot-backed tables, custom request consumers, reports and exports | Share the display's prepared result, band values, grouping names and metadata |

Use a consistent naming helper for grouping outputs. Existing code frequently
uses `group_by` directly as a sequence of string column names for Polars
selection, legends and SQL. Audit those uses, including `figure_from_data`,
DataView bar-axis inference, ordering mappings and metric group exclusions.
Keep the group definition in requests and use the resolved name for frame
operations. Standalone prepared-frame renderers should accept the resulting
column names without requiring a live engine or new source query.

`group_by` support does not require expanding unrelated column-name APIs (for
example, bootstrap `unit` or `QuerySpec.x`) to take a `BinSpec`. Use a named
column for those inputs under their existing type and semantic restrictions.
Record any entry point that genuinely requires a different result shape in the
handoff and show how it consumes the shared classification.

## Acceptance and benchmarks

### Correctness

- Verify the inline, named and equivalent manual SQL CASE grouping over the
  same fixture. Compare rows, group identities, types, metrics and ordering.
- Verify strings, single specs, mixed lists/tuples, one-shot iterables and empty
  groupings. Test invalid/unbound specs, missing/non-numeric sources, reserved
  and duplicate names, metric/axis collisions, and earlier/later column
  dependencies. Check two different binnings in independent requests and two
  named binnings within the same request.
- Cover equal-width, quantile, explicit and custom-labeled bins, repeated
  boundaries, constant and empty sources, nullable values, both tails settings,
  exact endpoints and non-finite values. A grouped count should reconcile with
  the corresponding ungrouped count, including the null band. Check weighted
  averages and derived ratios against raw-population aggregation.
- Test mixed ordinary/grouped bands with shared/static and scoped filters,
  filter options and Apply, rolling metrics, both average-line modes and
  reference periods. Preserve relevant post-filter stage restrictions.
- Exercise every entry point in the inventory, including ordinary bars where
  selected channels and the `Other` result must stay unchanged by the new
  grouping, and grouped bootstrap using the same seeded configuration as a
  named or SQL CASE band. Compare plots, tables and HTML export values/labels.
- Test changed or replaced source data, changed definitions, explicit refresh,
  and exceptions/OOM within combined requests. Verify stale edges and grouped
  results cannot be reused after invalidation.

### Query counts and performance

Use a reproducible benchmark with at least three compatible time-series
displays requesting quotes, sales and conversion for the same date grain,
age-band definition and effective filters. Record DuckDB source scans for
boundary discovery separately from materialization of analytical results. Use
the existing benchmark infrastructure and report wall time and peak memory.
For an unchanged source, cache sized to hold the requests, and source-stable
automatic binning, target the following counts.

| Scenario | Boundary discovery scans | Main aggregate materializations |
| --- | ---: | ---: |
| Cold first render | 1 for the shared automatic definition | 1 |
| Apply a new filter selection | 0 | 1 |
| Return to the cached selection | 0 | 0 |
| Add a compatible derived/rolling metric available from cached inputs | 0 | 0 |
| Export the rendered selection | 0 | 0 |

Repeat with explicit edges (zero boundary scans throughout), named and inline
grouping mixed in one layout, and a different band definition (separate logical
shape, correct results). On a cold named-column render, count preparation and
boundary discovery in the timing. If multiple consumers use the same resolved
definition, boundary discovery should happen at most once for that definition
and population. Comparable cache entries should still work under eviction and
invalidation. Hidden inline-only displays must not trigger discovery or source
queries. Check the existing benchmark for ordinary dashboard queries for
regressions and report any meaningful overhead.

## Builder handover

Run focused regressions and the full suite. Add the two public authoring
patterns, mixed group inputs, source-stable edges, naming conventions and
`show_tails=False` semantics to `docs/authoring.md`, with the detailed behavior
in `docs/dashboard-engine.md` and `docs/category-ordering.md`. Update the
relevant model/API help used by dashboard authors. Record the implementation,
coverage by entry point, before/after measurements and any justified remaining
limitations in `docs/HANDOFF.md`.

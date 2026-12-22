# DuckNDash classes and usage

Plot implementations are organised under `duckndash/plots/`: `base.py` contains
BasePlot/shared helpers, `aggregate.py` the aggregated XY/time/one-way/bar plots,
`distributions.py` histogram/box, `analytical.py` heatmap/double-lift/ROC, and
`rows.py` scatter/line. The package exports all public plot classes; `dnd.*` and
`from duckndash.plots import ...` remain supported. BaseDisplay stays separate
from Plotly-specific code in duckndash/base.py; its former BasePlot import also
continues to resolve. ROC computation lives in engine.py, not a plotting module.

For the current authoring path and battle-test recipes, start with
[the authoring manual](authoring.md). The column-stage and helper additions below
extend the original API sections. See [rolling semantics and API migration](rolling-metrics.md)
for period-window averages and metric-level missing-value policy.

## Architecture and quick start

The library lives in `duckndash`. DuckDB reads Parquet and performs all data filtering, aggregation, ranking, binning and rolling calculations. Polars is the result container, not a second query backend. Plotly graph_objects builds figures, and Streamlit handles viewer state.

The planned common alias is `import duckndash as dnd`, for example
`dnd.TimeSeriesPlot(...)`. This is an optional convention: `import duckndash` and
`from duckndash import TimeSeriesPlot` remain supported. This guide keeps direct
imports for lighter examples without repeated prefixes.

Run the complete example with `uv run streamlit run main.py`. `main.py` is also a copyable example of configuring a dashboard in ordinary Python.

```python
from duckndash import (
    Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow, NumericWindow,
    Predicate, QuerySpec, BinSpec, DuckDBEngine,
    Filter, FilterGroup, XYPlot, TimeSeriesPlot, OneWayPlot, BarPlot, HistogramPlot, BoxPlot, Dashboard,
)

source = Dataset(
    "data/quotes.parquet",  # a local path, glob, or tuple of paths/globs
)
metrics = (
    Metric("quotes", "SUM(quotes)", alias="Quotes", format=",.0f", null_value=0),
    Metric("income", "SUM(net_income)", alias="Net income", format=",.0f", null_value=0),
    Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)",
           alias="Net income per quote", format=".2f"),
)
```

## Dataset: declare the analytical input

Dataset has no time-column preference. Every temporal plot/query supplies `x`;
overall queries restrict dates with explicit range predicates. See
[explicit axes and migration](explicit-time-axes.md).

Use `Dataset` for one prepared dataset. Pass multiple Parquet files or a glob for partitioned snapshots; files are combined by column name. Preparation SQL can project, derive, join or reshape data before any dashboard filters apply. Its input view is called `source` and its output becomes `prepared`.

```python
source = Dataset(
    paths="data/quotes*.parquet",
    preparation_sql="""
        SELECT *, CASE WHEN age < 30 THEN 'Under 30' ELSE '30+' END AS age_band
        FROM source
    """,
)
print(source.schema())   # column → DuckDB type; opens a short-lived connection
print(source.version())  # resolved file paths, sizes and nanosecond modification times
```

Only local files are supported in v1. Fetch remote snapshots upstream. Preparation SQL may reference other local Parquet files, but automatic version tracking covers only declared `paths`; call Refresh after changing other preparation inputs.

Missing values belong to each metric. A missing temporal bucket starts as NULL,
including absent COUNT buckets. Set null_value=0 explicitly where zero means no
activity; otherwise leave null_value=None. There are no daily completeness tests.

## Metric: author an aggregate once

`Metric(name, formula, alias=None, format=None, null_value=None, scope=None, fill="activity", *, exclude_group_by=())` defines an aggregate SQL expression. Names are stable query keys, aliases are presentation labels and `format` is a Plotly/D3 format string. Metric names should not overlap source x or grouping columns.

```python
Metric("conversion", "SUM(sales) / NULLIF(SUM(quotes), 0)",
       alias="Conversion", format=".1%", null_value=0)
```

For ordinary metric ratios aggregate numerator and denominator before division.
For rolling derived metrics the base period dependencies are averaged independently
before their formula is evaluated. A pure ratio Metric instead averages period
ratios. Replacements apply to completed base period values, not source rows.


Base Metric formulas refer to source columns, not other metric aliases. Use DerivedMetric (below) to combine registered metrics. Repeat aggregate expressions when needed. SQL is trusted developer input: do not accept formulas/preparation SQL from dashboard viewers. Filter values, in contrast, are bound parameters.

## QuerySpec and Predicate: request results without Streamlit

Use `QuerySpec` to describe a query and `Predicate` for active filters or plot-specific constraints.

```python
from datetime import date

query = QuerySpec(
    metrics=("quotes", "nipq"),
    grain="weekly",
    group_by=("product",),
    filters=(Predicate("channel", "in", ("Direct", "Broker")),),
    start=date(2026, 2, 1),
    end=date(2026, 4, 30),
 x="date")
with DuckDBEngine(source, metrics) as engine:
    result = engine.query(query)  # polars.DataFrame
    debug = engine.explain(query)
    print(debug["sql"], debug["parameters"], debug["plan"])
```

`engine.explain(query, analyze=True)` executes the compiled source-backed
query and returns DuckDB's runtime JSON as `plan`, with the same `sql` and
`parameters` keys. It profiles the source path even when `engine.query`
could reuse cached results. On DuckDB 2.0, runtime fields include operator
row counts, timings and query-level row-group counts when DuckDB supplies
them. Some metadata-only plans omit runtime statistics.

- Temporal queries require an explicit nonempty `x`; there is no dataset fallback. For non-time x aggregation, set `x` and leave `grain="overall"`. Overall queries reject start/end; use an explicit date-column range Predicate instead.
- Grains: `second`, `minute`, `hourly`, `daily`, `weekly`, `monthly`, `annually`, `overall`. Weeks start Monday; months and years use calendar boundaries.
- `overall` with no x/grouping returns one aggregate row. With `group_by`, it returns one row per combination.
- Predicates support `eq`, `in`, and inclusive `range` pairs. A `None` value disables a predicate. An empty `in` selection matches nothing. Null categories are not included in automatic filter choices.
- All identifiers are checked against the prepared schema and quoted. Values are bound, including strings containing quotes.
- A plot's static predicates and dashboard filters intersect. Contradictory selections produce empty/undefined results.

## RollingMetric: named calendar and numeric windows

Wrap a normal or derived metric instance, or reference a registered name. The source formula is evaluated over the underlying rows in the window; period ratios are not averaged.

```python
nipq = Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)",
              alias="Net income per quote", format=".2f")
nipq_7dma = RollingMetric(nipq, CalendarWindow(), alias="NIPQ · 7DMA")

metrics = (nipq, nipq_7dma)
# Alternatively: RollingMetric("nipq", CalendarWindow(periods=7))
```

A metric instance is registered automatically with its rolling version. A DerivedMetric instance's named dependencies must also be registered. Identical implicit/explicit sources are reused, conflicting definitions fail, and missing sources fail at engine construction. Generated names are `<source>_<periods><d/w/m/y>` for calendar windows, such as `nipq_7d`; numeric windows use `<source>_range<width>`. Override `name=` for multiple windows with different columns but otherwise identical settings. Display aliases are generated from the resolved source label unless supplied.

RollingMetric inherits source formatting and fill unless overridden. All rolling
metrics use period AVG. NULL inputs are ignored; zero inputs participate; all-NULL
windows remain NULL. Derived sources recursively average base dependencies before
evaluating formulas. Source scopes are preserved; cycles and nested rolling are
rejected. Replacements belong to source metrics and apply before averaging.

### CalendarWindow

```python
CalendarWindow()                         # days, 7 periods
CalendarWindow(grain="weeks")            # 4 periods
CalendarWindow(grain="months")           # 3 periods
CalendarWindow(grain="years")            # 2 periods
CalendarWindow(grain="days", periods=28, column="quote_date")
```

Periods must be positive integers. Windows include the current calendar period plus the preceding N−1 periods, ending at the evaluation date. Seven days at D means D−6 through D; three months at 15 March means 1 January through 15 March. Weeks start Monday. Missing rows never extend a window. Each grouping combination is independent.

The plot's display grain is independent: a seven-day metric stays seven days when displayed weekly. Points are evaluated at display-period end, capped by the reporting endpoint, with period-start x labels. Unlike a raw metric's partial first reporting bucket, a rolling metric may use historical rows before the reporting start—even with a one-period window.

`column` defaults to the plot/query's explicit x column. It must be a date/timestamp. For alternate date definitions:

```python
RollingMetric("quotes", CalendarWindow(column="quote_date"), name="quotes_7d")
RollingMetric("sales", CalendarWindow(grain="months", column="inception_date"), name="inceptions_3m")
```

All date columns may coexist in the dataset; each plot/query explicitly selects its axis. Alternate columns determine window membership, while the plot's x/reporting range determines evaluation dates. Null window dates do not contribute. Shared date filters restrict input rows for all windows. A range filter on the display axis also sets reporting bounds. Explicit QuerySpec start/end set calculation bounds independently. TimeSeriesPlot start/end set the x-axis viewport. Rows before the start can supply rolling history if they pass the filters.

Temporal query results contain observed period/group combinations. Rolling and reference calculations account for missing periods and explicit metric replacements where required. Undefined ratios remain null unless configured otherwise.

### NumericWindow

```python
RollingMetric("nipq", NumericWindow(width=100, column="quoted_premium"), name="nipq_by_premium")
XYPlot("Premium response", x="quoted_premium", y=("nipq", "nipq_by_premium"))
```

A numeric window evaluates rows whose numeric column is in the inclusive interval `[x − width, x]`. Width must be finite and positive. This is a numeric distance, not a row count or cumulative weight. The column defaults to x. Using another numeric column assumes it has comparable meaning/units to the x coordinates. Numeric queries use `grain="overall"` (the default) and observed x values; absent group/x combinations are omitted. Range filters on x set display bounds while allowing earlier x values into windows; other shared filters remain effective. Use range predicates rather than date-style start/end for numeric bounds.

Rolling metrics are supported by ordered XY queries. Calendar windows require a time grain; numeric windows require numeric x and overall grain. One-way plots reject rolling metrics because their binned/top-N category axis has no defined evaluation coordinate.

### Raw metric and 7DMA in one plot

```python
def style_nipq(fig):
    fig.update_traces(mode="lines+markers", selector=dict(name="Net income per quote"))
    fig.update_traces(mode="lines", line_shape="spline", selector=dict(name="NIPQ · 7DMA"))

TimeSeriesPlot(
    name="NIPQ and 7DMA", x="date", y=("nipq", "nipq_7d"),
    grain="daily", customise=style_nipq,
)
```

Each trace has its own legend entry and can be toggled independently. Spline interpolation changes appearance, not calculation. See the runnable example in main.py.

## DuckDBEngine: execution and caching

Use a context manager outside Streamlit. `Dashboard` manages a connection per browser session. Each engine serialises operations with a lock; it does not share mutable connections between viewers.

```python
with DuckDBEngine(source, metrics, cache_entries=64,
                  threads=2, memory_limit="512MB") as engine:
    options = engine.filter_options("product")
    bounds = engine.filter_options("age", "range")
    edges = engine.bin_edges("age", BinSpec(n=10))
    frame = engine.query(QuerySpec(("quotes",)))
    engine.refresh()  # clears metadata/results and recreates source views
```

Options, edges and results use an in-memory LRU cache, limited by entry count (not bytes). Cache keys include definitions and applied query state. File version changes clear caches automatically. Results are cloned on return. Stable options/edges come from the unfiltered prepared source, so filtering does not change bin meaning.

Changing a file without changing its size or modification time requires explicit refresh. Source replacement should be atomic; don't modify an open Parquet file in place. DuckDB may spill to temporary disk according to its execution capabilities. Configure memory and thread limits for your deployment; defaults are per session, not per process.

## Filter and FilterGroup: reusable controls

Filter groups start expanded. Set `expanded=False` on a `FilterGroup` to start it collapsed.

```python
filters = (
    FilterGroup("features", (
        Filter("product", "multiselect", default=("Home", "Motor")),
        Filter("channel", "selectbox"),  # starts unrestricted
        Filter("age", "slider", default=(25, 65)),
    ), title="Product features", apply_button=True),
    FilterGroup("dates", (
        Filter("date", "date_range"),
    ), title="Reporting period"),
)
```

Widgets are `multiselect`, `selectbox`, `slider`, `numeric_range`, `date_range`, `datetime_range`, and `boolean`. `slider` is the draggable range control. `numeric_range` is paired minimum/maximum text inputs; blank endpoints are unrestricted and invalid input prevents the group from committing. Supply `label` to rename a widget and `options` to override categorical choices. Multiselect starts empty; an empty selection is unrestricted. Explicit defaults are supported. A selectbox with no default starts unrestricted; boolean offers All/True/False. Slider and date-range widgets default to source min/max; numeric text ranges also default to source min/max unless author defaults are supplied, and show an available-range hint. An incomplete date selection does not commit its group.

`FilterGroup.render(engine, key=...)` returns applied predicates. Each group has its own Streamlit form and Apply button. Draft changes do not affect queries; submitting one group preserves all others. Set `apply_button=False` for immediate application. Reset filters restores both draft and applied values to the group’s configured defaults or normal initial values. Other groups preserve their selections. Selectbox filters with `required=True` need a valid default for configured options. If source-derived choices provide neither a valid default nor a valid applied selection, dashboard display queries wait for a valid choice. Names and keys must be stable and unique. Changing source data refreshes cached metadata; existing applied selections are retained until changed by the viewer.

## XYPlot and TimeSeriesPlot: shared-x multi-series templates

```python
trend = TimeSeriesPlot(
    "Income and quote volume",
    x="date", y=("income", "quotes"), grain="monthly", group_by=("product",),
    title="Monthly trading measures",
    customise=lambda fig: fig.update_layout(height=450),
)
```

Every metric/group combination becomes a separate trace. The x grain is shared; traces can contain different missing values. All metrics use a shared y axis, so select compatible units or customise the figure. `TimeSeriesPlot` defaults to daily grain; pass the grain as a concrete string, including a widget value. Rolling windows belong to metrics, not plots. `XYPlot` requires an explicit x, uses overall aggregation and accepts no grain or reporting-bound arguments. Use `figure(engine, filters=...)` outside Streamlit or `render(...)` inside it. `customise(fig)` runs after the template builds the figure; mutate the figure in the callback.

## Plot styling with customise

Both wrappers accept `customise(fig)`, called after traces, axes and layout defaults are built. Mutate the Plotly `go.Figure` directly; the callback's return value is ignored. The same callback runs for `figure()`, `figure_from_data()` and Streamlit rendering, including reruns after filter changes.

### Scatter, lines and splines

```python
TimeSeriesPlot(
    name="Weekly conversion",
    x="date",
    y="conversion",
    grain="weekly",
    customise=lambda fig: fig.update_traces(mode="markers"),
)
```

Choose one of these callbacks:

```python
# Points only (scatter).
scatter = lambda fig: fig.update_traces(mode="markers")

# Straight lines, without markers.
lines = lambda fig: fig.update_traces(mode="lines")

# Straight lines with markers (the default).
lines_and_markers = lambda fig: fig.update_traces(mode="lines+markers")

# Smooth spline connections, without markers.
spline = lambda fig: fig.update_traces(mode="lines", line_shape="spline")

# Spline connections with markers; adjust the interpolation smoothing.
spline_and_markers = lambda fig: fig.update_traces(
    mode="lines+markers", line_shape="spline", line_smoothing=0.8,
)
```

Spline interpolation changes the connecting curve, not the metric values or rolling calculations. It can overshoot between points, so use it with care for bounded metrics such as conversion. Missing values remain gaps unless you explicitly change `connectgaps`.

### Style selected traces and layouts

Use a named function for multiple adjustments:

```python
def style_conversion(fig):
    fig.update_traces(
        mode="lines", line_shape="spline", line_width=2,
        selector=dict(type="scatter"),
    )
    fig.update_layout(height=600, hovermode="x unified")

plot = TimeSeriesPlot(
    "Conversion", x="date", y="conversion", grain="weekly",
    customise=style_conversion,
)
```

For an individual ungrouped metric, select its displayed name (the Metric alias, or its name if no alias is set):

```python
def style_one_metric(fig):
    fig.update_traces(
        mode="markers", marker_size=8,
        selector=dict(name="Conversion"),
    )
```

Grouped traces append their grouping values to the metric label. Use `figure.data` to inspect exact names, or a callable selector to match all groups of a metric:

```python
def style_conversion_groups(fig):
    fig.update_traces(
        line_dash="dash",
        selector=lambda trace: trace.type == "scatter" and (
            trace.name == "Conversion" or trace.name.startswith("Conversion · ")
        ),
    )
```

One-way plots include both bars and scatter traces. Select by trace type when applying line/marker options, so background bars stay intact:

```python
def style_one_way(fig):
    fig.update_traces(mode="lines", selector=dict(type="scatter"))
    fig.update_traces(opacity=0.2, selector=dict(type="bar"))

OneWayPlot(
    "Age conversion", x="age", bar="quotes", y="conversion",
    bins=BinSpec(n=10), customise=style_one_way,
)
```

See Plotly's [scatter reference](https://plotly.com/python/reference/scatter/) for modes, line shapes, dash patterns, marker symbols and smoothing options.

## OneWayPlot: bars with line overlays

```python
oneway = OneWayPlot(
    "Product diagnostics", x="product", bar="quotes", y=("nipq",),
    max_categories=20, display_others=True,
)
```

One bar metric uses the left axis. Line metrics share the right axis and should have compatible units.

Category membership is calculated after applied filters using the bar metric by default; display order is now natural unless explicitly configured. See [category ordering, selection, and tails](category-ordering.md). At most `max_categories` ordinary categories are displayed, followed by Other if there are remaining categories. Ties sort by category label. All categories display when below the limit. Other is formed from original rows before metric aggregation.

```python
OneWayPlot("Ordered products", "product", "quotes", ("nipq",),
           levels=("Motor", "Home"), display_others=True)
```

Explicit levels override automatic selection and ordering; unlisted levels become Other. Listed levels absent from the filtered data have no point. `display_others=False` hides the combined bucket without changing the other metrics. `display_others` defaults to True and accepts a boolean. OneWayPlot no longer creates a checkbox. Nulls are labelled Missing; Other and Missing are display labels, and a real category with either name remains distinct internally.

### BinSpec: numeric one-way factors

```python
# Ten equal-width interior bins between p1/p99, plus low/high tails.
BinSpec(n=10)

# Five equal-frequency bins using source quantiles.
BinSpec(mode="quantile", n=5)

# Explicit edges and labels.
BinSpec(mode="explicit", edges=(0, 25, 50, 100),
        labels=("Under 25", "25–49", "50–100"))

age_plot = OneWayPlot("Age diagnostics", "age", "quotes", ("nipq",), bins=BinSpec(n=10))
```

Equal-width `n` counts interior bins; separate tails are additional. Set `lower_quantile` and `upper_quantile` (defaults .01/.99) to define central coverage, including asymmetric limits. `show_tails=False` excludes outside observations. Quantile boundaries collapse duplicates, and constant columns have a point bin. Explicit finite edges produce separate low/high tails rather than Outside bins. Missing values remain separate. See [binning and migration examples](category-ordering.md#explicit-quantiles-and-separate-tails).

## Dashboard: wire it together

```python
Dashboard(
    "Trading dashboard", source, metrics,
    filters=filters,
    plots=(trend, oneway, age_plot),
    engine_options={"memory_limit": "512MB", "threads": 2},
).render()
```

`render()` displays filters in the sidebar, a display-selection multiselect, a Refresh data button, and selected plots. Hidden plots do not execute queries. Engine state is retained across reruns in the browser session. Changing dataset definitions or engine options replaces and closes that session's old engine. Changing resolved metrics updates the existing engine and preserves its connection, metadata and caches. If a development source reload replaces DuckNDash's engine class, the retained engine is closed and recreated to avoid mixing old and new model classes; applied widget settings remain in session state. Ordinary reruns continue to reuse the engine. Streamlit session cleanup ultimately releases the connection; for deterministic lifetime outside the UI, use the engine context manager.

Each dashboard serializes rendering within its browser session. If Streamlit
starts replacement script runners while a long query is still executing,
superseded runners can stop while waiting for the render slot. The current
runner shows a waiting spinner if the render slot is busy, then renders the
latest selection and reuses the existing engine. Independent browser sessions can continue their own analytical work. Apply
and Reset callbacks commit validated selections per filter group before the
analytical render. A replacement rerun therefore retains selections already
applied by another group. When pending Apply and Reset submissions for the
same group are coalesced, the latest action takes precedence. Streamlit can
coalesce submissions that have yet to execute their callbacks.

For hosted analytical dashboards, set Streamlit's `runner.fastReruns` to
`false` so the server coalesces rapid submissions in its existing script
runner. The bundled Docker image sets `STREAMLIT_RUNNER_FAST_RERUNS=false`.
For other deployments, set that environment variable before starting
Streamlit, or add the following to the application's `.streamlit/config.toml`.

```toml
[runner]
fastReruns = false
```

This still permits regular filter and widget reruns. Streamlit waits for the
active runner's next cancellation point before handling the pending request.
The dashboard gate only protects work within `Dashboard.render()`. The startup
setting also serializes a dashboard factory and native widget callbacks, so it
is preferred when serving long analytical queries.

## Validation and production limits

Compatible dashboard requests are batched as an optimisation. If a combined batch
exhausts DuckDB memory while no individual display requests that entire batch,
Dashboard falls back to the original display queries. Failed batch definitions
are remembered in a bounded per-session cache to avoid repeating the failed plan
on every rerun. Errors from individual display queries still surface normally.

The default engine memory limit is a conservative `512MB`, not a percentage of
available RAM. Authors can set `Dashboard(..., engine_options={"memory_limit": "2GB"})`
for a local workload. This is a DuckDB managed-memory budget per session engine,
not a reservation or a bound on total Python/Plotly/cache/process memory. Account
for concurrent sessions when choosing a deployment value.

Run `uv run python -m unittest discover -s tests`. Tests cover calendar windows and missing days, group isolation, history before reporting bounds, ratios and null replacement, category ranking/Other, bins, cache invalidation, Plotly figure construction and Streamlit filters, layout widgets and plot selection.

The engine is an initial local-library implementation, not a distributed query service. Time queries use DuckDB correlated aggregate subqueries that its optimiser may decorrelate; evaluate large numbers of groups, rolling points and metrics on representative data. Caches are per session; total process usage increases with viewers. Memory limits are query-engine settings and do not bound Python/Polars/Plotly or cache memory. No production-scale 1–20 GB performance guarantee is implied by the demo.

No project code imports pandas. Streamlit currently depends on it transitively; removing the direct dependency does not produce a pandas-free environment. The original `pricing.py` is retained separately and is not used by `Dashboard`.

### Reproducible performance smoke check

```sh
uv run python scripts/benchmark.py --rows 1000000
# Approximately 1 GB on the dataset used here:
uv run python scripts/benchmark.py --rows 30000000
```

A local run on 11 November 2026 generated 30 million rows / 1,036,608,246 Parquet bytes. A weekly query with seven groups, two metrics and a 28-day window returned 98 rows in 2.34 seconds; the application-cache repeat took about 0.0001 seconds. Three independent sessions completed in 3.49 seconds total (3.41–3.47 seconds per query). Process peak RSS was approximately 1.79 GB, including generation and concurrent execution.

These are same-process synthetic runs with warm OS file caches, not cold-storage measurements. Projection pushdown means unused payload columns are not scanned. The result-cache repeat measures lookup time rather than DuckDB throughput. Test real column widths, cardinalities, filters, cold storage and full 1–20 GB workloads before production deployment. Docker was not available in the implementation environment, so the container configuration was inspected but not built.

## Scoped filters and DerivedMetric: sales selection with all quotes

Use a named scope when a filter must affect only certain measures. For example, `sold_product` is null for unconverted quotes. A shared row filter on that column would lose those quotes, and retaining null rows alone would still lose quotes converted to other products.

```python
from duckndash import DerivedMetric

metrics = (
    Metric("quotes", "SUM(quote_count)", null_value=0),
    Metric("sales", "COALESCE(SUM(sale_count), 0)", scope="sales"),
    DerivedMetric("conversion", "sales / NULLIF(quotes, 0)",
                  alias="Selected product sales / all quotes", format=".1%"),
)
filters = (
    FilterGroup("reporting", (Filter("date", "date_range"),)),
    FilterGroup("sold_products", (
        Filter("sold_product", scope="sales", label="Sold products"),
    )),
)
```

`Metric.scope` and `Filter.scope` default to `None`, meaning ordinary shared behaviour. Shared filters constrain every metric. A scoped filter constrains only base metrics with exactly the same scope; multiple filters in that scope intersect. A scoped metric with no active matching filter uses all rows permitted by shared filters. Scope names must match a registered base metric scope; misspellings raise an error.

For Home selected, quote counts include Home-converted, other-converted and unconverted quotes. Sales count only Home sales. Date/channel filters still apply to both. An empty widget selection does not restrict sales. Automatic widget options exclude nulls; selecting specific products limits sales to those known products. A programmatic Predicate with an empty tuple still explicitly matches no rows.

`DerivedMetric` accepts scalar SQL expressions of registered metric names, including other derived metrics. It expands dependencies automatically; they need not be separately requested in `QuerySpec.metrics`. Unknown references and cycles raise errors. It inherits the alias, format and null replacement options from `Metric`, but cannot declare its own scope. Its dependencies determine scopes. Aggregate functions, subqueries and window expressions belong in base metrics, not derived metrics.

```python
selected = Predicate("sold_product", "in", ("Home",), scope="sales")
with DuckDBEngine(source, metrics) as engine:
    frame = engine.query(QuerySpec(
        ("quotes", "sales", "conversion"), grain="daily",
        filters=(selected,),
     x="date"))
```

Scopes are implemented as aggregate FILTER predicates with bound values; no source rows are removed by them. Existing FILTER clauses in base formulas are intersected with the scope. Scoped base formulas must be aggregate expressions without subqueries/windows. Derived dependencies expand before rolling and Other aggregation, preserving the correct denominator. Final null replacements on dependencies are not substituted into derived calculations: use COALESCE inside a base formula when zero is part of the metric definition, as in the sales example.

### Aggregates across groups

Use `exclude_group_by=("insurer",)` on a base metric to aggregate over all
insurers in the filtered population while retaining the query's other grouping
columns. The result is repeated across the finer output groups for use in a
`DerivedMetric`. Shared filters and matching metric scopes still apply. An
excluded name has no effect when it is absent from the query grouping.

```python
market_screens = dnd.metrics.CountDistinct(
    "market_screens", "screen_id", exclude_group_by=("insurer",),
)
top_of_screen = dnd.DerivedMetric(
    "top_of_screen", "first_place_screens / NULLIF(market_screens, 0)", format=".1%",
)
```

The [competitor starter](../competitor_dashboard.py) uses this with a stacked
`BarPlot`, fixed screen ranks, and a composite month/site/tier/risk screen ID.
The shared insurer filter changes the market population. The plot legend
controls visibility while keeping the population fixed.

Group exclusions apply to overall queries, categorical bars and one-way plots,
heatmaps, scenarios, calendar and rolling queries, and grouped Bayesian
bootstrap. Row plots and distributions group their source values directly and
have no named metric dependencies to exclude.

- Calendar and numeric rolling queries keep the reporting x-axis and use the
  retained group columns within each bucket or window. Calendar fill follows
  the output group's activity, as for other calendar metrics. Overall
  references apply group exclusions over the reporting interval.
- Rolling metrics keep their existing calculation of averaging base metric
  values over source periods or numeric coordinates. A rolling ratio applies
  its formula to those averaged inputs at their respective groupings.
- In grouped bootstrap, each input aggregate uses its own group population
  and normalization. All populations share the draw weight of each sampling
  unit, including units that contribute to both an insurer and its market.

One-way category ranking follows its bar metric's scope, but categories are drawn from the shared-filter population. Other still combines source rows before calculating each scoped aggregate. Use a universally defined factor such as quote channel for a sales-versus-all-quotes comparison; grouping by sold product itself necessarily separates unconverted quotes into Missing.

The implementation uses sqlglot to compose expressions rather than editing SQL strings. Scope selections participate in result-cache keys. Cache metadata and widget options remain based on the unfiltered prepared source.


## Plot reuse and presentation controls

Use `Filter("product", label="Product line")` for display names. Without a label, underscores are replaced with spaces and the column name is title-cased. Multiselect widgets default to empty/unrestricted, including scoped widgets. This differs from a programmatically constructed empty `in` Predicate, which remains an explicit no-match condition.

Numeric bin labels preserve actual membership: integer factors show labels such as `21-26`, `27-31` and `75+`. Continuous factors use labels such as `21–<26.4` so the text does not imply incorrect rounded boundaries. Explicit author labels take precedence. Plot legends sit beneath the x-axis title with reserved bottom margin.

Plots do not own analysis widgets. Define a named RollingMetric with a CalendarWindow or NumericWindow, and pass concrete values returned by widgets for configurable parameters.

`XYPlot` and `TimeSeriesPlot` construct QuerySpec internally from x, y and aggregation settings; authors do not need to construct one. The engine owns all analytical execution. `Dashboard` resolves visible XY/time-series settings, combines metric requests with identical filters, x, grain, grouping and reporting bounds, and executes one combined request per compatible group. Individual plots reuse projections of cached results. Different grouping dimensions require separate queries even at the same display grain; metrics with different rolling windows can be returned together. Hidden plots are excluded. One-way queries remain separate because their binning/top-N/Other transformations have different semantics.

You can also render already prepared Polars data without executing a query:

```python
query = QuerySpec(("nipq",), x="date", grain="weekly")
plot = TimeSeriesPlot("Prepared results", x="date", y="nipq", grain="weekly")
frame = engine.query(query)
figure = plot.figure_from_data(frame, engine.metrics)
# Streamlit: st.plotly_chart(figure)
```

The plot configuration supplies metric and grouping metadata for this convenience method. The `x` argument can override its x column. Both frame-based plotting and engine-backed plotting use the same figure builder.


### Period-based controls and one-way grouping

```python
RollingMetric("nipq", CalendarWindow(grain="weeks"))  # current week plus preceding three
RollingMetric("nipq", CalendarWindow(grain="months")) # current month plus preceding two
Filter("age", "slider", label="Age")
Filter("premium", "numeric_range", label="Premium")  # paired text inputs
```

Changing display grain does not change a rolling metric's calendar grain or window. QuerySpec and XYPlot no longer accept rolling_days/rolling_periods; migrate those settings to named RollingMetric definitions. Clear resets numeric text endpoints to blank; source min/max remain visible as hints.

RollingMetric always averages period metric values. See
[the full rolling specification](rolling-metrics.md) for calendar, duration and
numeric windows, partial boundaries, derived dependencies and migration. No
aggregation selector, additive flag or dataset missing-date policy remains.

`OneWayPlot` supports additional `group_by` dimensions, like `XYPlot`. Each grouping combination produces its own bar and line traces on a shared category/bin axis. See grouped comparisons below.


## Plot names and direct time-series configuration

Every plot in a Dashboard must have a unique, nonempty `name`, across all plot types, standalone or grouped. Validation runs at construction and again at render time, including plots hidden by the viewer. Duplicate names raise a ValueError naming the duplicates; the demo shows it as a dashboard configuration error. Leading/trailing whitespace does not distinguish names. `title` is an optional display override and does not replace the unique name.

```python
TimeSeriesPlot(
    name="Weekly NIPQ by product",
    x="date",                         # required source column; no dataset default
    y=("nipq", "planned_nipq"),         # registered metric names; a single string also works
    grain="weekly",
    group_by=("product",),
)
```

Other supported query options are `filters`, `start`, and `end`. These are translated into an internal QuerySpec, preserving query batching and cache reuse. `QuerySpec` remains available for direct engine requests; plot wrappers use the x/y API.


## Aligned plot wrapper API

Metric-based plot wrappers use `name`, `x`, `y`, `title`, and `customise`. For XYPlot, TimeSeriesPlot and OneWayPlot, `y` accepts a single registered metric name or a tuple/list of unique metric names. OneWayPlot also requires `bar` and permits empty `y` for a bar-only plot. XYPlot and TimeSeriesPlot require at least one y metric. The wrappers are independent Plotly figure builders, with a small shared internal layout helper.

```python
TimeSeriesPlot("Trend", x="date", y="nipq", grain="weekly")
OneWayPlot("Age profile", x="age", y="nipq", bar="quotes", bins=BinSpec(n=10))
```

For XYPlot, TimeSeriesPlot and OneWayPlot, `figure(engine, filters=...)` prepares data and delegates to `figure_from_data(frame, metrics)`. Here `metrics` is the name-to-Metric mapping exposed by `engine.metrics`. All return a `go.Figure`, and apply `customise` after layout defaults. Each class retains its own data preparation and rendering logic.

```python
plot = OneWayPlot("Product profile", x="product", bar="quotes", y="nipq")
frame = engine.one_way("product", "quotes", ("nipq",))
figure = plot.figure_from_data(frame, engine.metrics)
```

One-way prepared data must contain `category`, `is_other`, and requested metric columns, in display order. Binning, ranking and Other aggregation must already be complete; `figure_from_data` applies requested metric ordering and builds the chart. XY prepared data contains x, grouping columns and requested metrics.

Migration: OneWayPlot's `factor` is now `x`, and `lines` is now `y`; `bar` is unchanged. Filter uses only `label`; its redundant `alias` argument was removed. Metric's `alias` is unchanged. There are no compatibility aliases for the removed keyword names. Existing positional OneWayPlot arguments retain their order: name, x, bar, y.


### Single-item filter collections

`FilterGroup.filters` accepts a single `Filter`, a list, or a tuple. `Dashboard.filters` likewise accepts a single `FilterGroup` or an iterable of groups. Both are normalised to tuples internally; invalid element types produce an explicit error at construction.

```python
FilterGroup("Products", Filter("product"))
FilterGroup("Products", [Filter("product")])
FilterGroup("Products", (Filter("product"),))
```

In Python, `(item)` is just `item`; a one-item tuple needs the trailing comma `(item,)`. The single-object forms above are supported explicitly, so either spelling works here.


## Grouped one-way comparisons

Use `group_by` to compare pricing models, species, lines or rating versions. Supply a column name or a tuple/list of columns; multiple columns create one set of traces per distinct combination. Include the grouping columns in the prepared dataset.

```python
# Register conversion = SUM(sales) / NULLIF(SUM(quotes), 0).
OneWayPlot(
    name="Conversion by age and species",
    x="age",
    bar="quotes",
    y="conversion",
    bins=BinSpec(n=10),
    group_by=("species",),
)

# Register expected_loss_ratio from aggregate expected losses and premium.
OneWayPlot(
    name="Expected loss ratio by product and rating version",
    x="product",
    bar="quotes",
    y="expected_loss_ratio",
    group_by=("rating_version",),
)
```

- Bins are shared across groups and still calculated from the unfiltered source, so the same age band has the same meaning for every model.
- Categorical top-N selection/order use the bar metric pooled across groups after shared filters. Every group uses the same selected levels; explicit levels/order still override this.
- DuckDB aggregates separately for each x category/bin and grouping combination. Each group's Other combines its own remaining source rows before calculating ratios. Scoped filters and derived metrics keep their existing semantics within each group.
- Bars are grouped side by side on the left axis; lines use the right axis. Groups have matching bar/line colours and group names in the legend. When multiple line metrics are requested, dash styles distinguish them.
- Groups with no rows for a displayed category have an absent bar and a line gap, rather than a fabricated zero. Null grouping values form a separate group labelled Missing. Category identities remain distinct even if a real category is named Other or Missing.
- Grouping does not deduplicate source rows. If two rating versions repeat the same quote, the bar shows each version's own quote population; pooled ranking includes both versions' rows.

`engine.one_way(..., group_by=("rating_version",))` returns the group columns alongside `category`, `is_other` and metrics. The same columns must be present when calling a grouped plot's `figure_from_data(frame, engine.metrics)`. Ungrouped plots keep their existing behaviour.


### Shared background bars

Set `shared_bars=True` to show a single overall background bar series while splitting the line metrics by group. The default remains False (one bar series per group).

```python
OneWayPlot(
    name="AB conversion by age",
    x="age",
    bar="quotes",
    y="conversion",
    bins=BinSpec(n=10),
    group_by=("rating_version",),
    shared_bars=True,
)
```

The shared series is labelled `Quotes · Overall` (using the bar metric's alias) and drawn in neutral grey. Grouped lines keep their group colours. Bars aggregate the underlying data without the grouping dimensions, within all applied shared filters and the bar metric's own scope. They do not sum already calculated group metrics, so ratios and Other remain correct. Bins, top-N selection, ordering and Other visibility are identical between bar and line queries. With no grouping dimensions, this option has no effect.

This uses separate cached grouped and overall queries. Overall means the current filtered source population, not necessarily distinct quotes: repeated quote records across model versions are not automatically deduplicated.

For prepared data, provide both frames explicitly, using identical filters/bin/category settings:

```python
plot = OneWayPlot("Shared", x="product", bar="quotes", y="conversion",
                  group_by="rating_version", shared_bars=True)
grouped = engine.one_way("product", "quotes", ("conversion",), group_by="rating_version")
overall = engine.one_way("product", "quotes")
figure = plot.figure_from_data(grouped, engine.metrics, bar_frame=overall)
```

A grouped shared-bar figure requires an ungrouped `bar_frame`, with one row per category, to avoid silently summing group ratios. `figure(engine)` supplies it automatically.


## Native layout callables and report options

`Dashboard(layout=...)` accepts displays, `PlotGroup`, `Markdown`, `Row`
and zero-argument callables. A `Row` accepts displays, Markdown and callables
as children. A callable may draw one or more widgets and return a concrete
display or PlotGroup. Any other return value leaves a widget-only slot.
`Dashboard.plots` and `PlotGroup.plots` continue to take concrete displays
(the dashboard's `plots` argument also accepts groups).

Dashboard rendering resolves callables once, in layout order and within their
containers or columns, before planning analytical requests. Returned displays
render beneath the widgets. Rows containing callables keep their authored columns.
Static rows repack when the viewer hides displays. The Displays selector lists
the concrete displays available on that rerun. A viewer's explicit selection
survives temporary absence. All resolved display and group names must be unique
within their respective categories.

`Dashboard(report_exclude=...)` accepts a display name, an iterable of names
or a zero-argument callable returning either. An excluded display stays on the
dashboard and participates in its shared query plan. `Dashboard(report_settings=...)`
accepts a mapping of report labels to values or a zero-argument callable returning
that mapping. Individual values may also be zero-argument callables. Use distinct
labels for settings with the same widget caption, such as `"Trend / Period"`
and `"Comparison / Period"`. These options resolve after the layout widgets
run, so they can read their current values. Report generation reuses the resolved
layout and prepared results. Changes to resolved settings, inclusion, selection
or display definitions invalidate an earlier download. When calling
`duckndash.reports.snapshot()` directly, pass a resolved layout containing
concrete items. Streamlit layout callables run during dashboard rendering.

### Migrating analysis settings

Replace `Control` variables with native widget return values. Replace a
`ControlGroup` inside `layout` with a function that creates the widgets and
returns the configured display or group. For `Dashboard.controls`, move the
widgets to a layout callable or put them in the dashboard factory if the
settings determine the metric registry. Use `st.form` and
`st.form_submit_button("Apply settings")` to submit related settings together.
Use `report_settings` to explicitly include named values in exports.
DuckNDash Filters still have their own Apply and Reset buttons.

Construct windows and metrics with concrete values. Give a configurable
rolling metric a stable name so plots can reference it across changes. The
dashboard updates the registry with `engine.set_metrics(metrics)` and reuses
the session connection. Returning to a previous definition can reuse cached
results until eviction or refresh.

See the [native layout recipes](authoring.md#native-streamlit-layout-recipes)
for a toggle, export options, and an Apply form.

## PlotGroup: ordered Streamlit grids

`PlotGroup(name, plots, max_columns=2, title=None)` arranges plot objects using
Streamlit columns. Supply the group in `Dashboard.plots`, alongside other groups
or standalone plots. A single PlotGroup is also accepted directly as the dashboard's
`plots` argument. Within a group, `plots` accepts a single plot, list or tuple.
Supported members are XYPlot, TimeSeriesPlot, OneWayPlot, BarPlot, HistogramPlot,
BoxPlot, HeatmapPlot, DoubleLiftPlot, DataTable, ScenarioTable and KPICard; nested groups are not supported. `max_columns` must be a positive integer.

```python
from duckndash import PlotGroup

Dashboard(
    "Trading", source, metrics,
    plots=(
        PlotGroup("Trends", (
            TimeSeriesPlot("Quote trend", y="quotes", x="date"),
            TimeSeriesPlot("NIPQ trend", y="nipq", x="date"),
        ), max_columns=2),
        OneWayPlot("Product overview", x="product", bar="quotes", y="nipq"),
        PlotGroup("Factors", (
            OneWayPlot("Age", x="age", bar="quotes", bins=BinSpec(n=10)),
            OneWayPlot("Channel", x="channel", bar="quotes"),
            XYPlot("Quotes by premium", x="quoted_premium", y="quotes"),
        ), max_columns=2, title="Factor diagnostics"),
    ),
).render()
```

The group heading uses `title` if supplied, otherwise `name`. Layout follows the
author's order across groups and standalone plots, and within each group. The
sidebar Displays selector lists individual plot names, not group names; its selection
order does not reorder the dashboard.

Only selected plots occupy cells. The group packs them into rows of at most
`max_columns`, creating exactly as many equal-width columns as that row needs.
For a maximum of three, five visible plots form rows of three and two; four form
rows of three and one. A single remaining plot takes the full width. No empty
placeholder cells remain. Hiding all members removes the group's heading and rows.

Plot names must be unique across the entire dashboard, including grouped,
standalone and hidden plots. Group names must be unique among groups. Existing
plot keys remain based on the dashboard/plot name, so moving a visible plot to a
new cell does not change its widget identity. Compatible XY/time-series queries
still batch across group boundaries, and hidden plots do not query. The grid does
not combine Plotly figures or change analytical calculations.

Layout validation covers actual Streamlit column counts and equal widths,
incomplete rows, visibility changes, author ordering, mixed plot types, stable
widget keys, global names and query batching.


## BarPlot: metric bars without line overlays

```python
BarPlot("Quote volume", x="age", y="quotes", bins=BinSpec(n=10),
        group_by="product", stacked=False)
BarPlot("Product conversion", x="product", y="conversion",
        levels=("Home", "Motor"), show_other=True)
```

BarPlot requires one registered metric name as y. It reuses `engine.one_way()`
with no line metrics, preserving shared/scoped predicates, derived calculations,
pooled category ranking, top-N (default 20), Other/Missing identities, stable bins
and sparse-group gaps. Without bins it aggregates distinct x values. `levels`,
`max_categories` and `show_other` follow one-way aggregation semantics; OneWayPlot names its visibility setting `display_others`.

Grouped bars are side by side by default. `stacked=True` uses Plotly relative
stacking, with negative values below zero. Authors decide whether stacking a
metric is meaningful; ratios are not transformed into percentages. There is one
y axis with metric labels/formatting and no plot-owned controls.

`figure_from_data(frame, metrics)` consumes `engine.one_way(x, y, ...)` output:
category, is_other, group columns and the requested metric, already in display
order. Real categories named Other or Missing retain separate internal identities
from synthetic buckets.

## HistogramPlot: numeric source-row distributions

```python
HistogramPlot("Age", x="age", bins=BinSpec(n=10), group_by="product")
HistogramPlot("Age density", x="age",
              bins=BinSpec("explicit", edges=(20, 30, 50, 80)),
              group_by=("product", "channel"), stacked=True,
              normalization="probability_density", marginal="box")
```

Each finite numeric source value contributes one observation after shared and
static plot filters. Null/non-finite x values are excluded; null grouping values
remain a group. This counts rows, not the quotes metric or any other weight.
Histogram/box queries reject scoped predicates because no metric scope exists.

The default `bins=BinSpec(n=10)` uses existing source-derived boundaries, shared
across groups and stable under filtering. Automatic infinite tails are replaced
by finite source minima/maxima; zero-width boundaries are collapsed. A constant
source gets one width-1 bin centred on its value. Rare tails are retained even
when the central 98% collapses to one value. Quantile bins are also supported.
Explicit bins must have finite boundaries and positive finite widths at float
precision, and exclude observations outside the declared range. Explicit bins
remain explicit even on constant data. Boundary labels are numeric, not BinSpec
category labels.

Intervals are left-closed/right-open, except the final upper endpoint is included.
Every displayed bin appears for each group with in-range observations, with zero
counts for empty cells. Groups with no in-range finite observations are omitted.
No categorical top-N or Other transformation is applied.

`normalization="count"` displays counts. `"probability_density"` displays
`count / (group_count * bin_width)`, where group_count counts observations inside
the displayed bins. Each group's area integrates to one, even with unequal bin
widths. Stacking does not change these denominators and is not pooled density.
Groups overlay at opacity 0.5 by default; `stacked=True` stacks them at opacity 1.
Plots use go.Bar with actual numeric bin centres/widths, not native histogram
traces. Hover reports interval endpoints/counts and density when selected.

```python
frame = engine.histogram("age", bins=BinSpec(n=10), group_by="product")
plot = HistogramPlot("Prepared ages", x="age", group_by="product")
figure = plot.figure_from_data(frame)
```

Engine frames contain group columns, `bin_index`, `bin_left`, `bin_right`, `count`.
Prepared frames must already be binned and counted; the wrapper only presents
those summaries and normalizes their counts when requested.

### Box margins

`marginal="box"` adds compact horizontal summaries above the histogram on linked
numeric x axes. Group colours match, with one legend entry per group and linked
histogram/box toggling. Box calculations include **all eligible filtered source
values**, including values outside explicit histogram edges. The shared axis
covers the histogram intervals and displayed box summaries. A group excluded from
all displayed histogram bins may therefore still have a box and legend entry.

```python
bins = BinSpec("explicit", edges=(20, 30, 50, 80))
frame = engine.histogram("age", bins=bins, group_by="product")
boxes = engine.box_summary("age", group_by="product")
plot = HistogramPlot("Prepared ages", x="age", bins=bins,
                     group_by="product", marginal="box")
figure = plot.figure_from_data(frame, box_frame=boxes)
```

Supply both frames with identical population filters/grouping. With margins,
`figure_from_data` requires the separate box_frame rather than reconstructing
statistics from bins.

## BoxPlot: precomputed horizontal summaries

```python
BoxPlot("Age by product", x="age", group_by="product")
frame = engine.box_summary("age", group_by="product")
figure = BoxPlot("Prepared ages", x="age", group_by="product").figure_from_data(frame)
```

DuckDB computes continuous quartiles at 0.25, 0.5 and 0.75. Whiskers are the actual
minimum/maximum observations within the inclusive interval
`[Q1 - 1.5*IQR, Q3 + 1.5*IQR]`, not the interval endpoints. Singleton/constant
populations have coincident quartiles and whiskers. Empty groups are omitted.
Returned columns are group columns, `count`, `q1`, `median`, `q3`, `lower_fence`,
`upper_fence`; despite their names, the fence fields contain observed whisker
endpoints. go.Box receives precomputed statistics without sample/outlier points.

### Shared wrapper and cache behaviour

BarPlot, HistogramPlot and BoxPlot are independent wrappers; none constructs or
renders through another. They accept string or collection group_by, filters,
title and customise, return go.Figure from figure/figure_from_data, and render via
Streamlit. customise runs after the complete figure, including margins, is built.
Histogram/box figure_from_data also accept an optional metrics mapping for API
convenience; their calculations do not depend on registered metrics.

All wrappers work in Dashboard and PlotGroup, keep globally unique names and
skip analytical queries when hidden. Existing XY/time-series batching is unchanged.
Histogram and box frames use the bounded session cache with column, filters,
grouping and bin settings as applicable. Their keys are independent of metric
registry changes. Dataset version changes or Refresh invalidate cached summaries.
No KDE, violin, sampling, raw observations or individual outlier points are sent
to the browser.

### Distribution performance smoke check

The million-row benchmark also verifies histogram/box observation counts, cache
reuse and bounded result sizes. With seven groups and ten interior bins plus
tails, the 12 November 2026 run returned 84 histogram rows and seven box summaries.
Histogram and box queries took about 0.071 s and 0.032 s; the combined histogram
with box margins serialized to about 22 KB. Payload grows with bins/groups rather
than source-row count. These are local synthetic, warm-cache measurements, not
production capacity guarantees.

## Analytical displays and plot data

All plot wrappers now expose `data(engine, filters=...)`, returning their primary
analytical Polars frame without constructing a figure. `figure()` reuses that
path. Dashboard filters intersect plot/static filters. Display and metric definitions carry concrete settings before queries run.

`Dashboard.plots` and `PlotGroup` now also accept HeatmapPlot, DoubleLiftPlot,
DataTable, ScenarioTable and KPICard. The sidebar selector is labelled **Displays**;
existing keys and globally unique display names are preserved. Hidden displays do
not query. Compatible independent DataTables and KPI cards share QuerySpec batches
with XY/time-series plots. Tables derived from plots reuse their analytical caches;
their source plots need not be in the dashboard or visible.

### HeatmapPlot

```python
HeatmapPlot("Conversion by age and premium", x="age", y="premium", z="conversion",
            x_bins=BinSpec(n=10), y_bins=BinSpec(n=10), hover_metrics=("quotes",))
HeatmapPlot("NIPQ by age and channel", x="age", y="channel", z="nipq",
            x_bins=BinSpec(n=5), rank_by="quotes", hover_metrics=("quotes",))
```

The two factors must be distinct source columns. z and optional hover_metrics are
registered metrics. Both factors are mapped before DuckDB aggregates original
rows, retaining scopes, correctly recalculated ratios and derived expressions.
Absent cells are null gaps, including when metrics explicitly use
zero for an observed empty total. There is no grouping/faceting or automatic
exposure threshold in this version.

Each axis supports bins or explicit `x_levels` / `y_levels`. Automatic categorical
selection requires an explicit registered `rank_by`. Each axis is ranked
independently over the shared-filter population, using that metric and its scopes.
Defaults are `max_categories=20`, `show_other=True`. Explicit levels bypass ranking
for that axis. Source-stable numeric bins use the existing one-way factor rules,
including Missing and separate numeric tails. Bins take precedence over levels.
Real labels named Other or Missing retain distinct identities from synthetic
buckets. Entirely absent axis categories/bins are omitted, matching one-way plots;
absent combinations of displayed axes remain null.

`engine.heatmap(x, y, z, ...)` and `plot.data(...)` return occupied cells with
`x_order`, `y_order`, `x_category`, `y_category`, `x_is_other`, `y_is_other` and the
requested metric columns. `figure_from_data(frame, metrics)` preserves identities
and order and adds hover context/metric formatting. Heatmap cache keys include
resolved metric definitions, axis settings and filters.

### DataTable

```python
DataTable("Weekly trading", query=QuerySpec(
    ("quotes", "nipq"), grain="weekly", group_by=("product",),
 x="date"))
DataTable.from_plot("Rolling values", rolling_trend)
```

A table requires exactly one concrete QuerySpec or a source plot definition.
`data()` independently executes its query or calls the source plot's `data()`;
`render()` uses Streamlit dataframe facilities with Arrow input. Numeric values
stay numeric. Metric aliases and common fixed-point, scientific, integer and
percentage formats are translated into native column configuration; uncommon
D3-only formats fall back to native display (SI formats use compact notation).

Plot-derived tables use the current settings and applied filters and the source definition,
without rendering the source or calling its styling callback. They display only
the primary frame: grouped one-way data excludes pooled shared bars; histogram
data contains counts rather than presentation density and excludes box margins;
double-lift data contains buckets rather than diagnostics. Plot-derived tables also use their source plot’s `display_others` setting.

### ScenarioTable

```python
ScenarioTable("Models versus base", scenario_column="rating_version", base="current",
              metrics=("quotes", "nipq"), group_by=("product",))
```

Registered metrics are aggregated by scenario and optional grouping dimensions,
then aligned to the named base using null-safe dimension matching. Ratios are
recalculated from each population's totals. `data()` returns a long numeric table:
group columns, `scenario`, `metric`, `scenario_value`, `base_value`,
`absolute_difference` and `relative_difference`. The relative difference is
`(scenario-base)/base`, including the sign of a negative base. Zero bases yield
null relative differences; absent matching bases retain scenario rows with null
comparisons. Base-versus-itself rows are omitted, and null scenario values remain
valid scenarios (a null base can also be selected explicitly).

Rendering uses one section per metric to honour different numeric units/formats
without converting the numeric columns to strings. There is no automatic
population pairing, deduplication, significance test, totals row or selector.
Dashboard and static filters apply before grouped aggregation. Scenario caches
include resolved metric definitions and reuse grouped query results.

### KPICard

```python
KPICard("Total quotes", metric="quotes")
KPICard("NIPQ", metric="nipq", title="Net income per quote")
```

Each card requests one overall metric under dashboard/static filters, including
metric scopes. The label uses the resolved metric alias unless title overrides
it. Common Python-compatible numeric metric formats are honoured; unsupported
D3-only formats fall back to the value's native string. Null is an em dash. Cards
use Streamlit metrics and work in PlotGroup, without deltas, baselines or trends.
`data()` returns the one-row analytical frame.

### DoubleLiftPlot

```python
DoubleLiftPlot("Candidate versus current", actual="observed_rate",
               base_prediction="current_prediction",
               candidate_prediction="candidate_prediction",
               exposure="exposure", ranking="ratio", buckets=10)
```

Actual and predictions must be paired numeric per-unit source columns on each
row. Exposure is optional (default weight 1). Output is exposure-weighted actual,
base and candidate means in the original units, with no automatic calibration,
normalisation, deduplication or model pairing. Prepare paired columns upstream.

`ranking="ratio"` sorts ascending by candidate/base and requires base > 0 and
candidate >= 0. `ranking="difference"` sorts ascending by candidate-base and
permits negative predictions; no shifting is applied. Rows with null/non-finite
inputs, non-positive weights or undefined/non-finite scores are excluded. Shared
and static filters apply first; scoped predicates are rejected.

Each distinct score forms an indivisible exposure block. The block's cumulative
exposure midpoint determines its 1-based bucket, so ties are never split and
buckets may be empty or imperfectly balanced. Only occupied buckets are returned,
in bucket order, with `bucket`, `score_min`, `score_max`, `row_count`, `exposure`,
`actual`, `base_prediction` and `candidate_prediction`. Muted grey bars show bucket exposure on the left axis (row counts when no
exposure column is supplied). Three line traces on the right axis show means,
with score/count/exposure context in hover. customise runs after the whole
figure is built. No confidence intervals or extra grouping are added.

`engine.double_lift(...)` returns DoubleLiftResult with `buckets` (Polars frame)
and `diagnostics` (dictionary). `plot.data()` returns buckets;
`plot.diagnostics()` returns diagnostics. `figure_from_data(frame, metrics=None,
diagnostics=None)` accepts already aggregated data, and figure metadata stores
provided diagnostics. Streamlit rendering also shows a diagnostic caption.

Diagnostics include total/eligible/excluded row counts, eligible exposure,
`total_known_exposure`, `excluded_known_exposure`, `unknown_exposure_rows` and
`non_positive_exposure_rows`. Known exposure totals include all finite weights,
including zero/negative excluded weights; unknown/non-finite weights are counted
separately and never folded into an exposure total. Row and exposure totals refer
to the population after shared/static filtering. Empty populations retain zero
counts/exposure diagnostics and empty traces.

Double-lift caches depend on source columns, filters, ranking and bucket count,
not metric definitions. Dataset refresh/version changes invalidate all analytical
caches. Cached results are copied on return, including diagnostics.

### Analytical display benchmark

The million-row smoke benchmark checks heatmap exposure totals and cell bounds,
double-lift eligible row/exposure conservation, weighted-mean equivalence to direct
DuckDB totals, cache reuse and aggregate-only figure payloads. A local 12 November
2026 run produced 84 heatmap cells (about 13 KB) and ten double-lift buckets (about
11 KB), taking approximately 0.045 s and 0.040 s respectively. These synthetic,
warm-cache runs do not establish production capacity.

Time-series annotations and other existing-plot enhancements remain the next
separately specified wave. More convincing synthetic datasets and battle testing
across data shapes/objectives follow that wave; neither is implemented here.


### One-way Other visibility control

The former `other_control` widget toggle and `show_other` plot setting have been
replaced by `display_others=True`. It controls whether the synthetic Other bucket
is included, and never creates plot-owned widgets. To expose it to viewers:

```python
others = st.checkbox("Display others", value=True)
plot = OneWayPlot("Products", x="product", bar="quotes", y="nipq",
                  display_others=others)
```

The demo shares this widget value across both one-way plots.
Changes take effect on Apply settings. Grouped lines, shared bars and plot-derived
tables use the same applied setting. Engine.one_way, BarPlot and HeatmapPlot keep
their existing `show_other` argument; only the OneWayPlot API changes.

## Time-series annotations, references and intraday data

This enhancement adds timestamp-aware processing without changing calendar or
numeric window definitions. Authors prepare timezone-free business timestamps
upstream; no timezone conversion, automatic sampling or point limits are applied.

### Date and datetime annotations

```python
from duckndash import DateAnnotation, DatetimeAnnotation

TimeSeriesPlot("Trading changes", x="event_time", y="conversion", grain="hourly",
    annotations=(DateAnnotation("2026-11-13", "Rating update"),
                 DatetimeAnnotation("2026-11-13 14:30:00.250", "Deployment")))
```

The immutable DateAnnotation accepts Python date or strictly yyyy-mm-dd strings,
rejecting datetime values and timestamp strings. DatetimeAnnotation accepts naive
Python datetime or ISO timestamps with a space/T separator and required time;
timezones are rejected and Python-supported fractional seconds are retained.
A single annotation or an iterable of annotation objects is accepted. Both `annotations` and
`reference_periods` also accept mappings with date or timezone-free
datetime keys and label values. Mapping entries use default marker styling.
Reference starts can also be supplied as annotation objects. Their marker
styles apply only when those objects are passed to `annotations`.

Reference starts are sorted and define exact half-open intervals
`[start, stop)`. A date means midnight, and the reporting intervals
before the first start and after the last are included. Starts must align
with the chart grain and the source grain of rolling means. For example,
14:30 is valid on a minute chart. Duplicate starts are rejected, including
a date and a datetime at midnight on the same day. Labels may repeat.

Date markers sit at midnight; datetime markers keep their timestamps across all
grains. Entries sharing a coordinate (including date plus midnight datetime) form
one neutral dashed vertical line. Labels with the same placement and styling
are joined in author order. Markers outside effective reporting bounds are omitted and do not expand
the axis. There are no shaded periods or point callouts. customise runs last.

### Aggregate reference lines

```python
TimeSeriesPlot("Weekly volume", y="quotes", grain="weekly", average_lines="mean", x="date")
TimeSeriesPlot("Conversion", y="conversion", grain="weekly", average_lines="period", x="date")
TimeSeriesPlot("Mixed", y=("quotes", "conversion"), grain="monthly",
               average_lines={"quotes": "mean", "conversion": "period"}, x="date")
```

`average_lines=False` disables references and `True` is shorthand for
`"period"`. A mapping enables only its listed y metrics. The same setting
can be set by a native Streamlit widget. Replace the old `"overall"` spelling
with `"period"` for a reporting-period calculation on a derived metric or
`"mean"` for an average of source periods.

- `"mean"` averages final source-period values at the display grain,
  including zero and other non-null fill values. Undefined ratios are
  skipped.
- `"period"` uses the same mean for base metrics. For a
  `DerivedMetric`, it evaluates the declaration over the reporting
  observations under the same filters, groups, scopes and reference
  segments. An authored ratio of sales to quotes gives total sales
  divided by total quotes. Additive derived metrics such as
  `gross_sales - refunds` can use `"mean"` for a daily average.

The declaration determines the calculation. The starter's
`planned_nipq` is a derived ratio of planned income to quotes. A ratio
written as a plain `Metric` averages its period values in both modes.
Rolling references in either mode unwrap the source before selecting the
calculation. Rolling means average the unwindowed source at its reference
grain. A derived source in period mode is evaluated across the reporting
period. Derived expressions recursively unwrap rolling dependencies.
The hover text describes the effective calculation.
Viewport bounds change the visible geometry and leave the reference
calculation intact.

Each metric/group has its own reference. Endpoints remain the first/last non-null
primary-series points, including legitimate filled values and valid rolling tails.
Null references and all-null series are omitted. Singletons get only a label.
The value and translucent rounded card are anchored at the **visible left
endpoint** and face into the plot. The line, text and card share the primary
series' legend toggle. A single primary trace stays legend-free by default.
Customisation runs last. Label positions do not account for other labels.

`engine.time_series_averages(spec, modes="period")` returns one row per group with
requested reference metric columns. Modes accepts mean, period, True/False or
an explicit metric-to-mode mapping. Mapping frames contain only selected metrics;
an empty mapping returns an empty group-schema frame. The active metric registry
is never changed. Mean cache keys include display grain, reporting population,
scopes and resolved definitions. Derived period results can be reused across
grains for identical populations. Primary-query batching is unchanged.

Prepared `figure_from_data(..., average_frame=...)` still requires the auxiliary
reference frame whenever references are enabled. Supply it using the engine
with the same modes and reporting population.
For annotation figures pass `reporting_bounds=engine.time_series_bounds(spec)`
for exact inclusive nanosecond bounds. Date/datetime bound pairs are also accepted;
without bounds, rendering uses query bounds or the primary frame's extent.
Primary data()/plot-derived tables continue to exclude reference/presentation data.

### Temporal fill policy

Metric and DerivedMetric add `fill="activity" | "all"`, defaulting to **activity**.
RollingMetric adds `fill=None`, inheriting its source unless overridden. General
and model metric helpers accept the same fill keyword. The dashboard can update fill settings without replacing the session connection.

```python
quotes = dnd.metrics.Count("quotes")  # activity is implicit
legacy = dnd.metrics.Sum("legacy", "quotes", fill="all")
ratio = dnd.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)", null_value=0)
rolling = dnd.RollingMetric("quotes", dnd.CalendarWindow(grain="weeks", periods=7),
                            name="quotes_rolling")  # inherits source fill
```

Activity spans the first through last observed **display bucket per group** after
shared dashboard/static filters and reporting bounds. It is independent of metric
scopes and values: a genuine zero observation establishes activity. A group with
no reporting observations has no span. Source rows/expressions are not completed
or filled; the policy applies to final results.

With activity, explicit null_value replacements apply only inside the shared
span. With all, replacements apply across the required temporal grid. There are
no implicit zeros. Rolling sources use these completed period values as AVG
inputs; rolling outputs are masked outside activity unless fill="all". Source
history remains available before reporting bounds. There is no Dataset.missing_dates
setting or per-day coverage check. Non-temporal explicit replacements remain.

### Intraday grains and bounds

QuerySpec and TimeSeriesPlot now accept **second**, **minute**, **hourly**, daily,
weekly, monthly and annually. Intraday x must be a timezone-free timestamp;
calendar grains also accept dates. Points are chronological bucket starts and
never pool the same time of day across different days. Pass any supported grain as a concrete string.

Primary buckets do not overlap: start is included, next start excluded, except
that the inclusive reporting endpoint is honoured exactly. A date bound covers
the entire corresponding day; a datetime bound is an inclusive exact instant.
Bounds are normalised before intersections, so mixed date/datetime filters work.
Exact instants also apply at daily/coarser grains. Empty intraday buckets are
omitted from query results. Rolling and reference calculations can still account
for those periods using the metric’s fill policy. Partial periods use the
observations admitted by the reporting bounds.

The engine compares integer nanosecond timestamps, evaluates rolling metrics at
one nanosecond before the next bucket boundary (capped by reporting end), and
explicitly floors before DuckDB calendar operations to prevent precision rounding
into the next bucket. Native TIMESTAMP_NS observations at boundaries are therefore
not lost or double counted. Python datetime inputs/annotations support microsecond
precision; source timestamps can retain nanosecond precision inside the engine.
Plotly's browser timestamp rendering may have lower precision than the engine.

Second-level calculations can span **86,400 buckets per day per group**. Use a
date predicate or an explicit QuerySpec calculation range to limit that work.
A TimeSeriesPlot viewport limits what is visible. There is no automatic
point-count limit.

### DurationWindow

```python
from duckndash import DurationWindow

failure_total = RollingMetric(failures, DurationWindow(minutes=5), name="failures_5min")
period = st.number_input("Duration (seconds)", min_value=1, value=30)
smoothed = RollingMetric("conversion", DurationWindow(seconds=period), name="smoothed")
```

Exactly one of seconds/minutes/hours is required, with a positive integer, plus an optional column. Generated names use suffixes
such as 5s, 5min and 5h. Name configurable metrics explicitly so plots can
reference them after a window change. Source metadata,
scopes, dependencies and final null replacements follow existing rolling rules.
Nested rolling remains unsupported.

The elapsed interval is **(endpoint-duration, endpoint]**, independent of display
grain. History before reporting start is preserved. Default column is x; alternate
timestamp columns retain existing cohort-filter semantics. CalendarWindow still
means current calendar period plus preceding N-1 periods; NumericWindow is unchanged.
Window sums remain totals, so authors explicitly define rates where appropriate.

Under unknown, duration completeness requires at least one observation in every
bucket of the duration's declared unit intersecting the interval. Endpoint instants
can cause an interval to touch an extra unit bucket. This is bucket coverage, not
proof of continuous ingestion. Calendar windows retain calendar-day coverage.

### Datetime filters

```python
FilterGroup("intraday", Filter("event_time", widget="datetime_range"))
```

The datetime_range widget is paired timezone-free ISO text inputs with source-bound
defaults/hints. Blank endpoints are unrestricted. Invalid, timezone-aware or
reversed values prevent that group's application, preserving other groups.
Clear blanks both inputs and clears the group's applied state. For TIMESTAMP_NS
sources, default bounds round outward to Python microseconds so boundary rows are
not dropped. The existing date_range widget remains a whole-day timestamp selector.
No timezone conversion is performed by either widget.

### Validation and benchmark

The full suite now contains 100 tests, covering timestamp/annotation contracts,
midnight and subsecond boundaries, mixed bounds, duration membership/coverage,
reference populations/legend links, datetime Apply/Clear and prior behaviour.
The million-row benchmark adds two minutes of timestamp traffic, verifies 120
second-level points, conserved primary totals, five-second window membership
against direct SQL, reference ratios and grain-independent cache reuse. A local
14 November 2026 run took about 0.49 s for that primary query and under 1 ms for
cached primary/reference checks. These are synthetic smoke checks, not production
capacity measurements. Realistic synthetic-data generation and battle testing
remain the subsequent phase.

## Derived columns and metric helpers

`Column(name: str, expression: str)` is immutable, trusted author SQL. Dataset adds
`columns: tuple[Column, ...] = ()` and `post_filter_columns: tuple[Column, ...] = ()`.
Both accept iterables normalized to tuples. Execution order is:

`preparation_sql → columns → shared filters/reporting bounds → post_filter_columns → metric scopes → aggregation`

Columns within each stage are evaluated in declaration order. A column may use
source or earlier columns, not itself/later declarations. Duplicate names (case
insensitive), source collisions, reserved `__de_` names and unresolved references
raise configuration errors. Upfront columns are normal prepared columns and can
be filtered, binned, plotted or used in rolling metrics. Post-filter expressions
can use window functions on the complete shared population, before scopes.

```python
dataset = dnd.Dataset("data/duck_and_cover/competitor_quotes.parquet",
    post_filter_columns=(dnd.Column("price_rank", """
        RANK() OVER (
            PARTITION BY snapshot_month, risk_id, comparison_site, cover_tier
            ORDER BY premium
        )
    """),))
average_rank = dnd.metrics.Mean("rank", "price_rank", "Average rank", ".2f", scope="competitor")
# Shared market filters change ranks; a scoped insurer selector only selects the
# rows whose ranks are averaged. RANK gives ties such as 1, 1, 3.
```

Post-filter columns cannot appear in any predicate (including static/scoped
predicates), filter widgets or rolling inputs/axes/grouping columns. DerivedMetric dependencies are
checked recursively. Shared reporting bounds are applied before post-filter
calculations; source/upfront rolling metrics use a separate history population,
retaining observations before the reporting start. Metric scopes do not change
post-filter statistics. All aggregate/distribution/scenario/double-lift paths use
the same stages. Source/upfront bins remain source-stable; post-filter factor and
histogram bins use their filtered population. Filter options come only from
source/upfront metadata. Definition, file-version and population changes invalidate
the relevant cached results; engines remain isolated per session.

General helpers live directly in `duckndash.metrics`, with model helpers in
`duckndash.metrics.model`. They return ordinary Metric objects:

| Helper | Signature after name | Defaults |
|---|---|---|
| Count | `column=None, alias=None, format=",.0f", *, null_value=None, scope=None, fill="activity"` | Counts rows, or non-null column values |
| Sum | `column, alias=None, format=None, *, null_value=None, scope=None, fill="activity"` | SQL SUM; empty/all-null is null |
| Mean | `column, alias=None, format=None, *, null_value=None, scope=None, fill="activity"` | SQL AVG; nulls omitted |
| model.BrierScore | `*, actual, prediction, alias=None, format=".4f", null_value=None, scope=None, fill="activity"` | Mean squared probability error |
| model.Accuracy | `*, actual, prediction, threshold=.5, alias=None, format=".1%", null_value=None, scope=None, fill="activity"` | Mean correct binary classifications |

Identifiers are quoted as column names, never interpreted as expressions. Model
helpers exclude pairs with null actual/prediction; authors supply binary 0/1 targets
and probability predictions. Accuracy uses prediction >= threshold, with finite
threshold in [0,1]. These lightweight helpers do not validate every source value.
There is no basic namespace, weighting/log-loss API or ratio helper.

Use `DerivedMetric("conversion", "sales / NULLIF(quotes, 0)")` for ratios of
aggregates; use `Metric("mean_ratio", "AVG(numerator / NULLIF(denominator, 0))")`
for a mean of row ratios. They answer different questions.

Dashboard routes global metric-scoped selections only to displays supporting
metric scopes. Row/distribution displays see shared selections; explicitly passing
scoped predicates to their public data methods still raises an error.

## Binned grouping columns

`Column(name, expression)` accepts a SQL expression or a column-bound
`BinSpec`. Column definitions follow their declared order. Band sources
must be numeric and must already exist at the current preparation stage.

`BinSpec(column=None)` adds a keyword-only source name. The existing
positional bin mode and axis-specific `bins=` API are supported. If a bound
spec is supplied to an existing axis-binning argument, its column must match
that axis.

All display and analytical-engine `group_by` inputs accept a name, a bound
spec, or an iterable of either. This includes QuerySpec, time-series and XY,
one-way and bars, histograms and boxes, scatter and ordered lines, bootstrap
and scenarios. Direct `engine.rows(columns, group_by=...)` includes the
grouping columns in the row projection. A view-backed bar may use an inline
band's output name as its category axis.

Inline bands use the source name plus `_band` as their result column name.
A matching prepared named band is reused. Independent requests may use
different inline definitions with the same generated name. A request with
conflicting names (including case-insensitive overlaps) fails validation.
Use distinct named columns for multiple bandings of one source in one request.
Inline columns are local to analytical requests.

DuckDB classifies rows to nullable VARCHAR labels using the same interval
comparisons and edge metadata for named and inline bands. The Polars result
uses ordered string Enum columns for band fields to carry interval order
through tables, projections and standalone chart rendering. Ordering metadata
follows the projected source field, including aliases such as the scenario
column. One-way `category` remains a string with a separate `is_other`
identity. Unrelated result fields with the same name as a band keep their
own types. An equivalent SQL
CASE column uses ordinary String values, so cast Enum to String when comparing
physical data types with a manual CASE. Named band options use interval order
and ordinary predicates use raw string labels. Null bands retain their own
group identity, even if a custom interval label is "Missing".

Equal-width and quantile edges on upfront sources are discovered once for a
cached definition and dataset version. Explicit grouping edges require no
discovery scan. Source changes and Refresh invalidate the edge and query
caches. Bins on a post-filter numeric source use that stage's shared filtered
population, including reporting restrictions where applicable. Post-filter
bands cannot be filters or rolling axes, inputs or groups. An upfront source
retains source-stable edges when banded in a later stage.

For time series grouped by post-filter bands, segmented references share
the primary reporting population, including shared predicates and explicit
QuerySpec bounds. Post-filter window expressions and band assignments are
evaluated against that population. Segment boundaries restrict the rows
or the cached daily values used for references. The original reporting
population is part of reference cache identity. Period ratios retain their
segment-specific numerator and denominator.

Explicit integer and Decimal bounds use native comparisons. Open-ended
bands compare against their finite endpoints. Automatic Decimal quantiles
retain DuckDB's numeric types, and wide BIGINT and UBIGINT quantiles use
Decimal interpolation. Finer exact bounds are compared at equivalent
thresholds on discrete numeric sources. Floating-point bounds retain their
floating behavior. Plotly axes still display numeric coordinates at browser
floating-point precision.

For compatible aggregate requests, the shared planner and cache keys include
the complete local bin definition. Compatible requests can share a single
aggregate and derive further metrics from cached inputs. Reporting and rolling
history use the same upfront bands. A local projection is removed when an
operation completes or fails.

See the [authoring examples](authoring.md#group-by-numeric-bands).

## Public display extensions and individual rows

Custom displays declare requests with `data_requests()` and transform resolved
primary inputs with `prepare_data()`. The public execution methods run that
contract for standalone calls, dashboards and reports. See the
[extension hooks and migration example](authoring.md#custom-display-requests-and-results).

```python
from dataclasses import dataclass
import plotly.graph_objects as go
import duckndash as dnd

@dataclass
class ActualVersusPrediction(dnd.BasePlot):
    name: str
    title: str | None = None
    supports_scopes = False

    def data_requests(self, *, chart=True):
        return {"rows": dnd.operation("rows", ("prediction_gbm", "purchased"))}

    def prepare_data(self, results, metrics):
        return results["rows"]

    def figure_from_data(self, frame, metrics):
        return go.Figure(
            go.Scatter(x=frame["prediction_gbm"], y=frame["purchased"], mode="markers"),
            layout={"title": self.title or self.name},
        )
```

Prefer ScatterPlot for this ordinary case. Use
`BaseDisplay.render_from_results()` for native Streamlit presentation when
Plotly is unnecessary.

`ScatterPlot(name, x, y, group_by=(), hover_columns=(), filters=(), title=None,
customise=None)` and `LinePlot(..., order_by=())` consume **columns, not metrics**.
One y string or multiple y columns are accepted; group/hover/order arguments accept
a string or tuple. Source, upfront and post-filter columns work. Both expose the
BasePlot methods and work in groups/plot-derived tables. Scatter uses markers;
Line sorts by group, x and optional order_by columns (ascending). Equal x rows are
preserved; specify order_by for deterministic tie order. Without a tie key, tied
line order is unspecified. Null x rows are omitted after post-filter calculation;
null y rows remain gaps and connectgaps=False. Each group/y is its own trace.

`engine.rows(columns, *, filters=(), order_by=(), non_null=())` returns a Polars
frame with exactly the requested columns, preserving duplicate rows. Explicit
non_null columns are checked after shared filtering/column stages. Ordering and
non-null columns need not be projected. Scoped predicates are rejected. Row-query
caches depend on projection, filters, ordering and exclusions and are invalidated
with dataset/definition changes.

There is no implicit sampling, deduplication, row limit or browser-payload guard.
Filter/select deliberately: row plots send all selected observations to Plotly.
HistogramPlot/BoxPlot still send only server-aggregated bins/quartiles; the demand
starter uses an upfront residual in both HistogramPlot and ScatterPlot.

## Exact binary ROC/AUC

```python
roc = dnd.ROCPlot("Demand ROC", actual="purchased",
                  prediction=("prediction_logistic", "prediction_gbm"))
# Optional nonnegative per-row weight column: weight="exposure".
dnd.DataTable.from_plot("ROC thresholds", roc)
```

`ROCPlot(name, actual, prediction, weight=None, filters=(), title=None,
customise=None)` takes a prediction string or tuple of probability columns. It
inherits BasePlot and works in dashboards/grids. Source, upfront and post-filter
columns work. Shared dashboard/static filters precede post-filter calculations;
explicit scoped predicates are rejected. No model fitting occurs.

`engine.roc(actual, prediction, *, weight=None, filters=())` returns ROCResult:

- `curves`: primary Polars frame, ordered per model by descending threshold:
  model (string), threshold, fpr, tpr, true_positive_weight, false_positive_weight
  (doubles). Includes an Infinity threshold at (0,0), then every distinct score
  block, ending at (1,1). Tied scores enter together. Single-class/empty models
  have no curve rows.
- `auc`: Polars frame with model and nullable double auc, integrated in DuckDB
  using exact threshold trapezoids. No collinear-point removal or approximation.
- `diagnostics`: dictionary keyed by prediction, containing total/eligible/excluded
  rows, null_pair_rows, zero_weight_rows, eligible/positive/negative weight totals,
  total_known_weight, excluded_known_weight, unknown_weight_rows, invalid-value
  counts and an explanatory reason when AUC is undefined.

Targets must be finite 0/1 values (numeric or boolean); predictions must be finite
in [0,1]; weights must be finite and nonnegative. Missing actual/prediction/weight
rows and zero-weight pairs are excluded. Every non-null invalid value raises a
clear model-specific error, even when another field is missing or weight is zero.
Eligibility and diagnostics are computed separately for each prediction. Without
weights, every pair has weight one. Single-class, all-zero-weight and empty
populations produce null AUC with a reason, rather than an exception.

`plot.data()` and DataTable.from_plot return curves only. `plot.auc()` and
`plot.diagnostics()` expose auxiliary results. `figure_from_data(frame, metrics=None,
*, auc=None, diagnostics=None)` accepts those frames independently; without auc,
legend labels show model names only. Normal figure/render supplies AUC legend
labels, a neutral chance diagonal and eligibility captions. customise runs last.
Caches include selected models, weights, filters, dataset/column definitions and
source versions; returned frames/nested diagnostics are independent copies.

Exact curves can approach one point per selected row per model. They are smaller
than source records but are not bounded to a fixed number of bins. Filter carefully
when populations have many distinct prediction scores. Binary-only ROC is
supported; multiclass ROC, PR curves and confidence intervals are not supplied.

## App runner and Streamlit-native themes

```python
dnd.run(build_dashboard, page_title="Duck and Cover · Trading", page_icon="🦆",
        caption="One row per quote.",
        missing_data_message="Put the author's Parquet files in the configured data directory.")
```

`run(dashboard, *, page_title=None, page_icon="🦆", caption=None, layout="wide",
missing_data_message=None)` accepts a Dashboard instance or zero-argument factory.
Factories are recommended: page configuration occurs before factory construction,
and configuration/data errors during construction can be shown in the app. Default
title is the Dashboard name for an instance and DuckNDash for a factory.
The browser tab uses 🦆 by default. Pass `page_icon` to choose a different
icon, or pass `None` to inherit Streamlit's page icon. Captions and
missing-data instructions are optional. The four starters and main.py
use this runner.

FileNotFoundError receives the author's missing-data message (or a useful default).
ValueError, TypeError, DuckDB errors and Streamlit API configuration errors are
displayed with their explanation. Unexpected exceptions are logged with traceback,
and the page receives a concise message directing the author to logs. Streamlit
stop/rerun control flow propagates. Existing custom main functions and direct
Dashboard.render calls remain supported; run is not a subprocess/CLI launcher.

Charts use Streamlit's own Plotly template/palette at app render time, including
TOML chartCategoricalColors/chartSequentialColors and native light/dark settings.
Series/reference labels share colours; grouped bars/lines and histogram/box margins
also remain coordinated. Exposure bars, chance diagonals and annotation markers
retain deliberately neutral colours. The author's solid one-way lines are preserved.
Outside a Streamlit run context, built-in plot figures use native
Plotly defaults. Standalone exported figures do not automatically inherit the app's
browser-resolved palette; set explicit colours/template in customise for exports.

Every built-in trace has a `meta` dictionary with `role`, `metric`, `source` and
`group` (column-to-value mapping). Missing metric/source identities are None.
Roles include metric, reference, exposure, histogram, box, heatmap, actual,
prediction, row, roc and chance. Heatmap source is its two factor columns; row/ROC
sources are the y/prediction column. Extensions should supply their own metadata.
Labels remain presentation only. Author overrides run last:

```python
def highlight_references(figure):
    figure.update_traces(line_width=3,
        selector=lambda trace: (trace.meta or {}).get("role") == "reference")
```

There is no independent style system, semantic colour map or per-page theme API.
Two standard Streamlit files are supplied in examples/themes/light.toml and
dark.toml. To inspect them in **separate processes/terminals**, prepare directories
from the repository root:

```sh
mkdir -p /tmp/dnd-light/.streamlit /tmp/dnd-dark/.streamlit
cp examples/themes/light.toml /tmp/dnd-light/.streamlit/config.toml
cp examples/themes/dark.toml /tmp/dnd-dark/.streamlit/config.toml
```

In terminal 1 (set project_dir to your checkout; the example below matches this
checkout), launch with the light configuration as the working directory:

```sh
project_dir=/Users/dylanmoles/Code/gcp-hosted-streamlit-dashboard
cd /tmp/dnd-light
"$project_dir/.venv/bin/python" -m streamlit run "$project_dir/main.py" --server.port 8611 --server.address 127.0.0.1
```

In terminal 2:

```sh
project_dir=/Users/dylanmoles/Code/gcp-hosted-streamlit-dashboard
cd /tmp/dnd-dark
"$project_dir/.venv/bin/python" -m streamlit run "$project_dir/main.py" --server.port 8612 --server.address 127.0.0.1
```

Open the two localhost ports. Alternatively copy one example to the project's
.streamlit/config.toml and run a starter normally. Streamlit owns configuration
loading, so a multipage app shares its process theme; separate pages are not
promised independent themes.

## Typed plot customization

Every built-in plot accepts `style=PlotStyle(...)` for reusable appearance.
Axes, height, and labels are keyword-only settings on the individual plot.
Omitted settings preserve existing defaults. These options change presentation,
not queries or aggregation. Import the public API with `import duckndash as dnd`.

```python
shared_style = dnd.PlotStyle(
    palette=("#2563eb", "#f97316"),
    line=dnd.LineStyle(width=2),
    marker=dnd.MarkerStyle(show=True, size=5),
    legend="top",
    series=(
        dnd.SeriesStyle(group={"channel": "Direct"}, colour="#2563eb"),
    ),
)
trend = dnd.TimeSeriesPlot(
    "Revenue trend", x="date", y="revenue", group_by="channel",
    style=shared_style,
    y_axis=dnd.AxisStyle(label="Revenue", bounds=(0, 100_000)),
    height=450, point_labels=True,
)
```

`PlotStyle` contains only `palette`, `series`, `line`, `marker`, and `legend`.
Reuse it across plots with different axes and heights. `legend=None` retains
current defaults, `False` hides it, and `"top"`, `"bottom"`, `"left"`, or
`"right"` shows and positions it. Boolean `True` is not supported.

`LineStyle` supports `colour`, positive `width`, `dash` (for example `"solid"`,
`"dash"`, or `"dot"`), and `shape`: `"linear"`, `"spline"`, `"hv"`, `"vh"`,
`"hvh"`, or `"vhv"`. Shapes change the connection between plotted values, not
underlying calculations. `MarkerStyle` supports `show`, positive `size`, and a named Plotly `symbol`.

Use keyword-only `SeriesStyle` rules for stable colours and targeted overrides:

```python
rolling_style = dnd.PlotStyle(series=(
    dnd.SeriesStyle(
        metric="quotes_rolling", role="metric",
        line=dnd.LineStyle(shape="spline"),
        marker=dnd.MarkerStyle(show=False),
    ),
))
```

Rules match all supplied `metric`, `source`, `group`, and `role` fields. `source`
is useful for raw-column plots; `group` is a partial mapping of column names to
values. No matching fields means all traces. Overrides include `colour`, `line`,
`marker`, and `label`. Later matching rules win. Explicit colour mappings remain
stable when filtering removes other groups; palettes alone follow series order.
Rolling metric lines default to `shape="spline"` with markers hidden. Use
`PlotStyle(marker=MarkerStyle(show=True))` or a matching series rule to enable
markers explicitly. Ordinary metric lines keep
straight connections. This changes interpolation only, preserves gaps and plotted
values, and leaves reference lines straight. Override with
`PlotStyle(line=LineStyle(shape="linear"))` or a matching `SeriesStyle` rule.
Global styles apply to primary traces. Auxiliary traces retain their styling
unless explicitly targeted, with linked reference lines, grouped single-metric one-way bars, and
marginal boxes following primary colours. Average references remain straight
when a primary line uses a spline.

Configure `x_axis`, `y_axis`, and `secondary_y_axis` directly on the plot with
`AxisStyle(label=..., bounds=(low, high), log=True, tick_angle=...)`. Empty labels
hide titles. Log bounds are ordinary positive data values. Secondary settings
require an overlaid secondary y axis; histogram marginal plots retain their
subplot layout and axis settings address the primary axes. `height` is a positive
integer of at least 10 pixels.

### Value labels

All labels are off by default and inherit registered metric formats. Raw-column
and derived histogram values use Plotly defaults. Missing/non-finite values are
omitted. Pass concrete values for these settings.

```python
bars = dnd.BarPlot(
    "Revenue", x="product", y="revenue",
    bar_labels="inside_center",
)
stacked = dnd.BarPlot(
    "Revenue breakdown", x="product", y="revenue", group_by="channel",
    stacked=True, bar_labels="inside_top", stack_totals=True,
)
```

`bar_labels` accepts `None`, `"inside_top"`, `"inside_bottom"`,
`"inside_center"`, or `"outside"`. Available on bar, one-way, histogram, and
double-lift plots. Inside labels use horizontal 12 px text and hide when bars
are too short or narrow. For negative bars, top is the value end and bottom is
the baseline end. Outside labels require space beyond the value end.

Stacked bars permit inside segment labels only. `BarPlot(stack_totals=True)`
requires `stacked=True` and adds outside totals, with separate positive and
negative totals. Totals are arithmetic sums even for non-additive metrics and
do not update when traces are hidden through the browser legend.

`point_labels=True` displays values above primary points on XY, time-series,
scatter, line, one-way, double-lift, and ROC plots. It does not enable markers or
label reference/chance lines. Dense point/outside labels can overlap. Outside
labels preserve explicit axis bounds.

### Heatmap colours and cell values

```python
heatmap = dnd.HeatmapPlot(
    "Conversion", x="age", y="channel", z="conversion",
    x_bins=dnd.BinSpec(n=10), y_levels=("Direct", "Broker"),
    heatmap_style=dnd.HeatmapStyle(
        show_scale=True, palette="RdBu", bounds=(0, 1), midpoint=.2,
    ),
    show_values=True,
)
```

`HeatmapStyle` accepts `show_scale`, `palette` (a Plotly name or sequence of
colours), `bounds`, and `midpoint`. Fixed bounds allow comparisons across filters;
midpoint positions the centre colour at that value. A midpoint without a palette
uses `RdBu`. `show_values=True` works independently of `heatmap_style` and
inherits the z metric format.

### Migration from the initial v5.4 forms

The previous forms have been removed without compatibility aliases.

| Previous | Current |
|---|---|
| `PlotStyle(y_axis=..., height=...)` | Plot arguments `y_axis=..., height=...` |
| `legend=LegendStyle(position="top")` | `legend="top"` |
| `legend=LegendStyle(show=False)` | `legend=False` |
| `point_labels=PointLabels()` | `point_labels=True` |
| `stack_totals=StackTotals()` | `stack_totals=True` |
| `bar_labels=BarLabels("inside_top")` | `bar_labels="inside_top"` |
| `SeriesStyle(SeriesSelector(metric="m"), ...)` | `SeriesStyle(metric="m", ...)` |
| `HeatmapStyle(show_values=True)` | Plot argument `show_values=True` |

### Streamlit themes and stable theme colours

Omit explicit palettes and colours to inherit Streamlit's chart theme. Widths,
line shapes, marker sizes, and labels can be customized independently. For a
stable group colour that still adapts to the theme, reference a palette position:

```python
style = dnd.PlotStyle(
    line=dnd.LineStyle(width=2, shape="spline"),
    series=(
        dnd.SeriesStyle(group={"channel": "Direct"}, colour=dnd.ThemeColour(0)),
        dnd.SeriesStyle(group={"channel": "Broker"}, colour=dnd.ThemeColour(1)),
    ),
)
```

`ThemeColour` uses zero-based, nonnegative integer positions and wraps around
when the index exceeds the palette length. It resolves when building each figure,
so the same style can be reused across themes and filtering cannot change its
assigned palette slot. It is supported in `SeriesStyle.colour`, `LineStyle.colour`,
and `PlotStyle.palette`; for example `palette=(dnd.ThemeColour(2), "#f97316")`.
Explicit CSS colours remain fixed overrides. Outside Streamlit, positions use the
native Plotly fallback palette. Streamlit resolves palette colours in the browser for light/dark mode.
Annotation text inherits the theme foreground; neutral marks use mid-grey and
background bars use 65% opacity for visibility on both backgrounds. Heatmap colour scales remain independently
configurable through `HeatmapStyle`.

### The customise escape hatch

`customise(fig)` still runs exactly once after all typed options and the complete
figure are built. Mutate the figure directly; its return value is ignored. It
can override typed settings or configure advanced Plotly options, including
spline smoothing strength.

```python
def customise_conversion(fig):
    fig.add_hline(y=.25, line_dash="dot", annotation_text="Target: 25%")
    fig.update_layout(hovermode="x unified")

plot = dnd.TimeSeriesPlot(
    "Conversion trend", x="date", y="conversion",
    style=dnd.PlotStyle(line=dnd.LineStyle(width=2)),
    y_axis=dnd.AxisStyle(bounds=(0, 1)),
    customise=customise_conversion,
)
```

### One-way line defaults

One-way plots distinguish metrics and groups automatically:

| Configuration | Colours | Dashes and marker symbols | Bars |
|---|---|---|---|
| One metric, no grouping | First palette colour | Solid, circles | Neutral |
| Multiple metrics, no grouping | By metric | Solid, circles | Neutral |
| One metric, grouped | By group | Solid, circles | Match group |
| Multiple metrics, grouped | By group | By metric | Neutral |
| Multiple metrics, grouped, `series_style_by="group"` | By metric | By group | Neutral |

The default is `series_style_by="metric"`. Flip it on the plot when both grouping
and multiple metrics are present:

```python
plot = dnd.OneWayPlot(
    "Actual and predicted", x="product", bar="quotes",
    y=("actual_rate", "logistic_rate", "gbm_rate"), group_by="channel",
    series_style_by="group",
)
```

Without both dimensions, the option retains the applicable single-dimension
behavior. Grouped behavior follows the declared `group_by` even if only one
group remains after filtering. Shared overall bars always start neutral;
bar-only plots retain their previous styling.

Metric slots follow the declared y sequence; group slots follow deterministic
group order with missing values last. For grouped multi-metric plots, the paired dash/symbol sequence is:
`solid/circle`, `dash/square`, `dot/diamond`, `dashdot/cross`,
`longdash/triangle-up`, `longdashdot/x`, cycling after six slots. Colours use the
active theme or supplied palette. Filtering may shift automatic group slots;
explicit series mappings can fix identities when needed.

Symbols do not enable markers: rolling metrics still default to spline lines
with markers hidden. Global and per-series styles override the automatic
choices, and `customise` runs last. For example:

```python
style = dnd.PlotStyle(series=(
    dnd.SeriesStyle(metric="actual_rate", line=dnd.LineStyle(dash="solid"),
                    marker=dnd.MarkerStyle(symbol="star", show=True)),
))
```

Neutral bars are not recoloured by line overrides. To colour them explicitly,
use `SeriesStyle(role="exposure", colour=...)`. Grouped single-metric plots keep
their linked line/bar colours. The new automatic encoding is specific to
`OneWayPlot`; defaults for other line-producing plots are unchanged.

# V1 classes and usage

## Architecture and quick start

The library lives in `dashboard_engine`. DuckDB reads Parquet and performs all data filtering, aggregation, ranking, binning and rolling calculations. Polars is the result container, not a second query backend. Plotly graph_objects builds figures, and Streamlit handles viewer state.

Run the complete example with `uv run streamlit run main.py`. `main.py` is also a copyable example of configuring a dashboard in ordinary Python.

```python
from dashboard_engine import (
    Dataset, Metric, Predicate, QuerySpec, BinSpec, DuckDBEngine,
    Filter, FilterGroup, XYPlot, OneWayPlot, Dashboard,
)

source = Dataset(
    "data/quotes.parquet",  # a local path, glob, or tuple of paths/globs
    time_column="date",
    missing_dates="no_activity",
)
metrics = (
    Metric("quotes", "SUM(quotes)", alias="Quotes", format=",.0f", additive=True),
    Metric("income", "SUM(net_income)", alias="Net income", format=",.0f", additive=True),
    Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)",
           alias="Net income per quote", format=".2f"),
)
```

## Dataset: declare the analytical input

Use `Dataset` for one prepared dataset. Pass multiple Parquet files or a glob for partitioned snapshots; files are combined by column name. Preparation SQL can project, derive, join or reshape data before any dashboard filters apply. Its input view is called `source` and its output becomes `prepared`.

```python
source = Dataset(
    paths="data/quotes*.parquet",
    preparation_sql="""
        SELECT *, CASE WHEN age < 30 THEN 'Under 30' ELSE '30+' END AS age_band
        FROM source
    """,
    time_column="date",
    missing_dates="no_activity",
)
print(source.schema())   # column → DuckDB type; opens a short-lived connection
print(source.version())  # resolved file paths, sizes and nanosecond modification times
```

Only local files are supported in v1. Fetch remote snapshots upstream. Preparation SQL may reference other local Parquet files, but automatic version tracking covers only declared `paths`; call Refresh after changing other preparation inputs.

`missing_dates` is `"unknown"` by default. In this mode, a time bucket/window with an absent calendar day for a grouping combination has unknown metrics. With `"no_activity"`, absent rows contribute no observations; additive metrics fill empty totals with zero. Ratios remain null unless configured otherwise. This is a dataset-level declaration; individual metric null replacement is still available.

## Metric: author an aggregate once

`Metric(name, formula, alias=None, format=None, null_value=None, additive=False)` defines an aggregate SQL expression. Names are stable query keys, aliases are presentation labels and `format` is a Plotly/D3 format string. Metric names should not overlap source x or grouping columns.

```python
Metric("conversion", "SUM(sales) / NULLIF(SUM(quotes), 0)",
       alias="Conversion", format=".1%", null_value=0)
```

Always aggregate the numerator and denominator before division. `AVG(daily_ratio)` has different semantics. `additive=True` declares that an empty period means zero when the dataset declares no activity. `null_value` replaces final nulls after calculations; it is not substituted into source data or intermediate ratios.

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
    rolling_days=28,
)
with DuckDBEngine(source, metrics) as engine:
    result = engine.query(query)  # polars.DataFrame
    debug = engine.explain(query)
    print(debug["sql"], debug["parameters"], debug["plan"])
```

- `x` defaults to `Dataset.time_column` for time queries. For non-time x aggregation, set `x` and leave `grain="overall"`.
- Grains: `daily`, `weekly`, `monthly`, `annually`, `overall`. Weeks start Monday; months and years use calendar boundaries.
- `overall` with no x/grouping returns one aggregate row. With `group_by`, it returns one row per combination.
- Predicates support `eq`, `in`, and inclusive `range` pairs. A `None` value disables a predicate. An empty `in` selection matches nothing. Null categories are not included in automatic filter choices.
- All identifiers are checked against the prepared schema and quoted. Values are bound, including strings containing quotes.
- A plot's static predicates and dashboard filters intersect. Contradictory selections produce empty/undefined results.

### Rolling time semantics

A rolling metric aggregates the underlying source rows in an absolute window, not the period-level displayed metrics. For NIPQ, this is rolling income divided by rolling quote count.

At date D, `rolling_days=7` includes D−6 through D. A missing date never extends the window backward. Each group is independent. Weekly/monthly/annual plot points evaluate at period end, capped at the reporting end; x labels identify period starts. Use `rolling_periods=N` for N calendar periods in the selected grain. The lower-level `rolling_days` option remains available for explicit calendar-day windows; do not set both.

`start`/`end` and `range` predicates on the time x column control reporting bounds. Historical rows before the reporting start remain available to rolling calculations, while all non-time filters still apply. Nonrolling buckets aggregate only within the reporting bounds. Other predicate operators on the time column are ordinary source filters and can truncate history.

The time axis is completed at the requested grain. Unknown-period coverage checks require an observation on every day, per grouping combination. Use no-activity semantics for sparse transactional data or preaggregated monthly inputs where this daily coverage rule is inappropriate. Explicit metric null replacement may override an unknown result.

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

Widgets are `multiselect`, `selectbox`, `slider`, `numeric_range`, `date_range`, and `boolean`. `slider` is the draggable range control. `numeric_range` is paired minimum/maximum text inputs; blank endpoints are unrestricted and invalid input prevents the group from committing. Supply `label` to rename a widget and `options` to override categorical choices. Multiselect starts empty; an empty selection is unrestricted. Explicit defaults are supported. A selectbox with no default starts unrestricted; boolean offers All/True/False. Slider and date-range widgets default to source min/max; numeric text ranges also default to source min/max unless author defaults are supplied, and show an available-range hint. An incomplete date selection does not commit its group.

`FilterGroup.render(engine, key=...)` returns applied predicates. Each group has its own Streamlit form and Apply button. Draft changes do not affect queries; submitting one group preserves all others. Set `apply_button=False` for immediate application. Clear filters immediately clears both draft and applied values for that group, without changing other groups. It clears categorical/boolean selections and restores ranges to their full source bounds, rather than restoring author defaults. Names and keys must be stable and unique. Changing source data refreshes cached metadata; existing applied selections are retained until changed by the viewer.

## XYPlot: shared-x multi-series template

```python
trend = XYPlot(
    "Income and quote volume",
    x="date", y=("income", "quotes"), grain="monthly", group_by=("product",),
    title="Monthly trading measures",
    controls=True,
    customise=lambda fig: fig.update_layout(height=450),
)
```

Every metric/group combination becomes a separate trace. The x grain is shared; traces can contain different missing values. All metrics use a shared y axis, so select compatible units or customise the figure. `controls=True` exposes grain and moving-average period controls for time plots. Use `figure(engine, filters=...)` outside Streamlit or `render(...)` inside it. `customise(fig)` runs after the template builds the figure; mutate the figure in the callback.

## OneWayPlot: bars with line overlays

```python
oneway = OneWayPlot(
    "Product diagnostics", x="product", bar="quotes", y=("nipq",),
    max_categories=20, show_other=True, other_control=True,
)
```

One bar metric uses the left axis. Line metrics share the right axis and should have compatible units.

Category membership/order are calculated after applied filters using the bar metric. At most `max_categories` ordinary categories are displayed, followed by Other if there are remaining categories. Ties sort by category label. All categories display when below the limit. Other is formed from original rows before metric aggregation.

```python
OneWayPlot("Ordered products", "product", "quotes", ("nipq",),
           levels=("Motor", "Home"), show_other=True)
```

Explicit levels override automatic selection and ordering; unlisted levels become Other. Listed levels absent from the filtered data have no point. `show_other=False` hides the combined bucket without changing the other metrics. `other_control=True` exposes a viewer checkbox. Nulls are labelled Missing; Other and Missing are display labels, and a real category with either name remains distinct internally.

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

Equal-width `n` counts interior bins; the two tails are additional. Set `inner_fraction` to change the default .98 central coverage. Quantile boundaries collapse duplicates, so fewer than n bins can result; constant columns have one bin. Edges use finite non-null source values. Intervals are left-closed/right-open except the final interval, which includes its upper edge. Explicit out-of-range values appear in Outside bins. Nulls appear separately as Missing. Numeric bins use edge order, not bar-metric ranking, and are not subject to the categorical top-N cap. Empty bins are omitted.

## Dashboard: wire it together

```python
Dashboard(
    "Trading dashboard", source, metrics,
    filters=filters,
    plots=(trend, oneway, age_plot),
    engine_options={"memory_limit": "512MB", "threads": 2},
).render()
```

`render()` displays filters in the sidebar, a plot-selection multiselect, a Refresh data button, and selected plots. Hidden plots do not execute queries. Engine state is retained across reruns in the browser session. Changing dataset/metric definitions replaces and closes that session's old engine. Streamlit session cleanup ultimately releases the connection; for deterministic lifetime outside the UI, use the engine context manager.

## Validation and production limits

Run `uv run python -m unittest discover -s tests`. Tests cover calendar windows and missing days, group isolation, history before reporting bounds, ratios and null replacement, category ranking/Other, bins, cache invalidation, Plotly figure construction and Streamlit group/plot controls.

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
from dashboard_engine import DerivedMetric

metrics = (
    Metric("quotes", "SUM(quote_count)", additive=True),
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

`DerivedMetric` accepts scalar SQL expressions of registered metric names, including other derived metrics. It expands dependencies automatically; they need not be separately requested in `QuerySpec.metrics`. Unknown references and cycles raise errors. It inherits the alias, format, null replacement and additive options from `Metric`, but cannot declare its own scope. Its dependencies determine scopes. Aggregate functions, subqueries and window expressions belong in base metrics, not derived metrics.

```python
selected = Predicate("sold_product", "in", ("Home",), scope="sales")
with DuckDBEngine(source, metrics) as engine:
    frame = engine.query(QuerySpec(
        ("quotes", "sales", "conversion"), grain="daily", rolling_days=28,
        filters=(selected,),
    ))
```

Scopes are implemented as aggregate FILTER predicates with bound values; no source rows are removed by them. Existing FILTER clauses in base formulas are intersected with the scope. Scoped base formulas must be aggregate expressions without subqueries/windows. Derived dependencies expand before rolling and Other aggregation, preserving the correct denominator. Final null replacements on dependencies are not substituted into derived calculations: use COALESCE inside a base formula when zero is part of the metric definition, as in the sales example.

One-way category ranking follows its bar metric's scope, but categories are drawn from the shared-filter population. Other still combines source rows before calculating each scoped aggregate. Use a universally defined factor such as quote channel for a sales-versus-all-quotes comparison; grouping by sold product itself necessarily separates unconverted quotes into Missing.

The implementation uses sqlglot to compose expressions rather than editing SQL strings. Scope selections participate in result-cache keys. Cache metadata and widget options remain based on the unfiltered prepared source.


## Plot reuse and presentation controls

Use `Filter("product", label="Product line")` for display names. Without a label, underscores are replaced with spaces and the column name is title-cased. Multiselect widgets default to empty/unrestricted, including scoped widgets. This differs from a programmatically constructed empty `in` Predicate, which remains an explicit no-match condition.

Numeric bin labels preserve actual membership: integer factors show labels such as `21-26`, `27-31` and `75+`. Continuous factors use labels such as `21–<26.4` so the text does not imply incorrect rounded boundaries. Explicit author labels take precedence. Plot legends sit beneath the x-axis title with reserved bottom margin.

Rolling controls now count periods of the selected grain. 0 disables rolling, 1 uses the displayed period, and N combines the current period with the preceding N−1 calendar periods. Metrics are recalculated from underlying totals. Weeks are Monday-start, and months/years use calendar boundaries rather than fixed day counts. Missing rows never extend a window. A single-period window matches nonrolling aggregation, including a partial first reporting period.

`XYPlot` constructs its QuerySpec internally from x, y and aggregation settings; authors do not need to construct one. The engine owns all analytical execution. `Dashboard` resolves visible XY settings, combines metric requests with identical filters, x, grain, grouping, reporting bounds and rolling duration, and executes one combined request per compatible group. Individual plots reuse projections of cached results. Different grouping dimensions or windows require separate queries even at the same grain. Hidden plots are excluded. One-way queries remain separate because their binning/top-N/Other transformations have different semantics.

You can also render already prepared Polars data without executing a query:

```python
query = QuerySpec(("nipq",), x="date", grain="weekly")
plot = XYPlot("Prepared results", x="date", y="nipq", grain="weekly")
frame = engine.query(query)
figure = plot.figure_from_data(frame, engine.metrics)
# Streamlit: st.plotly_chart(figure)
```

The plot configuration supplies metric and grouping metadata for this convenience method. The `x` argument can override its x column. Both frame-based plotting and engine-backed plotting use the same figure builder.


### Period-based controls and one-way grouping

```python
QuerySpec(("nipq",), grain="weekly", rolling_periods=4)  # current week plus preceding three
QuerySpec(("nipq",), grain="monthly", rolling_periods=3) # current month plus preceding two
Filter("age", "slider", label="Age")
Filter("premium", "numeric_range", label="Premium")  # paired text inputs
```

Changing the grain preserves the number of periods. For example, 4 weekly periods becomes 4 monthly periods when the viewer changes to monthly. The last period ends at the reporting endpoint if it is incomplete. `rolling_days` remains supported for explicit programmatic requests, but interactive controls always use `rolling_periods` and override any day window. Clear resets numeric text endpoints to blank; source min/max remain visible as hints.

`OneWayPlot` supports additional `group_by` dimensions, like `XYPlot`. Each grouping combination produces its own bar and line traces on a shared category/bin axis. See grouped comparisons below.


## Plot names and direct XY configuration

Every plot in a Dashboard must have a unique, nonempty `name`, across both XY and one-way plots. Validation runs at construction and again at render time, including plots hidden by the viewer. Duplicate names raise a ValueError naming the duplicates; the demo shows it as a dashboard configuration error. Leading/trailing whitespace does not distinguish names. `title` is an optional display override and does not replace the unique name.

```python
XYPlot(
    name="Weekly NIPQ by product",
    x="date",                         # source column; defaults to Dataset.time_column
    y=("nipq", "planned_nipq"),         # registered metric names; a single string also works
    grain="weekly",
    group_by=("product",),
    rolling_periods=4,
    controls=True,
)
```

Other supported query options are `filters`, `start`, `end`, and the explicit-day `rolling_days` alternative. These are translated into an internal QuerySpec, preserving query batching and cache reuse. `QuerySpec` remains available for direct engine requests; passing it as XYPlot's second argument is replaced by the x/y API.


## Aligned plot wrapper API

Both wrappers use `name`, `x`, `y`, `title`, and `customise`. `y` accepts a single registered metric name or a tuple/list of unique metric names. OneWayPlot also requires `bar` and permits empty `y` for a bar-only plot. XYPlot requires at least one y metric. The wrappers are independent Plotly figure builders, with a small shared internal layout helper.

```python
XYPlot("Trend", x="date", y="nipq", grain="weekly")
OneWayPlot("Age profile", x="age", y="nipq", bar="quotes", bins=BinSpec(n=10))
```

For both classes, `figure(engine, filters=...)` prepares data and delegates to `figure_from_data(frame, metrics)`. Here `metrics` is the name-to-Metric mapping exposed by `engine.metrics`. Both return a `go.Figure`, and apply `customise` after layout defaults. Each class retains its own data preparation and rendering logic.

```python
plot = OneWayPlot("Product profile", x="product", bar="quotes", y="nipq")
frame = engine.one_way("product", "quotes", ("nipq",))
figure = plot.figure_from_data(frame, engine.metrics)
```

One-way prepared data must contain `category`, `is_other`, and requested metric columns, in display order. Binning, ranking and Other aggregation must already be complete; `figure_from_data` only builds the chart. XY prepared data contains x, grouping columns and requested metrics.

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

# DuckNDash authoring manual

Use `import duckndash as dnd`. Start with one source grain, define reusable columns
and metrics, then choose displays, applied filter groups, and native Streamlit
widgets. Use the public API to run analyses from callbacks.

## Explicit time axes

Use Dataset for source/preparation only. TimeSeriesPlot requires x, and QuerySpec
requires x whenever grain is temporal. Rolling window.column defaults to that
explicit axis. Overall start/end are unsupported: use Predicate(date_column,
"range", (start, end)). Date filters do not select an axis. See
[the migration guide](explicit-time-axes.md).

## Starting points

Start with the [page layout example](../examples/page_layout.py) when assembling
a dashboard. Define reusable plots, tables, and KPI cards first, then place them
in `Dashboard(layout=(...))` in the order they should appear. Each item gets its
own full-width slot. Use `dnd.Row(a, b)` for side-by-side placement and
`dnd.Markdown(...)` for headings and text, including inside a row. Static rows
repack when a display is hidden. Rows with widget callables keep their columns
so the widgets stay in place. Filters live in the sidebar.

```sh
uv run --locked python -m streamlit run examples/page_layout.py
```

Try moving `trend` below the channel row in the layout. Only its
placement changes. Apply a region filter to see the cards, trend, and channel
breakdown follow the same selection. HTML reports follow the authored order,
flatten rows, and include Markdown blocks as plain text.

The four root-level starters are complete runnable scripts over committed data:

Demand also includes a GBM confusion heatmap and matching 2×2 table at
`CLASSIFICATION_THRESHOLD = 0.5`. Edit that author variable to change the cutoff;
it is a concrete metric setting. Rows are actual classes and columns are predicted
classes, with prediction >= cutoff treated as Purchased. Both displays follow
the applied evaluation filters and exclude missing/invalid pairs. Small public
HeatmapPlot/DataTable subclasses complete absent classes with zero counts and
pivot the same primary data into the conventional matrix table. No raw rows reach
either display. These are binary **product** decisions, not a mutually exclusive
three-product quote-choice model.

```sh
uv run --locked streamlit run trading_dashboard.py
uv run --locked streamlit run competitor_dashboard.py
uv run --locked streamlit run demand_dashboard.py
uv run --locked streamlit run scenario_dashboard.py
```

Run one at a time, or add `--server.port 8502` etc. The generation dependency group
is needed only for regenerating data, not dashboard viewing. Verify edits with
`uv run --locked --group dashboard --group generation python -m unittest discover -s tests` and
`uv run --locked python scripts/benchmark.py --rows 1000000`.

All starters use `dnd.run(build_dashboard, ...)`; pass the factory so construction
errors can be rendered after page setup. For your own app, import the starter's
public definitions or copy its structure. No hidden/private engine calls are needed.
Use the standard Streamlit TOML examples in examples/themes for process-wide
appearance; see the usage guide's separate-process launch commands.

## Choose the right calculation

| Author request | Public component |
|---|---|
| New row value available to filters | Dataset.columns with Column |
| Rank/normalization over selected rows | Dataset.post_filter_columns with Column |
| Aggregate source/column values | metrics.Count/Sum/Mean or custom Metric SQL |
| Combine aggregates, e.g. conversion | DerivedMetric with NULLIF denominator |
| Smooth a metric while retaining history | RollingMetric + CalendarWindow/NumericWindow/DurationWindow |
| Aggregate by exact x values | XYPlot |
| Aggregate by calendar/time buckets | TimeSeriesPlot |
| Individual rows, no aggregation | ScatterPlot / LinePlot |
| Factor exposure plus response | OneWayPlot |
| Counts/quartiles without raw browser rows | HistogramPlot/BoxPlot |
| Two factors | HeatmapPlot |
| Compare paired model predictions | DoubleLiftPlot |
| Exact binary discrimination / weighted ROC | ROCPlot |
| Tabular aggregates / plot data | DataTable / DataTable.from_plot |
| Reuse one query across displays | DataView |
| Alternatives versus a named base | ScenarioTable |
| Joint metric uncertainty across groups | BootstrapSpec + BootstrapDisplay with existing plots |
| Bespoke Plotly or native display | BasePlot / BaseDisplay dataclass subclass |

## Axis labels, references, and PlotGroup styling

```python
quotes = dnd.TimeSeriesPlot(
    "Daily quotes", x="quote_date", y="quotes",
    x_axis=dnd.AxisStyle(label="Quote date"),
    y_axis=dnd.AxisStyle(label="", show_tick_labels=False),
    average_lines="mean",
    annotations=dnd.DateAnnotation("2026-04-15", "New prices",
                                   position="bottom", vertical=True),
)
conversion = dnd.TimeSeriesPlot(
    "Conversion", x="quote_date", y="conversion", average_lines="period",
    style=dnd.PlotStyle(legend=dnd.LegendStyle("right", max_height=72)),
)
trends = dnd.PlotGroup("Trends", (quotes, conversion),
                       legend=dnd.LegendStyle("bottom", max_height=56))
```

An empty axis label removes the title. Set `show_tick_labels=False` to hide
the tick labels independently. The group legend provides defaults for its
plots, and the explicit legend on Conversion takes precedence. Overflow uses
Plotly's legend scrolling. A single-metric grouped time series or XY chart
uses group names in the legend and identifies the metric in hover text.

Use `"mean"` for the average of period values. A mean conversion
reference averages the defined period ratios. `"period"` (or
`average_lines=True`) uses that same mean for base metrics and evaluates
derived metrics across the reporting period. A period conversion
reference divides total sales by total quotes. A metric-to-mode mapping
can mix the modes in one plot. Reference traces share the series legend
toggle. Each average value sits at the first visible point of its line or
segment. The card extends right through exactly 90% of the visible time
axis and left beyond that point. All series use the same range, so short
and long values at a boundary face the same way. Direction is set when the
figure is built. A long value near 90% may clip in a narrow column.

Event annotations support four label positions. `"top"` is the default. Use
`"bottom"` with `vertical=True` for a longer label outside the plot, or choose
`"inside top"` or `"inside bottom"` to place the label over the data. All four
positions support vertical text. Long labels wrap or shorten to fit their
available space. If the budget is too small for a line, a compact ellipsis
appears inside the chart at the marker. Hover over it or any shortened label
to read the full text.

```python
dnd.DateAnnotation("2026-04-01", "Pricing launch", position="top")
dnd.DateAnnotation("2026-04-02", "Follow-up and rollout notes", position="bottom", vertical=True)
dnd.DateAnnotation("2026-04-03", "Model live", position="inside top")
dnd.DateAnnotation("2026-04-04", "Monitoring starts", position="inside bottom")
```

Use `max_width` on an annotation object to limit the length of each line
**before rotation**, in pixels including padding. With `vertical=True`, a
larger value allows a longer vertical line. For example, the first label
below fits on one vertical line when the plot has enough height.

```python
annotations = (
    dnd.DateAnnotation("2026-04-01", "New pricing model introduced",
                       position="inside bottom", vertical=True, max_width=220),
    dnd.DatetimeAnnotation("2026-04-15T12:00:00", "Partner rollout",
                           position="top", max_width=160),
)
plot = dnd.TimeSeriesPlot("Daily sales", x="date", y="sales", annotations=annotations)
```

Pass a positive integer to set a maximum. Short labels use only the space
they need. Horizontal overrides are unchanged. Existing vertical overrides
now control line length instead of the number of rotated columns.

Omitting `max_width`, passing `None` or using a dictionary preserves the
original wrapping and height limits. The default horizontal space is 72 px
inside the grid and the original right margin plus 64 px outside (normally
100 px). Vertical labels keep that space for their columns.

An explicit vertical limit can exceed the usual height caps. Outside labels
share available height above and below the data. Inside labels use the
remaining plot height without enlarging margins. Short charts may still
wrap or shorten the text. Hover over a shortened label to read it in full.

Events with the same timestamp, position and orientation share a label in
authored order. The smallest explicit width wins, and unspecified widths
defer to it. One marker is drawn per timestamp. Width has no effect when
the event is used only in `reference_periods`.

The rule follows the declaration. The starter declares `planned_nipq`
as a `DerivedMetric` over planned income and quotes, so `"period"` gives
planned income per quote. A ratio authored as a plain `Metric` uses the
mean in both modes. For an additive `DerivedMetric` such as
`gross_sales - refunds`, choose `"mean"` for average daily net sales.
Replace the old `"overall"` spelling with `"period"` or `"mean"`.

```python
accounts = dnd.FilterGroup("Portfolio", dnd.Filter(
    "portfolio", "selectbox", options=("Retail", "Commercial"),
    default="Retail", required=True,
))
```

**Reset filters** restores this group's draft and applied values together.
This example returns to Retail. A required selectbox with configured choices
needs a valid default. With source-derived choices, the dashboard requires a
valid default or a valid selected choice before running display queries.
Other groups keep their selections. Optional filters without a default keep
their usual initial values, including source bounds for range widgets.

Use `format_func` on a selectbox or multiselect to format the choice labels.
This filter shows £7k and £10k and sends the integers 7 and 10 to queries.
Distinct choices must have distinct labels.

```python
cover = dnd.Filter("cover", widget="selectbox", options=(7, 10), default=7,
                   format_func=lambda value: f"£{value}k")
```

## Native Streamlit layout recipes

Pass a zero-argument function in `Dashboard.layout` or as a `Row` child. The
function draws widgets in that slot and can return a display directly below
them. It runs once per rerun, including when a viewer generates a report. Use
stable widget keys and unique display names.

```python
import streamlit as st

def trend():
    if st.toggle("Show trend", value=True, key="show_trend"):
        return dnd.TimeSeriesPlot("Quotes", x="quote_datetime", y="quotes")

dashboard = dnd.Dashboard(
    "Quotes", dataset, metrics,
    layout=(
        dnd.Row(lambda: st.toggle("Include trend in report", value=True, key="include_trend"),
                trend),
    ),
    report_exclude=lambda: () if st.session_state.include_trend else ("Quotes",),
    report_settings={"Trend enabled": lambda: st.session_state.show_trend},
)
```

A widget return value or `None` uses the slot for widgets alone. A conditional
display keeps its last **Displays** selection when its toggle is off. The
[runnable page layout example](../examples/page_layout.py) also shows two
selectboxes that exclude each other's selection, a standalone report note field,
and an export inclusion toggle. The two-model histogram overlays the selected
distributions by filtering the nested histogram on `pricing_model`. It shares
one grouped `BootstrapSpec` with the difference histogram, so changing the pair
can reuse the same draws.

### Apply settings together with a form

Put related presentation settings in a form inside a layout callable and
build the display using the submitted values. This replaces inline
`ControlGroup` forms.

```python
def trend_settings():
    with st.form("trend_settings"):
        grain = st.selectbox("Period", ("daily", "weekly", "monthly"), key="trend_grain")
        labels = st.checkbox("Show point labels", key="trend_labels")
        st.form_submit_button("Apply settings")
    return dnd.TimeSeriesPlot("Quotes", x="quote_datetime", y="quotes",
                              grain=grain, point_labels=labels)

dashboard = dnd.Dashboard(
    "Quotes", dataset, metrics, layout=(trend_settings,),
    report_settings={"Trend / Period": lambda: st.session_state.trend_grain},
)
```

If a setting changes the metric registry, read the widget or form in the
dashboard factory before constructing the registry. For example, pass the
integer returned by `st.number_input("Rolling days", min_value=1, value=7)`
to `CalendarWindow(periods=days)` and keep a stable name on the rolling metric.
See the [dashboard API and migration guide](dashboard-engine.md#native-layout-callables-and-report-options).

A `PlotGroup` lays out selected charts in author order. Its legend
style supplies defaults to each chart, and export includes each chart
separately. To migrate an old group, delete `as_subplots=True`.

Pass the same events to both settings to draw markers and split average
lines at those events. Each setting can also be used on its own.

```python
events = {date(2026, 4, 1): "Pricing launch", date(2026, 5, 1): "Follow-up"}
plot = dnd.TimeSeriesPlot("Daily sales", x="date", y="sales",
                          average_lines="period", annotations=events,
                          reference_periods=events)

styled = (dnd.DateAnnotation(date(2026, 4, 1), "Pricing launch", position="bottom"),
          dnd.DatetimeAnnotation("2026-05-01T00:00:00", "Follow-up", vertical=True))
plot = dnd.TimeSeriesPlot("Daily sales", x="date", y="sales",
                          average_lines="period", annotations=styled,
                          reference_periods=styled)
```

Mappings use default marker styling. Reference periods use only timestamps
and labels from annotation objects. A date starts at midnight and the
boundary belongs to the new period. A reference start must align with the
chart grain and any rolling mean's source grain. Starts must be unique,
but labels can repeat. Markers can fall between buckets. Replace a previous
label-to-date mapping by putting the date or datetime first. Changing the
viewport leaves segment values and table rows unchanged.

Set `bar_label_orientation="horizontal"` or `"vertical"` on a plot with
`bar_labels` to use one angle for all its value labels. The default
`"auto"` lets Plotly choose. The same minimum readable size applies in
each mode.

## Group by numeric bands

Declare a reusable band when several displays or a dashboard filter need it.

```python
age = dnd.BinSpec(column="age", n=10)
dataset = dnd.Dataset("quotes.parquet", columns=(
    dnd.Column("age_band", age),
    dnd.Column("premium_band", dnd.BinSpec(
        "explicit", column="premium", edges=(0, 100, 250, 500),
        labels=("Under 100", "100–249", "250–500"), show_tails=False,
    )),
))
trend = dnd.TimeSeriesPlot("Quotes by age", x="quote_date", y="quotes", group_by="age_band")
age_filter = dnd.Filter("age_band", widget="multiselect")
```

For a band used by a single analysis, put the same column-bound spec in
`group_by`. Mix ordinary column names and specs in any order.

```python
bars = dnd.BarPlot("Channel by region and age", x="channel", y="quotes",
                   group_by=["region", age])
view = dnd.DataView("Age-band trend", dnd.QuerySpec(
    ("quotes", "sales", "conversion"), x="quote_date", grain="daily",
    group_by=("region", age),
))
trend = dnd.TimeSeriesPlot.from_view("Conversion", view, y="conversion")
```

The inline output is named `age_band`. Use that name in group selectors,
table columns, hover fields and nested bootstrap displays. Declare a named
column to make the band available to dashboard filters. Declare two named
columns with distinct names when you need two age bandings in a single
grouping.

Automatic edges on upfront sources stay fixed until the source or column
definition changes or data is refreshed. Bands on post-filter calculations
use the primary chart's shared reporting population. Reference periods keep
those band assignments, including assignments based on a post-filter rank.
Each reference aggregates its own segment of that population.

Use integer or `Decimal` edges when exact numeric comparisons matter.
Null and non-finite observations
receive a null band. With `show_tails=False`, observations outside the edges
also receive a null band and still contribute to metrics. Explicit axis
`bins=` settings retain their axis-specific behavior. See the
[binned grouping contract](dashboard-engine.md#binned-grouping-columns)
and [interval ordering rules](category-ordering.md#numeric-bands-as-grouping-columns).

## Share aggregated data across displays

Visible displays with compatible queries share an aggregate automatically. Use
a `DataView` when you want to declare a named query, control its calculation
bounds, or share a specific set of outputs across display types. Dashboard
filters select rows from the master dataset before aggregation. Use the
dashboard's metric definitions in every view.

```python
weekly = dnd.DataView(
    "weekly",
    dnd.QuerySpec(("quotes", "sales", "conversion"), x="quote_date",
                  grain="weekly", group_by=("channel",)),
)

dashboard = dnd.Dashboard(
    "Trading", dataset, metrics, filters=filters,
    plots=(
        dnd.BarPlot.from_view("Weekly sales", weekly, y="sales"),
        dnd.TimeSeriesPlot.from_view("Weekly conversion", weekly, y="conversion"),
        dnd.DataTable.from_view("Weekly results", weekly),
    ),
)
```

View-backed displays inherit the query's dimensions. A time series uses a
calendar view, an XY plot uses a view with an explicit x axis, and a KPI uses
an ungrouped view with no x axis. A table shows all output columns by default
and can select metric columns with `metrics=(...)`.

For categorical bars, use a query such as
`QuerySpec(("quotes", "sales"), x="channel", group_by=("product",))`.
`BarPlot.from_view("Quotes by channel", channels, y="quotes", max_categories=5, rank_by="sales")`
keeps the five channels with the highest sum of sales across products. The
sales column is used for ranking only. Omit `rank_by` to rank by the displayed
metric, or omit `max_categories` to show every category. Selected categories
keep their original order. Display constructors without a view use the
master dataset.

Set `TimeSeriesPlot.start` and `end` to zoom the x-axis. Either bound can be
used on its own, including on a view-backed plot. Zoom leaves the data points,
rolling values, references and plot-backed table intact. Apply a shared or
local date predicate to change which rows contribute, including to rolling
lookback. Set `QuerySpec.start` and `end` on an explicit view to control the
reporting buckets and endpoints while allowing earlier qualifying rolling
history.

## Custom display requests and results

Subclass `BasePlot` for Plotly or `BaseDisplay` for custom display output.
Dashboard rendering, standalone calls and report export use these hooks.

| Hook | Purpose |
|---|---|
| `data_requests(self, *, chart=True)` | Declare named requests. Return the primary requests for `chart=False` and include any presentation dependencies for `chart=True`. Return an empty mapping for a display with no data. |
| `prepare_data(self, results, metrics)` | Return the primary frame, including post-query transformations. Receives the primary results and metric registry. The default returns `None`. |
| `figure_from_data(self, frame, metrics)` | Build a Plotly figure from the prepared frame. Use `figure_from_results(self, frame, results, metrics)` if you need auxiliary inputs. |
| `render_from_results(self, frame, results, metrics, *, key=None)` | Present a native display or add dashboard-specific presentation. BasePlot provides the Streamlit chart. |
| `report_from_results(self, frame, results, metrics)` | Return `ReportSection` objects. BasePlot supplies the chart section. |

Use `Aggregate(QuerySpec(...))` for metric queries and
`operation("rows", ("x", "y"), ...)` for named engine operations. Both are
available from `duckndash`. The resolver applies dashboard predicates before
local predicates. Use `supports_scopes = False` for row and distribution
displays. Standalone calls still validate explicitly supplied predicates.
Treat received frames and results as read-only. Named aggregate results contain
projected Polars frames. Use
`results.queries[name]` for the effective projected QuerySpec. Build custom
Plotly styling in the figure hook. Built-in plots still apply their
`customise` callbacks.

`data(engine)`, `figure(engine)`, `render(engine)` and
`report_sections(engine)` remain caller-facing methods. Subclass overrides of
these execution methods now raise a migration error. Move engine calls into
request declarations and widget or report code into their presentation hooks.
For example, migrate a time series that overrode `data()` to scale quote counts
by moving the transformation into `prepare_data()`. The inherited request
still participates in automatic sharing.

```python
import duckndash as dnd
import polars as pl

class ScaledQuotes(dnd.TimeSeriesPlot):
    def prepare_data(self, results, metrics):
        frame = super().prepare_data(results, metrics)
        return frame.with_columns(pl.col("quotes") * 10)

plot = ScaledQuotes("Scaled quotes", x="quote_date", y="quotes", grain="weekly")
table = dnd.DataTable.from_plot("Scaled values", plot)
```

Time-series queries and exported tables contain observed period/group rows.
A row with qualifying source observations remains present when its metric
outputs are null or zero. Charts can add presentation-only gap points, and
rolling and reference calculations still account for calendar positions where
their definitions need them.

The plot, table and export use the prepared values. A selected table can resolve
the source plot's primary data while the chart is hidden. Chart-only references
and annotations may use their own requests. If a transformation should change
those values too, declare or present them accordingly. Bootstrap resolves its
source request first, then applies the same contract to the nested display on
the derived draws or summary population.

## Runnable recipes and source grains

| Script | Source and authored defaults | Examples to extend |
|---|---|---|
| [Trading](../trading_dashboard.py) | trading.parquet; all quotes | Ratios of sales/quotes; applied grain; time trends; breed one-way; channel table |
| [Competitors](../competitor_dashboard.py) | competitor_quotes.parquet; PondCompare, all tiers | Post-filter rank per monthly risk/site/tier, scoped competitor selection, monthly rank trend |
| [Demand](../demand_dashboard.py) | demand_evaluation.parquet; OOT, all covers | Column residual, model helper Brier, exact ROC, scatter and aggregate residual histogram |
| [Scenarios](../scenario_dashboard.py) | pricing_scenarios.parquet; all alternatives kept separate | Rowwise expected sales/premium, grouped totals and changes versus base |

These complete scripts are the executable recipes. For an example that needs
Silver specifically, select Silver and Apply filters; the preserved author default
for demand is all covers. For rank, select the comparison market first, then select
the competitor in the separate scoped Rank trend group. Clearing the scoped pick
pools remaining competitors; excluding it from the shared market yields null rank.

For full public signatures, formats and data-frame contracts see
[classes and usage](dashboard-engine.md). For source schemas and join hazards see
[Duck and Cover data](duck-and-cover-data.md).

## Populations before appearance

For Bayesian bootstrap uncertainty, define ordinary metrics and pass their names
to `BootstrapSpec`. `unit=None` samples source rows; `unit="customer_id"` shares
one customer weight across quotes and groups without reshaping the source.
`metrics.CountDistinct` provides the customer denominator when its column matches
the sampling unit. Request correlated metrics together; compare groups afterwards
with `result.compare(...)`. `BootstrapDisplay` adapts draws to existing histogram,
box and scatter plots, and `DataTable.from_plot` can show its summary view.
See [the bootstrap API and examples](../README.md#bayesian-bootstrap-uncertainty)
for exact compression, supported expressions and memory semantics.

Preparation SQL is for genuine source preparation. Reusable derived values belong
in columns. Upfront columns evaluate once conceptually over prepared rows;
post-filter columns evaluate over shared dashboard and display filters, including
reporting bounds. Scopes select metric inputs afterwards, without recalculating
post-filter ranks or statistics. Post-filter columns cannot be filters or rolling
inputs. Source/upfront rolling calculations preserve pre-reporting history.

For competitive rank, use the competitor starter: its shared insurer/site/tier/date
filters define the competitive market; the separate scoped competitor selector
chooses whose ranks to average. Include snapshot month in the rank partition so
repeat collections do not compete with historical prices. Ranking is per returned
product; insurers with multiple products per tier contribute multiple rows. Do not
describe this as cheapest-product-per-insurer or matched-panel ranking.

For demand residuals, the demand starter declares `Column("residual", "purchased -
prediction_gbm")` upfront, feeds it to HistogramPlot and uses model.BrierScore.
Keep product rows explicit: three rows represent each quote. A pooled product rate
is not quote conversion. Never use purchased-only costs or latent truth as features.

Trading is one quote attempt per row; sales/premium fields must not accidentally
filter out unsuccessful quotes from conversion denominators. Scenarios are three
mutually exclusive alternatives for each sampled quote: aggregate within scenario,
never sum all scenarios as one portfolio. See the starter comments for extensions.

Missing values are a metric choice: null_value=None retains NULL; null_value=0
supplies zero. There is no Dataset.missing_dates or additive flag. Rolling metrics
average period inputs, with independent base averages for derived sources. See
[rolling semantics and migration](rolling-metrics.md).

## Verification and errors

Check numerical results against direct DuckDB SQL at the same grain and population,
then render the app and exercise Apply/Clear and display selection. For rank, check
ties and cross-month independence, and verify that changing the scoped competitor
does not redefine ranks. For model metrics, compare non-null binary pairs.

For a row-level residual view with a bounded chart, use
`dnd.ScatterPlot("Residuals", x="prediction_gbm", y="residual", max_rows=20_000)`.
The cap samples filtered observations in DuckDB, with one shared sample for
all y series. A chart and its offline export indicate when rows were omitted.
The default `max_rows=None` shows every eligible observation. `data()` and
`DataTable.from_plot(...)` retain the full rows even when the chart is capped.
For an ordered row curve use
`dnd.LinePlot("Curve", x="prediction_gbm", y="residual", order_by="quote_id")`.
These preserve duplicate observations, omit null x and retain null y gaps. They
do not aggregate by x; use XYPlot/TimeSeriesPlot for aggregation. Both support
group_by and hover_columns. Line plots display every eligible row. Native histograms
remain aggregate-only even when fed a derived column. See the public-extension
section of the usage guide for a complete dataclass extension example.

ROCPlot supports a probability column or tuple and optional per-row weight. It
keeps every exact tied threshold, has per-model missing-pair exclusions and errors
for other invalid binary/probability/weight values. Single-class populations have
undefined AUC and a reason. Its primary table is thresholds; use plot.auc() and
plot.diagnostics() for auxiliary summaries. On the committed OOT/Silver population,
the exact SQL AUC agrees with the independent sklearn evaluation in the saved JSON.
Do not compare different populations as though their discrimination were identical.

## Customisation, errors and migration

For temporal metrics, fill defaults to activity: final replacements apply only
between a group's first/last observed reporting buckets. Select fill="all" to
extend fill to the calculation's full calendar where applicable. Scopes do not
redefine activity; zero observations
count and absent groups have no span. Rolling outputs are null outside the span,
even if their windows contain earlier observations; select fill="all" to retain
those tails. Pre-reporting history still contributes within the span.
Source replacements apply before rolling AVG; all-NULL windows remain NULL.

The same reference rules apply to fills and rolling metrics. Means include
all non-null source-period values, including zero fills. Rolling references
unwrap their source before selecting the calculation. In period mode a
rolling derived ratio uses the same ratio of totals as its source. In
mean mode it averages the source values at the reference grain. Hover
identifies the actual calculation, and labels extend inward at the endpoint
and follow legend toggles.

Prefer trace metadata to parsing labels: `(trace.meta or {}).get("metric")`
identifies an aggregated metric, `role` distinguishes reference/exposure/row/etc,
`source` identifies columns, and `group` maps grouping fields to values. customise
still runs last and can override colours or template explicitly. Plotly-native
exports outside Streamlit use native defaults, not the browser's resolved theme.

Move a row-level window expression previously attempted as Metric into a Column
at the appropriate stage, then aggregate its output with metrics.Mean etc. This
does not require editing preparation SQL. Upfront columns cannot depend on later
post-filter declarations. A rank calculated before filters is a different measure
from a post-filter rank; name and document the intended population.

General helpers are `metrics.Count/Sum/Mean` and binary helpers are
`metrics.model.BrierScore/Accuracy`; there is no basic namespace or ratio helper.
A DerivedMetric must reference a base aggregate or rolling metric through its
dependency chain. Numeric literals can appear in formulas, such as
`100 * sales / NULLIF(quotes, 0)`. Use a presentation setting for a fixed
target value.
Keep custom SQL for bespoke measures. Row-level ScatterPlot/LinePlot differ from
aggregating XYPlot/TimeSeriesPlot. Custom displays inherit BaseDisplay/BasePlot.

The runner displays expected configuration/data errors and logs unexpected errors.
Supply application-specific missing-data instructions. It preserves stop/rerun,
and replacing boilerplate does not change applied widget state or session engines.
Use a custom main when you need additional page orchestration; no CLI or process
launcher is added to the package.

Column errors identify duplicate names or unresolved dependencies. A post-filter
predicate or rolling input is rejected rather than silently changing the population.
An empty mean is null; use explicit null_value only if zero has a valid meaning.
Clarify ambiguous grains, weighting, competitive populations and denominators with
the author before interpreting an unfamiliar requirement.

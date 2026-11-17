# DuckNDash

Code-first analytical dashboards powered by DuckDB.

A code-first dashboard library: Parquet → DuckDB → Polars results → Plotly graph_objects → Streamlit.

```sh
uv sync --locked
uv run --locked streamlit run main.py
uv run --locked python -m unittest discover -s tests
```

The bundled demo contains synthetic daily pricing data. Regenerate it with `uv run python fixtures.py`.

See **[the v1 class and usage guide](docs/dashboard-engine.md)** for complete examples, filter behaviour, time semantics, bins and extension points. The example app in [main.py](main.py) uses XY, time-series, one-way, bar, histogram and box plots, independent filter groups and applied control groups.

For current project status, accepted decisions and remaining work, read [the handoff](docs/HANDOFF.md).

Start new dashboards with the [authoring manual](docs/authoring.md), including
column stages, metric helpers and the four runnable battle-test starters.

See the [future roadmap](docs/ROADMAP.md) for longer-term priorities. The initial
authoring manual now helps coding agents turn an author's specification into a
working DuckNDash dashboard using the Python API.

## Import convention

`dnd` is the planned common alias for DuckNDash:

```python
import duckndash as dnd

quotes = dnd.Metric("quotes", "SUM(quotes)")
```

The alias is optional. `import duckndash` and direct imports such as
`from duckndash import Metric` remain fully supported. The examples below keep
direct imports for lighter code without repeated prefixes.

## Minimal dashboard

```python
from duckndash import (
    Dashboard, Dataset, Metric, Filter, FilterGroup, TimeSeriesPlot, RollingMetric, CalendarWindow,
)

Dashboard(
    "Trading",
    Dataset("data/quotes.parquet"),
    metrics=(
        Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)",
               alias="Net income per quote", format=".2f"),
        RollingMetric("nipq", CalendarWindow(periods=28)),
    ),
    filters=(FilterGroup("Products", (Filter("product"),)),),
    plots=(TimeSeriesPlot("Rolling NIPQ", x="date", y=("nipq", "nipq_28d"), grain="daily"),),
).render()
```

All reading, filtering, binning and aggregation run in DuckDB. Polars holds final results and supplies Plotly series; project code does not import pandas. Streamlit currently installs pandas transitively.

For sales-only selections that preserve all quote denominators, see [scoped filters and derived metrics](docs/dashboard-engine.md#scoped-filters-and-derivedmetric-sales-selection-with-all-quotes).

For colours, lines and splines, axes, legends, value labels, and heatmaps, see the [plot styling examples](docs/plot-styling.md).

## Container

```sh
docker build -t duckndash .
docker run --rm -p 127.0.0.1:8080:8080 duckndash
```

The app accepts Cloud Run's `PORT` environment variable. This v1 reads bundled/local Parquet; it does not query BigQuery. `pricing.py` and its original plan fixtures remain as a separate legacy example and regression tests, outside the new engine.

## Current limits

Local paths/globs only, one prepared dataset, trusted author SQL, timezone-free calendar/timestamp resolution and one query at a time per dashboard session. Use UTC/business-date preparation SQL for timestamp inputs. Benchmark your own data before selecting production memory and concurrency settings; no claim of production validation across 1–20 GB is made.

## Analysis settings

Use `Control` variables in window parameters or `TimeSeriesPlot.grain`, and expose
those variables through `ControlGroup` objects in `Dashboard.controls`. Each group
has its own Apply button in the collapsible **Analysis settings** section above
the charts. Draft edits do not affect calculations or other groups.

`XYPlot` now requires an explicit x and aggregates by its values without calendar
bucketing. Use `TimeSeriesPlot` for dates, grain and reporting bounds. The former
plot `controls` option has been removed. See the guide for migration and examples.

## Plot groups and grids

Mix standalone plots and ordered `PlotGroup` objects in `Dashboard.plots`:

```python
from duckndash import PlotGroup, TimeSeriesPlot, OneWayPlot

plots = (
    PlotGroup("Trading", (
        TimeSeriesPlot("Quotes", y="quotes", x="date"),
        TimeSeriesPlot("Income", y="income", x="date"),
        OneWayPlot("Product", x="product", bar="quotes"),
    ), max_columns=2),
)
# Pass plots=plots to Dashboard.
```

Groups use Streamlit columns. Each row fills the width: five visible plots with
`max_columns=3` produce a row of three followed by a row of two equal-width plots.
Hiding individual plots repacks the group in author order. Empty groups disappear.
Standalone plots remain full width. See the guide for details.

## Bars and distributions

```python
from duckndash import BarPlot, HistogramPlot, BoxPlot, BinSpec

plots = (
    BarPlot("Quote volume by age", x="age", y="quotes", bins=BinSpec(n=10),
            group_by="product", stacked=False),
    HistogramPlot("Age distribution", x="age", group_by="product",
                  normalization="probability_density", marginal="box"),
    BoxPlot("Age by product", x="age", group_by="product"),
)
```

All three work standalone or inside PlotGroup. Bars aggregate a registered metric;
histograms count one finite numeric observation per source row (not quote weights).
Boxes use DuckDB quartiles and observed 1.5-IQR whiskers. Only bins and summary
statistics reach the browser; no samples, outlier points or native histogram traces.

Histogram density is `count / (group_count * bin_width)`, independently per group.
Explicit edges exclude observations outside their range; box margins still
summarise all eligible filtered observations. Automatic histogram tails use finite
source bounds. See the guide for bins, normalization and prepared-frame APIs.

## Heatmaps, tables, KPI cards and double lift

```python
from duckndash import HeatmapPlot, DataTable, ScenarioTable, KPICard, DoubleLiftPlot, QuerySpec

# Each display works standalone or inside PlotGroup.
HeatmapPlot("NIPQ by age and channel", x="age", y="channel", z="nipq",
            x_bins=BinSpec(n=5), rank_by="quotes", hover_metrics=("quotes",))
DataTable("Weekly trading", query=QuerySpec(("quotes", "nipq"), grain="weekly", x="date"))
DataTable.from_plot("Rolling values", rolling_trend)
ScenarioTable("Models versus base", scenario_column="rating_version", base="current",
              metrics=("quotes", "nipq"), group_by="product")
KPICard("Total quotes", metric="quotes")
DoubleLiftPlot("Paired models", actual="observed_rate", base_prediction="current_prediction",
               candidate_prediction="candidate_prediction", exposure="exposure")
```

The sidebar now selects **Displays**. Every plot also exposes `data(engine, filters)`
for its primary Polars result, so a table can reuse a hidden source plot's data.
Independent tables/KPIs share compatible query batches. Heatmaps aggregate original
rows after mapping both axes. Scenario comparisons preserve null grouping keys.
Double lift uses paired per-unit predictions, exposure-weighted means and tied
score blocks; it reports exclusions and unknown exposure separately. It supports
ratio or difference ranking without automatic calibration or pairing.

See the [usage guide](docs/dashboard-engine.md#analytical-displays-and-plot-data)
for APIs, formatting, diagnostics and limitations. The demo's paired predictions
are illustrative preparation-SQL columns. The separate Duck and Cover suite below
is now available, with standalone dashboard starters described below.

## Time-series enhancements

Time axes are explicit: use `TimeSeriesPlot(..., x="date")` or
`QuerySpec(..., x="date", grain="weekly")`. Dataset has no `time_column`.
For overall totals, use a range Predicate on the intended date column rather
than QuerySpec start/end. See [the migration guide](docs/explicit-time-axes.md).

`RollingMetric` averages period metric values with SQL `AVG`: zeros count,
NULLs are ignored, and all-NULL windows remain NULL. A seven-week window uses
weekly values, including current partial weeks; gaps do not invalidate the window
or cause it to reach further back. Derived sources average their base dependencies
independently before evaluating their formula graph. Define a pure Metric with a
ratio expression to average period ratios instead.

Missing-value settings belong to metrics: `null_value=None` preserves missing
periods; `null_value=0` supplies zero inputs before rolling. Dataset.missing_dates,
additive and RollingMetric aggregation/null_value have been removed. See the
[rolling specification and migration guide](docs/rolling-metrics.md).

```python
from duckndash import DateAnnotation, DatetimeAnnotation, DurationWindow

TimeSeriesPlot("Conversion", x="event_time", y="conversion", grain="minute",
               average_lines=True,
               annotations=(DateAnnotation("2026-11-13", "Rating update"),
                            DatetimeAnnotation("2026-11-13 14:30:00.250", "Deployment")))
RollingMetric("failures", DurationWindow(minutes=5), name="failures_5min")
Filter("event_time", widget="datetime_range")
```

Intraday x must be a prepared timezone-free timestamp. New grains are second,
minute and hourly; datetime endpoints are exact/inclusive and dates cover whole
days. Duration windows use (endpoint-duration, endpoint], preserving history.
Overall reference lines recalculate unwindowed source metrics over the reporting
population, including scopes. Duration parameters accept
applied Controls. Annotations are presentation only and do not change query keys.

Metrics now default to `fill="activity"`: replacements stay between the first and
last observed display buckets per group. Use `fill="all"` to retain full-axis
filling. Rolling outputs also stop
at activity boundaries, even when earlier observations remain in the window.
Pre-reporting history still contributes inside the activity span, and fill values
never enter intermediate expressions.

Use `average_lines="mean"` for mean source-period volume, `"overall"` for reporting
totals/ratios, or a per-metric mapping. `True` keeps its overall meaning. Mean
references unwrap rolling dependencies, use the selected grain and include every
non-null final period value, including replacements. Labels extend inward and
toggle with their series. See the guide for migration and null semantics.

Second-level completion yields 86,400 points/day/group. Authors choose ranges and
prepare timezones; there is no automatic sampling or point limit. The demo uses
an explicitly bounded first-day intraday example. See the guide for precision,
coverage, prepared-frame APIs and datetime filter behaviour.

## Duck and Cover data suite

A separate data-only build is available under `data/duck_and_cover/`:

- **Trading:** 300,000 complete three-cover quote attempts with correlated duck
  risks, repeat quotes, MDD, pricing changes and mutually exclusive outcomes.
- **Competitors:** 3,000 fixed risks across three sites for 18 months; 3,833,072
  returned product offers plus complete response/underwriting truth.
- **Demand evaluation:** 900,000 product rows with actual logistic and histogram
  GBM probabilities, chronological splits and training-only preprocessing.
- **Pricing scenarios:** 30,000 paired OOT quotes across base/up/down offers
  (90,000 rows), scored through the latent joint choice process.

Events, keyed latent truth, fitted models, reference metrics, schemas, hashes and
validation reports accompany the data. The data-generation build left existing
fixtures/demo and DuckNDash analytical/plot functionality unchanged. The generation-only dependency group
keeps scikit-learn out of runtime dependencies.

```sh
uv sync --locked --group generation
uv run --locked --group generation python scripts/generate_duck_and_cover.py
uv run --locked --group generation python scripts/generate_duck_and_cover.py --validate-only
uv run --locked --group generation python -m unittest discover -s tests
```

The first generation command refuses existing generated files; use a new output
directory or explicit `--overwrite` to regenerate. The full default suite passes
211 validation checks. See [schemas, generation and reproduction instructions](docs/duck-and-cover-data.md)
for all output paths, model limitations, grain/join hazards and full-suite content
comparison via `--compare-to`.

## Duck and Cover dashboard starters

Four standalone scripts provide editable examples for the four main datasets.
Run one command from the repository root:

| Script / command | Starting examples |
|---|---|
| `uv run --locked streamlit run trading_dashboard.py` | Quote/sales metrics, conversion trends, breed one-way and channel summary |
| `uv run --locked streamlit run competitor_dashboard.py` | Monthly insurer prices, offer distributions and tier summary |
| `uv run --locked streamlit run demand_dashboard.py` | Actual/predicted purchase rates, Brier scores and logistic-versus-GBM double lift |
| `uv run --locked streamlit run scenario_dashboard.py` | Expected conversion/profit and changes versus base prices |

Each script has its own `build_dashboard()`, metrics, plots and extension comments;
edit these definitions to build out your analysis. Trading includes an applied
grain control; filter groups use Apply/Clear. Display selection repacks plot groups.
The existing `main.py` demo remains available. Run separate apps on different ports
with `--server.port 8502` etc. No generation dependencies or model fitting are needed
to view the committed data.

Competitors starts on PondCompare/all tiers and describes **returned product offers**,
not response rates or a matched insurer panel. Demand starts on OOT/all covers;
clearing those filters pools product rows, not quote conversion. Scenario queries
keep alternatives separate so three scenarios are never added into one sales or
profit total. Supporting panel, truth and event files are extension inputs rather
than separate starter dashboards. All paths resolve relative to each script.

The starters now demonstrate Column stages, metric helpers, filtered competitive
ranks, public BaseDisplay/BasePlot extensions, row-level ScatterPlot/LinePlot,
exact ROCPlot/AUC and `dnd.run(build_dashboard, ...)`. The competitor selector for
rank is scoped after shared market filters; it does not redefine the rank population.
The [authoring manual](docs/authoring.md) explains the distinction and links the
complete API/data-frame contracts. Standard Streamlit theme examples are under
examples/themes; no separate styling or CLI system is introduced.

## Local Python environment

The project targets Python 3.12 (`.python-version` and `pyproject.toml`). Use uv's
persistent managed interpreter rather than an interpreter unpacked under `/tmp`:

```sh
uv python install 3.12
uv sync --locked
```

If an existing `.venv` points to a missing or incomplete interpreter, recreate it
and restore the exact locked dependencies (this replaces the virtual environment,
not project source files):

```sh
uv python install 3.12
uv venv --clear --managed-python --python 3.12
uv sync --locked
```

On 12 November 2026, the local environment was rebuilt because its interpreter
under `/tmp/pricing-python` had lost its standard library. The repaired `.venv`
uses uv's persistent managed Python 3.12.12. No dependency or lockfile changes
were needed. The current suite has 168 tests with the optional generation group
enabled, including ten data-generation tests. Tests cover general functionality
using controlled fixtures; the four dataset dashboards are flexible author
examples, and their plot selections, widget keys and output shapes are not test
contracts. The million-row
benchmark verifies fixed/control result equivalence, connection/cache reuse and
bounded histogram/box, heatmap and double-lift payloads.
Streamlit startup and its local health endpoint were also verified.

OneWayPlot uses `display_others=True` for Other visibility. Bind it to a checkbox
Control in an applied ControlGroup to expose the setting; plots no longer create
their own Show Other checkbox. The demo shares this setting across one-way plots.

## Import migration

The working product name is DuckNDash; its Python module and project metadata name
are `duckndash`. Update imports from `from dashboard_engine import Dashboard` to
`from duckndash import Dashboard` (and submodules such as `duckndash.models`).
There is no compatibility shim. Public classes and the usage-guide path are unchanged.
This internal rename does not introduce packaging/publishing or establish name ownership.

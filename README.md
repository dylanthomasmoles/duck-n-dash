# DuckNDash

Code-first analytical dashboards powered by DuckDB.

A code-first dashboard library: Parquet → DuckDB → Polars results → Plotly graph_objects → Streamlit.

## First dashboard

In a new project, install DuckNDash from a GitHub Release. Use the wheel URL
copied from the release assets.

```sh
uv init --python 3.12
uv python pin 3.12
uv add "<GitHub Release wheel URL>"
```

Save this as `dashboard.py`. It creates a demo Parquet file on first run.

```python
from datetime import date
from pathlib import Path

import polars as pl

import duckndash as dnd


def build_dashboard():
    path = Path(__file__).with_name("demo_quotes.parquet")
    if not path.exists():
        pl.DataFrame({
            "day": [date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 2)],
            "channel": ["Direct", "Partner", "Direct"],
            "sold": [1, 1, 0],
        }).write_parquet(path)

    dataset = dnd.Dataset(str(path))
    metrics = (
        dnd.Metric("quotes", "COUNT(*)", "Quotes", ",.0f"),
        dnd.Metric("sales", "SUM(sold)", "Sales", ",.0f"),
    )
    quote_count = dnd.KPICard("Quote count", "quotes")
    sales_count = dnd.KPICard("Sales count", "sales")
    trend = dnd.TimeSeriesPlot("Quotes by day", x="day", y="quotes", grain="daily")

    return dnd.Dashboard(
        "Trading", dataset, metrics,
        filters=dnd.FilterGroup("channel", dnd.Filter("channel"), title="Channel"),
        layout=(
            dnd.Row(quote_count, sales_count),
            dnd.Markdown("Each row in the source represents one quote."),
            trend,
        ),
    )


dnd.run(build_dashboard)
```

```sh
uv run streamlit run dashboard.py
```

The page starts with **3 quotes** and **2 sales**. Select **Direct** in the
sidebar and click **Apply filters** to see **2 quotes** and **1 sale**. Move
`trend` above the Markdown line to move the chart above the explanation.
See the [trading layout example](examples/page_layout.py) for a fuller page.

## Develop from a checkout

```sh
uv sync --locked
uv run --locked streamlit run main.py
uv run --locked --group dashboard --group generation python -m unittest discover -s tests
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

All reading, filtering, binning and aggregation run in DuckDB. Polars holds final results and supplies Plotly series; project code does not import pandas. Streamlit currently installs pandas transitively.

For sales-only selections that preserve all quote denominators, see [scoped filters and derived metrics](docs/dashboard-engine.md#scoped-filters-and-derivedmetric-sales-selection-with-all-quotes).

For colours, lines and splines, axes, legends, value labels, and heatmaps, see the [plot styling examples](docs/plot-styling.md).

## Container

```sh
docker build -t duckndash .
docker run --rm -p 127.0.0.1:8080:8080 duckndash
```

The app accepts Cloud Run's `PORT` environment variable. This v1 reads bundled/local Parquet; it does not query BigQuery. `pricing.py` and its original plan fixtures remain as a separate legacy example and regression tests, outside the new engine.

## Build release artifacts

```sh
uv build --no-sources
```

Upload the resulting wheel and source distribution from `dist/` to the GitHub
Release whose tag matches the package version. To install from source, use
`uv add "git+<public repository URL>" --tag <release tag>`. A Git install fetches
repository source, while the release wheel downloads only the built library.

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
uv run --locked --group dashboard --group generation python -m unittest discover -s tests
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

## Bayesian bootstrap uncertainty

Bootstrap existing metrics jointly across any number of groups. Each draw uses
the same observation weights for every metric, preserving relationships such as
`average_premium * conversion == premium_per_quote`.

```python
spec = dnd.BootstrapSpec(
    metrics=("conversion", "average_premium", "premium_per_quote"),
    group_by="pricing_model",
    draws=5_000,
    seed=42,
)
result = engine.bayesian_bootstrap(spec, filters=())
result.draws       # draw, pricing_model, conversion, average_premium, premium_per_quote
result.observed    # ordinary unweighted values per group, without presentation fills
result.summary()   # metric, observed, median, lower, upper, valid_draws, plus group keys

delta = result.compare(
    baseline={"pricing_model": "A"},
    comparison={"pricing_model": "B"},
)
delta.summary()    # also includes probability_positive = P(B > A)
```

Comparisons reuse draws and calculate B minus A. `relative=True` calculates
`B / A - 1`; zero baselines produce nulls. Credible bounds are equal-tail
intervals, defaulting to 95%; change them with `summary(level=0.90)`.
For a joint question, filter matching draw rows, for example
`delta.draws.select(((pl.col("conversion") > 0) &
(pl.col("premium_per_quote") > 0)).mean())` when both metrics have valid draws.
Separate requests are not guaranteed to share draw weights: request all metrics
and groups needed for a joint analysis together.

### Customer sampling from quote rows

Set `unit="customer_id"` to assign one random weight to a customer, shared by all
their quotes and every group in which they appear. The engine constructs customer
contributions internally; the input remains one row per quote.

```python
metrics = (
    dnd.metrics.CountDistinct("customers", "customer_id"),
    dnd.metrics.Sum("sales", "sold"),       # numeric 0/1; cast booleans in Metric SQL
    dnd.metrics.Sum("premium", "written_premium"),
    dnd.DerivedMetric("conversion", "sales / NULLIF(customers, 0)"),
    dnd.DerivedMetric("average_premium", "premium / NULLIF(sales, 0)"),
    dnd.DerivedMetric("premium_per_customer", "premium / NULLIF(customers, 0)"),
)
spec = dnd.BootstrapSpec(
    ("conversion", "average_premium", "premium_per_customer"),
    unit="customer_id", group_by="pricing_model",
)
```

With at most one sale per customer in each reported population, `sales/customers`
is customer conversion. Otherwise it is sales per customer and can exceed one.
The corresponding identity uses premium **per customer**, rather than per quote.
Add `COUNT(*)` as a separate base metric to calculate premium per quote with the
same customer weights.

`unit=None` (default) samples rows independently. Composite keys are supported
with `unit=("household_id", "customer_id")`. Null unit identifiers are rejected.
`COUNT(DISTINCT column)` is supported only when `column` matches a declared
single-column sampling unit. Its weighted interpretation counts each eligible
unit once, rather than counting positive-weight identifiers literally.

### Reuse existing displays

```python
uncertainty = dnd.BootstrapDisplay(
    "Conversion uncertainty", spec,
    dnd.HistogramPlot("Conversion", x="conversion", group_by="pricing_model",
                      normalization="probability_density"),
)
joint = dnd.BootstrapDisplay(
    "Joint uncertainty", spec,
    dnd.ScatterPlot("Joint uncertainty", x="conversion", y="average_premium",
                    group_by="pricing_model", hover_columns="draw"),
)
summary = dnd.DataTable.from_plot(
    "Credible intervals",
    dnd.BootstrapDisplay("Summary source", spec, uncertainty.display, view="summary"),
)
```

Place these displays in a dashboard like other displays. The adapter also accepts
`baseline`, `comparison`, `relative` and `level`. Existing box plots work as well.
Dashboard filters select original observations before sampling, including metric
filter scopes; nested display filters select columns of the resulting draw or
summary frame. `DuckDBEngine.from_frame(frame, metrics=())` can also query an owned
in-memory result snapshot directly; close it with a context manager.

### Supported metrics, compression and limits

Supported base aggregates are `COUNT`, `SUM`, `AVG`, and sampling-unit distinct
counts, including aggregate `FILTER` and existing metric scopes. Scalar formulas
and `DerivedMetric` dependencies are evaluated on the weighted aggregates.
Rolling metrics, windows, subqueries and other aggregates fail explicitly.
SQL null eligibility is retained. Undefined/nonfinite results remain null even
if a metric has a presentation `null_value`; summaries exclude invalid draws and
report valid counts. A metric with no valid draws has null summary statistics.

The engine groups identical complete sampling-unit contribution vectors, including
their contributions to every group. A component representing `m` identical units
receives a `Gamma(m, 1)` weight; normalized components therefore have the exact
aggregated Dirichlet distribution. Non-buyers often collapse to one component per
membership pattern; different premiums remain distinct. No rounding or binning
is applied. Set `compression="none"` to disable this optimisation.

Group totals are scaled to each group's observed number of sampling units. This
conditions on observed customer/row counts and does not model future volume.
Shared units retain dependence across groups. Bootstrap uncertainty only covers
observed outcomes and does not establish causal effects between groups.

Contribution tables and draws are cached separately. `working_memory_mb=64`
bounds estimated batched simulation arrays, **not** total process memory, DuckDB
preparation, cached contribution storage, plotting payloads or retained draws.
Draw storage grows with groups × metrics × draws. Diagnostics report sampling
units, unique vectors, compression ratio, batch size, estimated batch bytes and
invalid draws. Benchmarks:

```sh
uv run --locked python scripts/benchmark_bootstrap.py --rows 1000000 --draws 1000
uv run --locked python scripts/benchmark_bootstrap.py --dataset trading --draws 1000
```

Public frequency-weighted input, approximate compression and ranking helpers are
not included. The draw frame remains available for downstream analyses.

## Local Python environment

DuckNDash requires Python 3.12 or later. The compatibility workflow tests Python
3.12 through 3.15. The checkout and Docker image default to Python 3.12.
Use uv's persistent managed interpreter for local development:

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

### Share an offline report

In the dashboard sidebar, choose **Generate report**, then **Download HTML**.
Open the downloaded file in a browser; charts retain hover, zoom, and legend
interaction without a server or internet connection. Use its **Print / Save as PDF**
button and select **Save as PDF**, with A4 landscape paper.

Reports include selected displays in dashboard order, complete output tables,
applied filters (including scopes), analysis settings, and a timestamp. They preserve the configured app theme, using the viewer’s reported light/dark
mode, including configured chart palettes, backgrounds, text colors, and font
settings. Browser-injected CSS and remote font files are not embedded. Enable
**Background graphics** in the print dialog to retain backgrounds in the PDF. Unsubmitted filter/settings changes and
browser-only chart zoom, legend visibility, and table sorting are not captured.
Changing the applied state, display selection, or refreshing data clears the old
download; generate a fresh report afterward. Report files contain the data needed
by their included displays, so review the selected displays before sharing.

Custom `BaseDisplay` extensions can implement
`report_sections(self, engine, filters=())`, returning a sequence of `ReportSection`
objects imported from `duckndash`. Supported kinds are `chart` (Plotly figure JSON),
`table` (`(headers, rows)` of display strings), and `kpi` (a display string).
For example, `return (ReportSection(self.name, 'kpi', 'Ready'),)`.
Charts and tables derived from built-in displays are supported automatically.
A selected custom display without export support produces a clear error rather
than an incomplete report. `ReportSnapshot` and `duckndash.reports.to_html()` also
allow HTML rendering without Streamlit.

For bar/one-way ordering, category selection, and numeric bin tails, see the
[category customization guide](docs/category-ordering.md).

# DuckNDash — project handoff

## Completed build: DuckNDash rename

On 14 November 2026 the project name was agreed as **DuckNDash**, with the tagline
“Code-first analytical dashboards powered by DuckDB.” The Python module and
virtual distribution/project name are now `duckndash`; no DB suffix is appended.
The agreed [rename plan](duckndash-rename-plan.md) is implemented and verified.

Import convention: `dnd` is the planned common optional alias (`import duckndash
as dnd`). Plain `import duckndash` and direct symbol imports remain supported;
existing examples retain direct imports for lighter code. This is a documentation
convention, not a separate package/module or a required migration.

- Renamed the module directory to duckndash/ without a dashboard_engine shim.
  All 31 top-level exports, six module filenames/contents and relative imports
  were preserved; only callers' import paths changed.
- Updated main.py, scripts, tests and embedded AppTest snippets, demo branding
  (page title/dashboard heading DuckNDash), associated widget/session keys,
  active README/guide imports and Docker COPY/image-tag examples.
- pyproject.toml and uv.lock now identify the virtual root as duckndash 0.1.0.
  uv tooling updated the lock; all dependency versions/sources, Python constraints
  and the existing no-build-system setup remain unchanged.
- The repository/workspace directory, class names (including DuckDBEngine and
  Dashboard), datasets, SQL/internal prefixes and docs/dashboard-engine.md path
  are unchanged. Local README/handoff edits and the rename plan were preserved.
- Verified uv sync --locked; all 100 tests pass through the standard uv command.
  The million-row benchmark passes all existing checks (including 120 second-level
  traffic points, 84 heatmap cells, ten lift buckets and cache reuse).
- Verified every export and submodule import under duckndash, matching original
  module hashes and dependency records; the old module is not importable. Active
  code/config searches contain no old imports/project identity.
- Smoke-tested uv run --locked streamlit run main.py with a local health endpoint
  (HTTP 200/ok); stopped the temporary server afterwards. AppTests also execute
  the actual demo. Docker is unavailable locally: COPY was inspected, but no
  container build/startup was verified.

This was an internal rename, not installable-package/release work. No publishing,
Git tag or commit was made. Availability/trademark checks have not been performed;
DuckNDash remains a working title, not a claim of registry-name ownership.
The next broader phase remains realistic synthetic datasets and battle testing.

### Current module architecture

- `duckndash.models`: data/metric/window/query definitions, annotations and controls.
- `duckndash.engine`: DuckDBEngine analytical execution and session-local caches.
- `duckndash.plots`: independent Plotly figure/data wrappers.
- `duckndash.displays`: DataTable, ScenarioTable and KPICard.
- `duckndash.ui`: Dashboard, PlotGroup, FilterGroup and ControlGroup orchestration.
- `duckndash.__init__`: unchanged public exports under the new import name.

Current checkpoint: 14 November 2026. The agreed controls and plot-split phase
and subsequent Streamlit plot-group layouts, distribution plots and analytical displays have been implemented. The user has authorised project changes, environment repairs
and documentation updates; the earlier discussion-only instruction no longer
applies. Further feature work should follow the user's next request.

## Current state

- `Control` and `ControlGroup` expose author variables through independent Apply
  forms in a collapsed Analysis settings section above the charts. Filters remain
  separate. There is no custom control-value or combination-validation framework;
  concrete model/engine checks remain.
- Supported widgets: selectbox, multiselect, number, text and checkbox. Control
  references configure calendar periods/units, numeric window width and display
  grain. Configurable rolling metrics require explicit stable names.
- `TimeSeriesPlot` owns calendar grain and reporting bounds; default grain is
  daily. `XYPlot` requires explicit x and performs overall aggregation. The old
  plot `controls` property is removed. OneWayPlot keeps its existing behaviour.
- Applied metric changes update the session engine in place. The connection,
  prepared views, metadata and bounded caches survive. Full metric-registry cache
  fingerprints prevent stale results and allow switching back to retained results.
  Changes can still cause unrelated queries to miss cache; finer caching is deferred.
- Author definitions are copied during resolution. Viewer settings and engines
  remain per session. Invalid applied settings can be corrected without rebuilding
  the engine; no analytical rollback is implemented.
- The demo and usage guide show the new API. The pre-existing age-versus-quotes
  test plot remains in main.py. Existing README and handoff content was retained.
- `PlotGroup(name, plots, max_columns=2, title=None)` now provides Streamlit grids.
  Dashboard.plots can mix groups and standalone plots. Visible members repack in
  author order; each row fills its width, including incomplete rows. Empty groups
  disappear. Individual plot selection, widget keys and cross-group query batching
  are preserved. Nested groups are not supported.
- Generic figures and Cloud Run/deployment changes remain deferred.

## Completed build: bar, histogram and box plots

The agreed implementation and test specification is retained in
[plot-distributions-plan.md](plot-distributions-plan.md), now marked implemented.
The pre-existing handoff notes and plan were preserved and updated for completion.

- Independent BarPlot, HistogramPlot and BoxPlot wrappers are exported and work
  standalone or in PlotGroup. New plots appear in the runnable demo, including
  grouped bars, density histograms with box margins and standalone summaries.
- BarPlot reuses one-way aggregation for scopes, derived metrics, bins, sparse
  groups, category ranking and Other/Missing identities. Stacks use relative mode
  so negative metric values remain below zero.
- DuckDB histogram counts and box summaries exclude null/non-finite x values,
  retain null groups and reject scoped predicates. Histogram density normalizes
  each group's in-range counts by its count total and actual finite bin widths.
  Automatic tails use source min/max; explicit ranges exclude outside values.
- Box quartiles are continuous; whiskers are observed extrema inside inclusive
  1.5-IQR bounds. Margins reuse summary/trace helpers without wrapper inheritance,
  include eligible observations outside explicit histogram edges and share group
  colours, legends and numeric axes. Only bins/statistics reach Plotly; no samples.
- Distribution caches use column/filter/group/bin settings, independent of metric
  definitions. Refresh/source changes invalidate them. Hidden plots do not query,
  and existing XY/time-series batching is unchanged.
- All 73 tests pass. The million-row benchmark verifies population totals, cache
  reuse and payload bounds: 84 histogram rows, seven box rows and roughly 22 KB
  for the combined marginal figure. See the guide for timings and semantics.

KDE, violins and native Plotly histograms remain excluded. Generic figures,
packaging and deployment remain deferred. Private Git installation with tagged
releases is the preferred future packaging route. No new release was committed
or tagged as part of this implementation.

## Completed build: analytical displays

The implementation specification is retained in
[analytical-displays-plan.md](analytical-displays-plan.md), now marked implemented.
Existing local handoff/plan content and the previous main.py edits were preserved.

- Exported HeatmapPlot, DataTable, ScenarioTable, KPICard and DoubleLiftPlot.
  All work in Dashboard/PlotGroup. Sidebar selection is now **Displays**, with
  existing names/keys and hidden-display query suppression retained.
- Heatmaps map both factors before row-level metric aggregation. Each axis uses
  stable bins, explicit levels or independent pooled category ranking (requiring
  rank_by). Other/Missing identities, scopes, derived ratios and sparse gaps are
  retained; hover includes supporting metrics.
- Every plot exposes data(), and DataTable.from_plot resolves controls/filters
  without rendering its source. Only the primary frame is displayed, excluding
  shared-bar/marginal auxiliary frames and double-lift diagnostics.
- Independent tables and overall KPI cards participate in compatible QuerySpec
  batching. Arrow-backed Streamlit tables retain numeric values and metadata
  formatting; scenario tables render metric sections for heterogeneous units.
- Scenario tables align grouped metric aggregates to a named base with null-safe
  keys. Missing bases remain null, zero bases give null relative differences,
  and negative bases retain their sign. No deduplication or significance tests.
- Double lift uses paired numeric per-unit source columns with optional positive
  exposure, ratio/difference ranking and indivisible score-block midpoint buckets.
  DoubleLiftResult contains bucket aggregates plus row/exposure diagnostics;
  unknown/non-finite exposure is reported separately. No calibration or pairing.
- Heatmap/scenario/KPI results depend on resolved metric definitions; double-lift
  results are metric independent. Session-local caches and refresh behaviour remain.
- The demo retains derived NIPQ, the three local age test plots, the side-by-side
  filter Apply/Clear buttons and existing grids. It adds mixed analytical displays
  and illustrative paired predictions via preparation SQL.
- All 86 tests pass. The million-row benchmark verifies heatmap and double-lift
  totals, weighted means, cache reuse and aggregate-only payloads: 84 heatmap cells
  (~13 KB), ten lift buckets (~11 KB). See the usage guide for timing/limitations.

## Completed build: time-series enhancements

The agreed 13 November builder specification is retained in
[time-series-enhancements-plan.md](time-series-enhancements-plan.md), implemented
on 14 November. Existing local handoff edits and the plan were preserved.

- Exported immutable DateAnnotation and DatetimeAnnotation with separate strict
  date/timestamp contracts, timezone-free values, coordinate merging and clipping.
  Markers remain grain independent and do not affect primary query keys.
- TimeSeriesPlot.average_lines recomputes each metric/group from reporting-period
  rows, recursively removing rolling wrappers, preserving scopes and using plot x
  as the population axis. Labels/solid lines use matching series colours and
  legend groups; null/all-null references are omitted and singletons only labelled.
- Engine reporting bounds are shared by primary queries, references and clipping.
  Date bounds cover whole days; datetime bounds preserve exact instants even for
  coarse grains. Intraday second/minute/hourly buckets preserve midnight crossings
  and native nanosecond boundaries. No timezone conversion or point limits.
- DurationWindow supports seconds/minutes/hours (fixed or applied Control), with
  (endpoint-duration, endpoint] membership, source metadata/scopes, history and
  alternate-column cohort semantics. Calendar/numeric windows remain unchanged.
  Unknown duration completeness is declared-unit bucket coverage, not ingestion proof.
- Filter datetime_range uses paired ISO text inputs, outward-rounded source defaults,
  unrestricted blank endpoints and independent validation/Apply/Clear. date_range
  retains whole-day selection. Tables/data() expose primary results only.
- The demo retains derived NIPQ, local test plots, filter button layout, existing
  displays and controls. It adds illustrative annotations, references and a bounded
  first-day intraday/duration example using preparation SQL, not a new fixture wave.
- All 100 tests pass. The extended million-row benchmark verifies 120 second-level
  traffic points, totals, duration boundaries, reference ratios and cache reuse;
  its primary intraday query took about 0.49 s locally. See the usage guide for
  exact precision/coverage rules and prepared-figure reporting_bounds.

Realistic synthetic data generation and battle testing across datasets/objectives
are the next phase. Generic figures, packaging and deployment remain deferred.

## Environment and validation

The old `.venv` referenced a temporary Python under `/tmp/pricing-python` whose
standard library was missing. It was backed up outside the project, and `.venv`
was recreated from `uv.lock` with Python 3.12.12 installed in uv's persistent
managed location (`~/.local/share/uv/python`). No dependency or lockfile changes
were required. README documents normal setup and environment recovery.

Validation uses the normal project commands:

```sh
uv sync --locked
uv run --locked python -m unittest discover -s tests
uv run --locked python scripts/benchmark.py --rows 1000000
uv run --locked streamlit run main.py
```

The test suite contains 100 passing tests, covering control resolution/widgets,
independent group application, session isolation, error recovery, engine lifetime,
cache reuse, distributions, grid visibility, two-factor aggregates, tables/KPIs,
scenario alignment, double-lift ties/exclusions/conservation and existing behaviour. The million-row benchmark passes
fixed/control equivalence with floating-point tolerance and verifies same-connection
window updates and cached switch-back. Timings and limitations are in the guide.
Streamlit startup and its local health endpoint were also verified, and the
smoke-test server was stopped afterwards. Docker is still unavailable locally,
so no container build has been verified.

## First-day checkpoint (historical)

The remaining first-day notes record the original design and roadmap discussion.
Old dashboard_engine module paths below are historical pre-rename references;
use the current duckndash architecture above.
Where they mention the old XYPlot API or discussion-only status, the current
checkpoint above and updated usage guide take precedence.

## Start here

Read these files, in order:

1. [README.md](../README.md): setup, minimal example and deployment notes.
2. [dashboard-engine.md](dashboard-engine.md): class guide, analytical semantics, examples, styling, scopes, grouping and rolling windows.
3. [main.py](../main.py): the current runnable demonstration; inspect local edits before changing it.

The repository is the source of truth for the implementation. This handoff records intent and accepted decisions; it does not replace checking current code. A new chat should explicitly read these files rather than assume the previous conversation is available.

## Goal and architecture

A lightweight, code-first Streamlit dashboarding engine for pricing and trading teams. Authors configure reusable Python objects and retain access to Plotly graph_objects for customisation.

Pipeline: local Parquet → DuckDB reading/filtering/aggregation → Polars result dataframes → Plotly figures → Streamlit.

- One analytical backend: DuckDB. Polars is a result container, not a second query backend.
- No project-authored pandas processing or direct pandas dependency; Streamlit still installs pandas transitively.
- One prepared analytical dataset per dashboard, optionally defined with preparation SQL over Parquet.
- Dataset.time_column is a default, not the only date column permitted.
- The former pricing/BigQuery example remains as legacy code, outside the new engine. Do not treat it as the intended architecture for new features.

Implementation modules (historical pre-rename paths):

- `dashboard_engine/models.py`: Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow, NumericWindow, Predicate, QuerySpec and BinSpec.
- `dashboard_engine/engine.py`: DuckDB execution, dependency resolution, parameter binding, metadata/result caches, bins, categorical ranking and grouped/rolling aggregation.
- `dashboard_engine/plots.py`: independent XYPlot and OneWayPlot convenience wrappers over Plotly, plus shared layout helpers.
- `dashboard_engine/ui.py`: Filter, FilterGroup and Dashboard; widget/application state and compatible XY query batching.

## Accepted API and analytical decisions

### Metrics and filters

- Metric formulas are trusted aggregate SQL authored by developers. DerivedMetric combines registered metric names.
- Ratios are recalculated from totals at every aggregation/window: SUM(numerator) / SUM(denominator), not averages of period ratios.
- Shared filters restrict every metric's population. Named scope filters apply only inside base metrics with matching scopes; scope names have no built-in meaning or hierarchy.
- Example: an unrestricted shared clicked-product filter plus a Home selection in a clicked scope gives Home clicks / all quotes. Applying a shared clicked-product filter instead changes the denominator population too.
- Independent clicked/sold scopes are sufficient for now. Hierarchical scopes were explicitly deferred.
- Filter display names use `label`. The redundant Filter.alias was removed; Metric.alias remains.
- Multiselect widgets start empty and empty means unrestricted. A programmatic Predicate with an empty `in` tuple is still an explicit no-match condition.
- Source-derived filter options and bin edges are stable/cached, not cascaded after filter changes.
- Filter groups have independent Apply and Clear buttons. Clear immediately clears that group's draft/applied state while preserving other groups.
- `slider` is the draggable numeric range. `numeric_range` is paired min/max text inputs, initially populated from source bounds (or author defaults), with source-range hints. Cleared text endpoints are unrestricted.
- A single Filter, list or tuple is accepted by FilterGroup; a single FilterGroup, list or tuple is accepted by Dashboard.filters.

### Plots

- Every plot requires a unique, nonempty name across both plot types; hidden plots are also validated. Duplicate names produce a configuration error.
- XYPlot is a working name; renaming it was explicitly deferred.
- Authors specify `x`, `y`, grouping and display grain directly; XYPlot constructs QuerySpec internally.
- OneWayPlot uses `x`, `y` and `bar`. Both wrappers accept one y metric name or a collection, expose figure()/figure_from_data(), and return go.Figure.
- Both remain independent Plotly wrappers. Do not introduce inheritance or make one call the other simply to share rendering code.
- `customise(fig)` is the accepted styling extension point. The guide documents scatter, lines, markers, splines, trace selectors and layout changes.
- Compatible visible XY requests combine metric selections into one query result, reused by the individual figures. Hidden plots do not query.
- One-way grouping supports model/version/species comparisons. Bars and lines are calculated per grouping combination, with aligned categories/bins and gaps for absent combinations.
- `shared_bars=True` displays one pooled background bar series while retaining grouped lines. Shared bars are recalculated from source rows, not summed group ratios. Overall does not automatically mean distinct quotes when source records repeat across versions.

### One-way factors

- Categorical defaults: all levels up to 20; otherwise pooled top 20 by the filtered bar metric, plus Other. Descending metric order, deterministic label tie-breaking, Other last.
- Explicit levels/order override automatic category selection. Unlisted categories combine into Other, which can be hidden.
- Groups share selection/order; Other is reaggregated from original rows independently within each group.
- Numeric factors support equal-width interior bins plus tails outside the central 98%, quantile bins, or explicit edges/labels.
- Integer labels are readable ranges such as 21-26 and 75+; continuous labels retain precise boundaries.

### Rolling metrics — latest feature

```python
nipq = Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)",
              alias="NIPQ", format=".2f")
smoothed = RollingMetric(nipq, CalendarWindow(), alias="NIPQ · 7DMA")
# Generated name: nipq_7d
```

- RollingMetric accepts a normal/derived metric instance or a registered name. Instance sources register automatically; named dependencies of a derived source must be registered separately.
- CalendarWindow defaults: days=7, weeks=4, months=3, years=2. Override with `periods=`; optionally specify `column=`.
- Calendar windows include the current period and preceding N−1 periods, through the evaluation date. Weeks start Monday. Three months at 15 March starts 1 January. Missing rows never extend windows.
- NumericWindow selects an inclusive numeric-distance interval [x-width, x], not a row count or accumulated quantity.
- Calculation windows are independent of display grain. Plot controls change display grain only.
- Rolling windows preserve pre-reporting history. Alternate date columns are supported; the guide explains reporting bounds versus shared cohort filters.
- Formatting, null replacement and additive behaviour inherit from the source. Source filter scopes are retained. Final null replacements are not rolled as observations.
- Raw metrics, multiple rolling variants and derived expressions combining them can be queried together. Dependency cycles and rolling a rolling metric are rejected.
- Rolling metrics require ordered XY queries; one-way category/bin aggregation rejects them.
- Plot-wide and QuerySpec rolling_days/rolling_periods arguments were removed. Migrate to RollingMetric definitions.
- The demo includes normal NIPQ as lines+markers and 7DMA as a spline without markers, with separate legend toggles. Preserve this use case.

## Validation and practical limits

```sh
uv sync --locked
uv run --locked streamlit run main.py
uv run --locked python -m unittest discover -s tests
uv run python scripts/benchmark.py --rows 1000000
```

- Last verified after RollingMetric implementation: 49 tests passed. Later local edits may require revalidation.
- Tests cover aggregation, filters/scopes, UI application/reset, query reuse, grouped one-way comparisons, shared bars, rolling windows, multiple date columns and figure styles.
- The migrated one-million-row benchmark completed successfully. An earlier synthetic ~1 GB benchmark is documented; it is not a production guarantee for the latest implementation or for 1–20 GB real workloads.
- Caches and connection resources are per session; total memory grows with viewers. Cache limits are entry counts, not byte limits.
- Rolling queries use correlated aggregate subqueries; assess actual plans/performance for representative cardinalities, windows and concurrency.
- Local Parquet paths/globs only; no built-in remote ingestion. Automatic version tracking covers declared paths, not undeclared files referenced by preparation SQL.
- Date calculations use calendar dates. Prepare business dates/timezones explicitly when starting from timestamps.
- Docker configuration was updated, but Docker was unavailable during initial development, so no container build was verified then.

At handoff creation, `git status --short` showed an existing modification to `main.py`. Preserve and inspect it; do not assume all changes are committed or overwrite it from this summary.

## Roadmap discussion — not an implementation queue

No next milestone has been selected. Useful topics to prioritise with the user:

- Which pricing/trading questions the next plot templates should answer.
- Real-data validation, representative performance and memory/concurrency limits.
- Dashboard layout/navigation, author ergonomics and viewer interactions.
- Packaging, dependency cleanup, deployment and operational readiness.
- Metadata, metric lineage, schema validation and clearer author-facing errors.

Do not implement these merely because they appear here. Discuss intended outcomes and trade-offs first, and record accepted decisions in repository documentation.

## Suggested opening message for a new chat

> This is the roadmap discussion for our code-first dashboard engine after its first day of development. Read docs/HANDOFF.md, README.md and docs/dashboard-engine.md, then inspect the current implementation as needed. Preserve existing local edits. Help me explore and prioritise what comes next. Discussion only: do not modify repository files or start implementation unless I explicitly ask.


## Follow-up implementation — 12 November 2026

The next phase adds Control/ControlGroup analysis variables with independent Apply
forms above the charts; see the guide's Controls section. TimeSeriesPlot now owns
calendar grain/reporting bounds, and XYPlot requires explicit x with overall
aggregation. Plot-owned `controls` was removed. Resolved metric changes preserve
the session engine and cache entries. Generic figures, grids and deployment work
remain deferred. Earlier API descriptions in this first-day checkpoint are
historical; use the updated guide and code for current interfaces.

Initial follow-up validation used a temporary environment; the project .venv
was subsequently repaired as described in the current checkpoint above. All 57
tests also pass through the normal project uv command. The one-million-row benchmark passed fixed/control result equivalence
and connection/cache reuse checks. See the guide for timings and limitations.

Double-lift follow-up: muted grey exposure bars now sit behind the three mean
lines, with exposure on the left axis and means on the right. Without an exposure
column the bars show row counts. This reuses existing bucket data without extra
queries or analytical changes.

One-way follow-up: `display_others=True` replaces the plot-level `show_other` and
`other_control` settings. It accepts a boolean or Control; there is no per-plot
checkbox. The demo exposes a shared checkbox in the Display ControlGroup, applied
with Apply settings. Shared bars and plot-derived tables respect the same value.
Engine.one_way and the other plot types retain their show_other interfaces.

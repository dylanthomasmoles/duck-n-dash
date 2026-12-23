# Reuse daily aggregates for period average lines

Builder handoff · Baseline `bc51499` · Proposed work

## Goal and release gate

On a dashboard with six compatible daily charts, turning on eligible period
averages should add **zero source scans** to the shared primary query, including
when the chart has several reference periods. Authors keep their existing plot
definitions. Preserve results across dashboard, standalone figures and reports.

Start with daily derived metrics built from additive inputs. Deliver the cache
path and segmented batching as separately reviewable changes. Keep the existing
source calculation as the correctness oracle and fallback. No changes to Plotly,
layout callables, public modes, axis limits or rolling windows.

## Evidence and scope

In a synthetic five-million-row test, five groups over 180 days produced 900
daily rows. Three base charts showed quotes, sales and premium. Three derived
charts showed conversion, premium per policy and premium per quote.

| Derived references only, median of five runs | Current | In-memory prototype |
|---|---:|---:|
| Whole period, combined | 40.3 ms | 0.44 ms |
| Five intervals, separate requests per derived chart | 421.5 ms | 0.68 ms |

The prototype used simple Polars sums and floating-point division. Values
matched within 1e-10 relative and absolute tolerance and output types matched
on this fixture. These timings exclude the primary query, figure construction
and delivery. They establish feasibility for these ratios only. Measure the
production implementation independently. The client dashboard was unavailable.
A single shared reference query can cause one pause. Repeated stalls between
charts need separate confirmation from the timings below.

## Behaviour to preserve

Use `models.reference_modes` as the only mode resolver. True selects period
semantics. Base metrics still use the existing mean of period values. Explicit
mean on derived metrics still averages their individual bucket values. Period
on derived metrics evaluates the formula once over totals for the relevant
population. A rolling line references its underlying unwindowed metric.

For example, two days with premiums 300 and 2,100 and policy counts 1 and 5
give daily prices 300 and 420. Mean is 360. Period is 2,400 / 6 = 400.
Include zero-sales days, all-null inputs and zero denominators in tests.
Follow the authored formula and existing fill policy in each case.

## Proposed flow

```text
Visible charts → ViewResults.plan → one compatible primary query
                                      ↓
                         CachedQuery with raw daily inputs
                                      ↓
                   Resolve reference modes and boundaries
                         ├─ mean → existing mean path
                         └─ period → check each dependency graph
                              ├─ eligible → total by group and interval
                              │             → evaluate derived formula
                              └─ remainder → shared existing source calculation
                                      ↓
                    Merge and project each chart's references
                                      ↓
                         Dashboard / standalone / report
```

## 1. Establish a failing regression and a baseline

Use the existing test and benchmark infrastructure. Compare the same six charts
with averages off, mean, period, and period with four aligned boundaries.
Exercise first load, Apply a new filter, return to the original cached selection
and enabling averages on an already rendered selection. Repeat with only the
three ratios visible and with a mix of supported and unsupported formulas.

Count primary queries, reference source queries, bounds lookups and physical
source scan operators separately. A DuckDB expression over an in-memory frame
is allowed. An API call alone does not establish a Parquet scan. Capture plans
in a separate profiling run so profiling overhead stays out of timings.
Record the source-backed outputs using a fresh engine without matching daily
cache entries. Keep this comparison available to tests without a public flag.

## 2. Retain the inputs the primary query already computed

In `duckndash/engine.py`, inspect `_compile_time(cache_inputs=True)`.
The compiler already registers base aggregates in `references`, including
dependencies of derived metrics. The hidden input projection currently iterates
over requested metrics and retains selected raw inputs for filled base outputs.
A chart requesting only a ratio can therefore lose both operands.

* Reuse an existing raw output when safe. Otherwise project each required,
  already-computed eligible operand once under `cached_metrics.input_name`.
  Keep its DuckDB type and definition in `CachedQuery`. Make hidden dependencies
  discoverable even when absent from the displayed metric names. Keep them out
  of public results, hover data, exports and display projections.
* Keep this bounded to eligible dependencies. Avoid a second aggregation or a
  separate query to populate the cache. Measure the extra cached bytes and
  primary execution time with averages disabled. Prefer retaining already
  computed inputs so a subsequent toggle can reuse the warm selection.
* Start with one matching cached frame that proves coverage. Never align
  unrelated frames by row position. Preserve exact and superset reuse,
  invalidation, locking and existing cache limits.

## 3. Compute eligible references before doing any source work

Add a small internal helper alongside the cached metric logic. Call it from
both `time_series_averages` and `time_series_reference_periods` before resolving
source bounds or constructing any unnecessary per-segment population.
Keep `_overall_references` available for remaining metrics. Preserve existing
reference cache hits and cross-grain reuse of previously computed final totals.

* Match the original primary query shape, dataset version, metric definitions,
  axis, grain, groups, bins, effective filters, reporting bounds and population.
  For segmented requests match the parent query, then slice its buckets.
  A plot viewport never selects the reference population.
* Resolve nested dependencies through the existing metric AST. Begin with
  ordinary COUNT(*), COUNT(column) and SUM(column) with proven compatible
  arithmetic. Check the full AST. SUM(x) + 1, DISTINCT, arbitrary SQL,
  non-deterministic expressions and averages of averages are ineligible.
  Initially use the source path for scoped filters, excluded grouping keys,
  post-filter calculations or other shapes whose equivalence is unproven.
* Sum raw counts and sums by group and interval. Preserve COUNT zero versus
  SUM null, null group keys, sparse groups, original type widths and decimal
  scale. Restore DuckDB types before arithmetic and check the reaggregation
  result type, since SUM of counts can widen. Follow `cached_metrics.py` for
  type restoration. Avoid universal casts to float. Evaluate the original
  derived expression with existing DuckDB semantics, including NULLIF, casts,
  nested formulas and final fill. Never sum filled display values or daily ratios.
* Reuse the current boundary validation and segment metadata. Assign buckets
  to half-open intervals in one pass where practical. Preserve first/last
  clipping, omitted empty intervals, exact boundary membership, group ordering
  and labels. Use partial edge buckets only when the primary covers precisely
  the requested rows. Fall back if an interval cuts through a cached bucket.
* Return resolved values and unresolved names. Batch the unresolved subset,
  then merge using existing null-safe alignment and requested column order.
  Missing inputs, evictions and uncertain semantics are ordinary misses.
  Do not suppress formula errors. A cached calculation must never require
  a source MIN/MAX lookup merely to construct its cache key.

Illustrative calculation for a supported ratio, with types omitted for clarity:

```sql
SELECT channel, segment,
       SUM(raw_premium) / NULLIF(SUM(raw_policies), 0) AS per_policy
FROM cached_daily_inputs
GROUP BY channel, segment
```

## 4. Batch remaining segmented requests

In `duckndash/views.py`, `ViewResults.plan` and `_references` already combine
ordinary averages. Extend that pattern to `time_series_reference_periods`.
Group compatible requests by effective non-metric query shape, resolved mode
and normalized boundaries. Include labels in the key unless rebuilding each
chart's labels separately. Preserve each chart's original segment tuples,
metric order and mixed-mode behaviour. Reuse the existing engine segment loop
for source fallbacks. One compatible aggregate per populated interval is
sufficient. Avoid a new SQL planner or a second cache hierarchy.

Mirror the existing optional-batch OOM handling, including failure memory
and retrying the original smaller requests. Ensure a retry cannot keep
requesting the failed batch. Propagate failures of an individual request.

## Verification and handback

Extend `tests/test_average_line_modes.py`, `tests/test_fill_references.py`,
`tests/test_cached_metrics.py` and `tests/test_data_views.py` as appropriate.

| Scenario | Expected result |
|---|---|
| Eligible six charts, first load or new selection | Same primary work as averages off, zero additional source or bounds scans |
| Derived-only charts, warm toggle, cached return with entries resident | Hidden inputs available, zero additional source scans for references |
| Four boundaries, three eligible ratios | All five intervals served from daily inputs, no per-chart source work |
| Three compatible unsupported ratios | One shared source aggregate for the whole period or at most one per populated interval, count bounds separately |
| Mixed, incompatible, evicted or changed inputs | Only valid results reused, correct fallback and no stale values |
| Optional combined query runs out of memory | Smaller requests succeed with equivalent results |

Compare against source for values, schema, nulls, missing groups, ordering,
segment metadata and plotted labels. Test empty selections, nullable counts,
nonzero fills, integer and decimal arithmetic, floating-point tolerance, partial
dates, exact timestamps, rolling wrappers, differing filter scopes, bins,
changed metric definitions and changed data. Check standalone, explicit views,
implicit views, dashboard and report parity. Retain existing mean and intraday
regressions. Run the full suite.

Publish reproducible commands, fixture definition, versions, before/after
counts, median timings after warm-up, cache footprint and peak memory. Include
time to first and last chart and per-chart gaps alongside reference-only time.
If scans disappear but charts still arrive slowly, report where the remaining
time is spent. Keep further rendering changes separate from this work.

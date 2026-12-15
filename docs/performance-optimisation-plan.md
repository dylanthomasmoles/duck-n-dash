# DuckNDash performance optimisation handover

Base the work on `4fddb82` or its current descendant. The external review was
written against `0143567`. Preserve the existing shared display planner,
session-local engines, result reuse, scoped filters, rolling semantics, and
batch memory fallback. See the [project handoff](HANDOFF.md) for the existing
baseline and the [authoring guide](authoring.md) for the public contracts.

## Baseline and priorities

These local smoke checks establish what to investigate. Use controlled runs
for before-and-after performance claims.

| Observation on `4fddb82` | Decision |
| --- | --- |
| Trading resolved its dataset manifest 29 times on first load and 23 times on an unchanged rerun. | Implement one manifest resolution per dashboard render. |
| Demand returned to a cached selection with roughly 23.9 MB of Plotly JSON and about 200 ms of server time, with zero measured DuckDB API calls. | Prototype a bounded scatter chart before adding more query-planning machinery. |
| In a DuckDB 2.0.0 micro-test, wrapped and native timestamp comparisons returned the same values and read the same row groups. Both read 1 of 62 groups on ordered Parquet and 9 of 62 on shuffled Parquet. | Benchmark the actual engine SQL before adding a native temporal predicate path. |

## 1. Implement and verify

1. **PERF-01 · Measure the current workload.** Extend
   [benchmark_dashboard.py](../scripts/benchmark_dashboard.py). Report first
   load, Apply new filters, return to a cached selection, first rolling and
   mean-reference toggles, and export where the fixture supports them.
   Keep Trading and Demand as the starting dashboards. Add small fixtures
   for many files and selectively filtered, ordered versus shuffled Parquet.
   Use the existing DuckDB thread and memory defaults. Emit machine-readable
   results with exact commands, fixture configuration, software versions,
   sample count, medians, and peak RSS. Run each compared configuration in
   a fresh process for RSS. Add p95 only with enough samples to interpret it.
   Measure planning, manifest resolutions, cache outcomes, batch fallbacks,
   materialization including conversion where inseparable, figure construction,
   serialization, chart bytes, and server wall time. Report physical scan
   operators, row groups, and available row counts separately from SQL API
   call counts. Keep profiled runs separate from latency samples.
2. **PERF-01 · Add runtime explain.** Extend
   `engine.explain(spec, *, analyze=False)`. The default retains the current
   SQL, parameters and plan response. `analyze=True` executes the compiled
   source-backed query and returns its runtime JSON plan in the same response
   structure. Use the existing binding and population paths. Document that
   this profiles the source query even when an ordinary request could use
   the result cache. Use the locked DuckDB version's profile fields and
   report unavailable metrics as unavailable.
3. **PERF-02 · Reuse the manifest for one render.** Resolve the file list and
   metadata once per dashboard render, including cold engine construction
   and explicit Refresh. Derive the version and source registration from
   the same manifest. Use one `stat()` call per file and preserve the
   documented `Dataset.version()` result shape. Scope reuse to that render,
   including sidebar metadata, selected displays, and report export. Clear
   render state on exit or exception. Preserve automatic freshness checks
   for standalone calls and force rebuilding on explicit Refresh.
4. **PERF-03 · Skip redundant scalar bounds work.** Return already-known
   bounds after existing axis and bound validation when both endpoints are
   available. Preserve the current behavior for open endpoints, empty
   populations, and reporting history. Leave the temporal predicate
   compiler and internal bounds CTE unchanged in this slice.

**Acceptance.** Verify exactly one manifest resolution for cold and unchanged
dashboard runs, and cover added, removed, and replaced files, explicit Refresh,
frame-backed engines, standalone freshness, and exception cleanup. Verify
zero scalar bounds scans when both endpoints are supplied and parity for
bounded, open and empty cases. Check that default explain stays compatible
and runtime explain reports materialized operator statistics. Retain the
**1 / 1 / 0** source-backed aggregate sequence for the compatible-series
fixture, zero extra export work for resolved inputs, and existing OOM fallback.

## 2. Run targeted experiments

Run these after the measurement slice. Keep prototypes out of the public API
until the stated decision criteria are met. Record each experiment's result,
including cases with no gain.

| Order | Experiment | Decision to advance |
| --- | --- | --- |
| 1 | **PERF-06 · Sample Demand scatter.** Compare full resolution with an opt-in 20,000-point cap. Sample rows in DuckDB after filters and before Polars transfer. Preserve row alignment for groups and hover columns. Use a reproducible seeded selection for the same fixture and query, and include sample settings in the cache key. Mark sampled charts and export the same figure. Preserve full-resolution standalone data, plot-backed tables, and analytical inputs. The current resolver prepares primary data before chart-only requests. Ensure the sampled chart path resolves the sample without first loading the full primary frame. Exclude lines, WebGL changes, and density plots from this prototype. | Advance an optional ScatterPlot cap if it materially reduces payload and browser/server cost, preserves raw-data and export contracts, and leaves default charts at full resolution. Compare browser render and interaction times separately from AppTest timings. |
| 2 | **PERF-03 · Test native timestamp comparisons.** Compare actual wrapped and native predicates through the prepared view on ordered and shuffled Parquet. Use selective and broad ranges and inspect the runtime plans. Cover DATE and supported timestamp precisions, nanosecond endpoints, open bounds, inclusive end dates, scoped predicates, and rolling history. Preserve the existing path wherever exact behavior is uncertain. | Advance only for query shapes with analytical parity and a repeatable pruning or latency improvement. |
| 3 | **PERF-05 · Measure cache retention.** Measure logical retained bytes and process RSS over repeated selections and concurrent sessions. Include raw rows, cached aggregate sidecars, and bootstrap contributions and draws. Describe how estimates account for shared buffers. | If retained cache entries drive pressure, prototype one opt-in estimated-byte LRU budget alongside the entry cap. Return oversized values without retaining them. Check eviction, source invalidation, result reuse, and RSS before choosing any default. |
| 4 | **PERF-04 · Compare prepared native storage.** Compare the current Parquet view, date-ordered Parquet, and a native prepared DuckDB table. Add native raw materialization only if necessary to separate decoding cost from preparation cost. Measure initialization, sorting, uncached interactions, refresh, disk usage, peak RSS, and concurrent sessions. Keep post-filter expressions dynamic and compare results over schema changes and refreshed manifests. | Advance an opt-in only if a representative session recovers the import/sort cost and concurrency fits the deployment budget. Report break-even uncached interactions. Keep Parquet as the default. Shared persistent snapshots and automatic storage selection need separate designs. |

## 3. Defer until profiles justify the work

- **PERF-07 · Cross-grain batching.** Prototype `GROUPING SETS` when profiles
  show repeated compatible ordinary aggregates. Begin with overall and
  categorical levels, use `GROUPING_ID` to separate rollups from real null
  groups, and retain the OOM fallback. Separately ranked categories need
  their own eligibility rules.
- **PERF-08 · Temporal rollups.** The current engine already reuses aligned
  rolling inputs and compatible mean references, and public time-series
  results contain observed rows. Revisit finer-grain cache reuse if grain
  changes are expensive. Restrict the first prototype to mergeable aggregate
  inputs with compatible populations and bucket coverage. Keep ratios of
  totals distinct from period means. Measure internal calendar expansion
  before considering limits.
- **PERF-09 · Shared populations.** Revisit when traces show repeated, expensive
  preparation or post-filter calculation after existing batching. Preserve
  distinct reporting, scoped, and rolling-history populations.
- **PERF-10 · Strategy selection.** Keep the deterministic planner until at
  least two alternatives have repeatable wins on different workload shapes.

## Builder delivery

Implement section 1, run the full suite and the million-row benchmark, then
run the experiments in section 2. For each experiment, publish the command,
workload, baseline and candidate results, correctness check, and ship or defer
recommendation. Update [HANDOFF.md](HANDOFF.md) with verified results. A
performance change is ready to ship when it preserves analytical output and
improves the target workload without an unacceptable cold, warm, or memory
trade-off.

References: [DuckDB profiling](https://duckdb.org/docs/2.0/dev/profiling),
[Parquet and native storage](https://duckdb.org/docs/2.0/guides/performance/file_formats),
and [GROUPING SETS](https://duckdb.org/docs/2.0/sql/query_syntax/grouping_sets).

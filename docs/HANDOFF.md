# DuckNDash — project handoff

## Vertical annotation line length

Implemented the [vertical annotation plan](vertical-annotation-width-plan.md)
against `2e75456`. This supersedes the vertical sizing guidance below.
For both annotation models, an explicit `max_width` limits line length in
pixels including padding **before rotation**. Existing explicit vertical
settings therefore change how far the text extends vertically. Unspecified
limits, horizontal labels, merging and validation are unchanged. See the
[authoring example](authoring.md).

Only event fitting in `duckndash/plots/aggregate.py` changed at runtime.
The renderer preserves the ordinary cards’ fitted margins and measures the
tallest vertical override on each side. Additional space is shared in
proportion to unmet height, reserving one third of the original data height
or 120 px, whichever is larger, where possible. With no spare height it
uses the existing outside budgets. The final margins use actual fitted
sizes. Inside overrides can use the remaining height less the 3 px offset.
The rotated block still has the original horizontal space for columns.
Average-line direction, reference calculations and query planning are unchanged.

### Verification and screenshots

The 600 px single-event reproduction previously broke “New pricing model
introduced” into six vertical lines at the top and three at the other
positions with `max_width=220`. It now fits on one line at all four positions.
The outside card uses 213 px including padding plus a 3 px offset.

Chrome 159 checks covered the live Streamlit dashboard and its downloaded
HTML in light and dark themes. The 840 px chart below uses all four positions
simultaneously. The remaining data area measured 256 px. The two-column
PlotGroup retained 232 px for data on the 600 px chart and 126 px on the
360 px chart. The latter wrapped inside text and shortened outside text.
The report reproduced the line breaks at narrow and wide viewport sizes.
Legend hide/restore and report print preparation passed in both themes.

| Before at 220 px | After at 220 px |
|---|---|
| ![Original rotated columns](images/vertical-annotation-before.png) | ![All four labels on single vertical lines](images/vertical-annotation-after.png) |

[Narrow PlotGroup and constrained height](images/vertical-annotation-group.png) ·
[Downloaded report](images/vertical-annotation-report.png)

The height safeguards protect the data area but do not detect collisions.
In browser checks, inside labels crossed series and a bottom label overlapped
an axis tick on the short chart. A top label near the left edge could also
overlap the chart title. Choose a different position or a shorter limit
where the surrounding chart is crowded.

`.venv/bin/python -m unittest discover -s tests` passed **357 tests**.
The 28 chart follow-up tests cover both models, each position, short and
excessive limits, manual breaks and markup, merged widths, proportional
allocation in both orders, ordinary cards and compact fallback. Standalone,
AppTest and snapshot annotation geometry agreed, with no additional
materializations on warm standalone and export calls. The existing 90%
placement and 1 / 1 / 0 period-query regressions passed.

## Annotation widths and average-line placement

[Implementation plan](annotation-width-and-average-placement-plan.md) against
`adff22f`. Two local changes are available for separate review.

- `a8b1964` replaces the responsive 180 px estimate and fixed-width calculation.
  A card faces right when its clipped anchor is at or before 90% of the visible
  time span, and left after that. Integer nanoseconds keep equality exact.
  All groups, metrics and segments share the primary extent. An automatic axis
  expanded for events uses its reporting range. An explicit endpoint wins,
  and a partial viewport uses the primary extent at its open end. Single-point
  fallback, date versus datetime ends, batched shapes and customization order
  are unchanged. Pixel width still sizes the rounded path.
- `cb613e3` added keyword-only `max_width` to both event models. For the
  current vertical line-length rule see the section above. Defaults remain 72 px
  inside and original right margin plus 64 px outside. Events at the same
  instant with matching position and rotation merge in authored order using
  the smallest explicit width. Existing height caps, markup, hover and compact
  fallback apply. Reference periods ignore styling. See [authoring](authoring.md).

### Verification

`.venv/bin/python -m unittest discover -s tests` passed **352 tests**.
The focused chart and time-series modules passed 23 and 15 tests respectively.
Coverage includes exact 90% and a one-microsecond viewport change, late
singletons, clipped segments, explicit views, annotation-expanded axes,
label-length independence, all four event positions, rotation, merged limits,
invalid inputs, tiny widths and dashboard/report geometry.

The same two-series Parquet fixture on `adff22f` and the new build produced
one planned primary Parquet scan and one existing reporting-bounds scan for
events. The three segment means read cached data. A second standalone figure
and subsequent snapshot required zero additional scans. Counts include
DuckDB relation plans for both frame materialization and bounds fetches.
The six-chart period regression still verifies 1 / 1 / 0 source scans across
load, Apply and cached return. No query, cache, report or legend code changed.

Chrome 159 rendered a standalone HTML figure, the Streamlit dashboard and
downloaded interactive reports. Dashboard and report checks passed in light
and dark themes, including legend hide/restore for the series, reference
lines and cards together. Print preparation completed. The fixture spans
100 days from January 1 to April 11 at midnight, with splits on days 90 and
94. Both series face right at 90% (890 and 1,250) and left at 94% (540 and
1,020). The same event text wraps to four lines at 72 px and fits on one
line at 220 px.

**Observed limitation.** At 90%, the 1,250 label extended 10.5 px past the
326 px PlotGroup plot area and 14.5 px past the 286 px narrow report plot
area. Plotly clipped the trailing digits. It fit on the wide charts. The
shorter 890 label also faced right. Direction is fixed at figure construction
and does not adapt to resizing or interactive zoom. A large event width can
crowd narrow plots. The axis is never padded to accommodate these labels.

[Wide standalone chart](images/annotation-width-standalone.png) ·
[Narrow PlotGroup](images/annotation-width-group.png) ·
[Wide report](images/annotation-width-report.png) ·
[Narrow report](images/annotation-width-narrow-report.png)

## Period average reuse

[Plan](period-average-reuse-plan.md). Implementation baseline `bc51499`.
`2aca609` adds the failing regressions and benchmark, `40aef34` reuses
daily aggregates and `05ed50c` batches segmented requests in ViewResults.
No author changes are required.

The primary query retains already-computed raw additive inputs once, including
operands hidden by a ratio-only projection. A matching daily cache entry must
cover all inputs of a reused calculation. The engine groups its observed buckets
by the original keys and aligned half-open interval, restores DuckDB types
(including BIGINT counts, HUGEINT and decimal sums), evaluates the original
unwindowed expression and applies final fill. No implicit bounds scan is needed
to key the final result. The existing grain-independent result cache, mode
resolver, mean calculation, source fallback and cache limits remain in use.

The resolver shares requests by effective query shape, resolved mode, boundary
instants and labels, then restores each chart’s original endpoints and columns.
An optional batch that runs out of memory retries the smaller requests and
remembers the failed combination. An individual failure propagates.

### Reproduction and parity

Run on `2aca609` and `05ed50c` from the checkout root in the same environment.

```sh
PYTHONPATH=. .venv/bin/python scripts/benchmark_period_averages.py --rows 5000000 --runs 5
.venv/bin/python -m unittest discover -s tests -p test_period_reuse.py
.venv/bin/python -m unittest discover -s tests
.venv/bin/python scripts/benchmark.py --rows 1000000
```

macOS arm64, Python 3.12.12, DuckDB 2.0.0 (two engine threads),
Polars 2.1.0, PyArrow 26.0.1, sqlglot 30.31.0 and Streamlit 1.67.0.
One deterministic Parquet file, 180 days × five groups, 900 daily rows.
Apply selects band A, then clearing it returns to all rows. Six charts show
quote counts, summed sales and premium, conversion, price per sale and premium
per quote. Ratios uses the last three only. Mixed uses conversion and two
ratios dependent on distinct customers. Four boundaries at 36-day intervals.
The toggle enables period lines on the resident selection after returning.
Each case has a separate warm-up with runtime EXPLAIN ANALYZE JSON, then
five unprofiled AppTest runs with a fresh dashboard session per run.

All 39 sets of parsed Plotly figures had identical sorted JSON digests before
and after. Fresh-engine source comparisons check values, schema, group order,
nulls and interval metadata, with 1e-10 relative and absolute float tolerance.
Tests include partial timestamps, nanosecond boundary membership, decimal and
integer arithmetic, fills, rolling wrappers, inline bins, changed data and
definitions, eviction, scoped filters, OOM retry and explicit/implicit report
parity. The full suite passed (346 tests) and the million-row smoke benchmark
passed (47.3 ms primary, 0.2 ms cached).

### Source work and timing

Counts are primary / reference aggregate / bounds queries, followed by actual
Parquet scan operators from the separate runtime plans. In-memory DuckDB
queries over Arrow do not count as Parquet reads. Cold and Apply counts agreed.

| Charts and mode | Cold or Apply before → after | Scans before → after | Return scans | Toggle scans |
|---|---|---|---|---|
| All cases, off or mean | 1/0/0 → 1/0/0 | 1 → 1 | 0 → 0 | — |
| Six or ratios, period | 1/1/1 → 1/0/0 | 3 → 1 | 0 → 0 | 2 → 0 |
| Six, five intervals | 1/15/2 → 1/0/0 | 18 → 1 | 16 → 0 | — |
| Ratios, five intervals | 1/15/2 → 1/0/0 | 18 → 1 | 0 → 0 | — |
| Mixed, period | 1/1/1 → 1/1/1 | 3 → 3 | 0 → 0 | 2 → 2 |
| Mixed, five intervals | 1/15/2 → 1/5/2 | 18 → 8 | 0 → 0 | — |

The old six-chart segmented run evicted the initial primary and needed one
primary and 15 reference aggregates on return. Three unsupported formulas in
the regression now share five source aggregates, one per populated interval.

Median milliseconds before → after. Rerun includes dashboard work. Reference
time sums the resolver’s reference operations only.

| Case | Cold rerun | Apply rerun | Cached rerun | Cold references | Apply references |
|---|---:|---:|---:|---:|---:|
| six off | 160.19 → 167.22 | 90.60 → 93.23 | 40.57 → 41.27 | 0.00 → 0.00 | 0.00 → 0.00 |
| six mean | 177.30 → 183.29 | 108.06 → 110.03 | 55.40 → 55.77 | 3.12 → 3.18 | 3.01 → 3.05 |
| six period | 203.56 → 187.59 | 131.40 → 112.96 | 56.14 → 55.97 | 28.22 → 5.30 | 26.49 → 5.21 |
| six segments | 582.03 → 236.47 | 465.65 → 161.63 | 513.04 → 97.32 | 363.99 → 15.60 | 318.96 → 15.21 |
| ratios off | 142.16 → 146.29 | 71.35 → 72.95 | 20.08 → 20.32 | 0.00 → 0.00 | 0.00 → 0.00 |
| ratios mean | 151.20 → 156.93 | 80.37 → 82.07 | 27.55 → 27.85 | 2.58 → 2.48 | 2.45 → 2.37 |
| ratios period | 177.30 → 157.17 | 103.77 → 83.49 | 28.12 → 27.99 | 26.36 → 3.17 | 24.84 → 3.04 |
| ratios segments | 515.44 → 178.56 | 395.93 → 104.55 | 49.14 → 48.41 | 343.48 → 4.38 | 296.90 → 4.36 |
| mixed off | 334.70 → 337.41 | 173.71 → 177.58 | 20.40 → 20.76 | 0.00 → 0.00 | 0.00 → 0.00 |
| mixed mean | 343.91 → 350.86 | 185.88 → 187.06 | 27.91 → 28.21 | 2.64 → 2.65 | 2.60 → 2.53 |
| mixed period | 427.60 → 431.73 | 251.49 → 256.29 | 28.48 → 28.62 | 85.13 → 86.04 | 68.23 → 69.61 |
| mixed segments | 1024.35 → 675.65 | 703.11 → 440.07 | 50.12 → 49.59 | 656.85 → 309.40 | 496.51 → 234.33 |

* Six warm toggle took 83.26 → 60.72 ms, including 28.19 → 5.47 ms for references.
* Ratios warm toggle took 53.97 → 30.71 ms, including 26.23 → 3.17 ms for references.
* Mixed warm toggle took 111.87 → 114.27 ms, including 83.94 → 85.56 ms for references.

Completion times below are measured at the return of each server-side chart
render, relative to the rerun start. Gaps are independent medians in chart
order. AppTest cannot measure browser paint or network latency.

| Case | First chart | Last chart | Gaps before → after (ms) |
|---|---:|---:|---|
| six period cold | 131.83 → 138.37 | 201.94 → 185.96 | 9.98, 9.96, 33.77, 8.33, 8.03 → 10.14, 10.02, 10.9, 8.28, 8.08 |
| six period apply | 61.69 → 64.09 | 129.79 → 111.35 | 9.93, 9.87, 32.1, 8.14, 8.12 → 10.15, 10.01, 10.74, 8.17, 8.22 |
| six segments cold | 149.22 → 153.83 | 580.49 → 234.93 | 25.43, 25.03, 140.33, 125.09, 116.34 → 16.68, 16.66, 18.56, 14.67, 14.65 |
| six segments apply | 76.57 → 79.76 | 464.11 → 160.03 | 25.43, 24.99, 119.1, 114.16, 103.47 → 16.72, 16.53, 18.24, 14.64, 14.49 |
| ratios segments cold | 268.50 → 147.28 | 513.92 → 176.98 | 126.91, 118.68 → 14.92, 14.79 |
| ratios segments apply | 175.14 → 73.00 | 394.40 → 103.03 | 115.76, 104.44 → 14.94, 14.79 |
| mixed segments cold | 463.65 → 643.99 | 1022.84 → 674.12 | 271.93, 286.61 → 15.28, 15.14 |
| mixed segments apply | 281.56 → 408.43 | 701.60 → 438.54 | 200.35, 217.32 → 15.24, 15.03 |

The eligible six-chart segmented Apply now spends 90.38 ms in sequential chart
rendering. Plotly figure construction, serialization and Streamlit delivery
still run in display order. The first chart also waits for the primary query.
In the mixed case batching delays the first chart because its batch waits for
the distinct-count fallbacks. The last chart finishes sooner. No rendering
or scheduling changes were made.

### Memory and limits

With averages off, the six-chart primary stayed at 63,113 bytes per selection.
The ratio-only primary increased from 27,113 to 63,113 bytes (+36,000 for the
three raw operands). Cold primary execution was 77.89 → 81.98 ms for six and
79.90 → 82.14 ms for ratios only. These sizes are Polars estimated frame bytes.
Fresh-process peak RSS for the complete matrix was 837.8 → 839.0 MiB,
including fixture generation, runtime profiling, AppTest and distinct counts.
This process high-water mark does not isolate the cache.

Reuse is intentionally limited to daily inputs and scalar arithmetic, casts,
NULLIF and COALESCE over bare `COUNT(*)`, `COUNT(column)` and `SUM(column)` dependencies.
Floating sums can differ in the last digits with aggregation order. Other
grains, missing or incompatible inputs, scoped predicates or operands,
excluded grouping keys, post-filter columns, distinct counts, averages,
modified aggregates and unrecognized expressions retain the source route.
Rolling-only queries may not compute the unwindowed inputs. Source fallbacks
can still need bounds scans at open ends. Cache eviction can require reloading
a selection. The timings describe the local synthetic fixture. The client dashboard was unavailable.

## Reference label performance and placement

Implemented [reference-label-performance-plan.md](reference-label-performance-plan.md)
against `04e68ee`. The shared time-series figure builder now collects
reference-card shape definitions and assigns the entire collection once,
before adding event markers and running the author customization. Shapes
retain their order, rounded paths, text, translucent backing and series
legend groups. The shared query and reference calculations are unchanged.

This supersedes the previous midpoint placement rule. Cards default to
the right of the first visible reference coordinate if their full pixel
width fits in the estimated remaining space. Otherwise they use the
larger side. The chart-wide extent, exact viewport clipping, inclusive
date ends and single-coordinate fallback remain in place. A short viewport
ending on a date can leave sufficient room after that date’s midnight
for a right-facing card. For a known figure width, the estimate subtracts
the existing side margins. Responsive figures use a 180 px interior estimate,
below the measured 189 px narrow panel with event labels and the 227 px narrow panel without them. The
previous margin reservation remains removed.

### Performance

Added `scripts/benchmark_reference_cards.py`. Compared the same prepared
180-day grouped Parquet fixture before and after, with three compatible
charts, five samples per case and a warm figure construction before
measurement. Figure construction excludes query resolution and Plotly
JSON serialization. All timings are medians in milliseconds for the
three charts combined.

| Groups per chart | Cards (total) | Construction before | Construction after | Serialization before | Serialization after |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 4, averages off | 0 | 18.89 | 18.85 | 5.86 | 5.79 |
| 4, averages on | 12 | 26.82 | 23.50 | 6.34 | 6.24 |
| 20, averages off | 0 | 35.23 | 35.03 | 24.76 | 25.14 |
| 20, averages on | 60 | 121.37 | 54.84 | 27.24 | 27.42 |
| 50, averages off | 0 | 66.65 | 65.63 | 61.64 | 61.40 |
| 50, averages on | 150 | 509.46 | 111.57 | 69.72 | 69.39 |
| 100, averages off | 0 | 118.58 | 117.46 | 125.31 | 122.86 |
| 100, averages on | 300 | 1855.73 | 206.07 | 139.46 | 138.56 |
| 20, five periods | 300 | 1706.34 | 118.97 | 37.21 | 37.27 |

The 50-group fixture is 4.6× faster and the 100-group fixture is 9.0×
faster with averages enabled. The five-period grouped fixture is 14.3×
faster. Small and averages-off cases retain comparable performance.
Parsed, key-sorted figure JSON digests match before and after for all
unsegmented cases and all dashboard runs. Segmented figure digests match
with only reference shape paths omitted. The geometry regression verifies
the intended changes in direction, original anchors, values and styles.

The separate three-chart, 50-group Streamlit AppTest fixture measures
frame resolution, figure construction and serialization together. Five
fresh sessions per mode and build.

| Phase | Averages off before | Off after | Averages on before | On after |
| --- | ---: | ---: | ---: | ---: |
| Cold | 176.08 | 173.44 | 653.44 | 234.72 |
| Apply new filter | 135.59 | 134.61 | 592.87 | 193.29 |
| Return cached | 129.71 | 128.38 | 603.99 | 184.27 |

The elapsed delay between completing the first and last chart on Apply
with averages enabled fell from 386.57 to 120.68 ms. All cases retain
**1 / 1 / 0** source materializations and identical parsed dashboard
figure output. These measurements capture server execution and serialization. The browser
verification checks rendered geometry separately.

Reproduce from the repository root on the baseline and final code with
the same benchmark script and environment.

```sh
PYTHONPATH=. uv run --locked python scripts/benchmark_reference_cards.py --runs 5
PYTHONPATH=. uv run --locked python scripts/benchmark_dashboard.py toggles --runs 3 --inspect-plans
```

### Browser verification and placement limitations

Headless Chrome 159 tested actual Plotly SVG text and rounded card
bounding boxes in the live dashboard and downloaded HTML reports, in
light and dark themes. The narrow dashboard PlotGroup cells were
331.5 px wide, with 189–227 px of plot interior. The standalone dashboard
charts were 679 px wide, with 536–574 px interiors. At narrow and wide
report viewport sizes the plot interiors were 237–275 and 947–985 px
respectively.

The month-long chart's single-day **1,234,567** reference still faces
left. Its card has 15.1 px right clearance in the automatic narrow
dashboard and reaches the clip boundary without overflow at the
fully specified midnight end. The **888,888** period line starting
January 17 faces right past the midpoint, with its text beginning
7 px after the actual vertical event marker; the card has 29.1 px
clearance in the narrow dashboard and 191.0 px in the wider chart.
The narrow and wide exported versions have 51.5 and 382.8 px clearance.
All tested reference cards and text fit their clip areas. The browser
verified the reference trace and all three period cards for a series
hide and restore together while event markers remain visible. The
customized axis title and author-added shape are preserved. Downloaded
reports retained their light/dark theme and prepared print images.

The responsive estimate is intentionally conservative. Wider responsive
charts can still face a late label left even when more room is available
in the browser. A fixed width set only by a final customization callback
cannot be known before the reference collection is built. Extremely
narrow plots or unusually wide labels may exceed both available sides;
the renderer chooses the larger side. No browser-side repositioning on
resize was introduced. Existing one-sided Plotly autorange behavior
remains as described in the preceding viewport work.

### Verification

All **338 tests** passed, including the focused chart and DataViews
regressions. The million-row engine benchmark passed. The three-run
plan-inspected dashboard toggle benchmark retained **1 / 1 / 0**
aggregate materializations and planned Parquet operators on cold render,
Apply and cached return, with zero extra source work for eligible
rolling/reference toggles and export.

## Reference value cards at viewport edges

Implemented [reference-label-viewport-plan.md](reference-label-viewport-plan.md)
against merged commit `ee76235`. The time-series renderer uses the chart-wide
displayed x extent and replaces either endpoint with the configured viewport
bound when supplied. A date-valued end still includes the whole final day.
Cards remain anchored at the first clipped reference coordinate and face
toward the larger part of the visible range, with a deterministic fallback
for a single coordinate (right by default, left for an exact right-only
bound). The card no longer reserves extra side margins based on text width.
The existing rounded shape, translucent fill, label, trace opacity and
legend group are unchanged. Event-label budgets and viewport settings are
unchanged.

The regression fixture has a month-long series, a single-day series on
January 30 with formatted value **1,234,567**, a short late series, and a
left-edge singleton. Tests exercise automatic and partial viewports, date
and midnight datetime ends, a later end, cropped references, segmented
references, a single-coordinate chart, and the extent across multiple
metrics. Reference values and primary traces match their expected values
and the baseline query behavior. A live dashboard with compatible grouped
charts uses one source aggregate on cold load; viewport geometry changes,
cached segment means and same-rerun HTML export add zero planned Parquet
scans. Dashboard and report use the same shape geometry and series data.

### Browser verification

Headless Chrome 159 with Streamlit 1.67 and Plotly 7.1 rendered the fixture
in 331.5 px dashboard PlotGroup cells (227 px plot interior). The actual
SVG bounding rectangles of both the long label and its 73.7 px rounded card
were inside the plot's clip area. The old cropped reference label extended
46 px beyond the right edge, and an explicit later datetime end clipped
69 px of the label. Both cases fit after the change. With a fully explicit
midnight end, the new card reaches the right edge and the label has
1.7 px of clearance.

Generated and downloaded the HTML report through the live dashboard. At
a 440 px browser viewport, the 377 px report charts also contained the
label and its card inside the plot area. Verified automatic, partial and
fully explicit bounds, the cropped chart, single-date charts, and all
visible reference cards. Clicking the B legend entry hid its primary trace,
reference trace and complete card, and clicking again restored all three
in the dashboard and report. Offline print image preparation completed.

Plotly normalized the tested one-sided ranges to automatic ranges during
rendering. This was also
observed on the baseline for the start-only and date-end-only cases.
The Python range and autorange settings and reference clipping retain the
configured bounds; fully specified browser ranges were respected. All
tested cards remained visible.

### Verification

- Focused chart and DataViews tests passed. The full suite passed **336
  tests**.
- The million-row engine benchmark passed (43.3 ms cold rolling query,
  0.2 ms cached).
- Three plan-inspected dashboard toggle runs retained **1 / 1 / 0**
  aggregate materializations and planned Parquet scans on initial load,
  Apply and cached return. Eligible rolling and mean toggles and export
  each used zero source materializations and zero planned Parquet scans.

## Rapid filter submissions — independent builder review

Reviewed [rapid-filter-rerun-review.md](rapid-filter-rerun-review.md) and
the working-tree candidate against `8f675ba`. The root cause of the
reproduced resource accumulation is Streamlit's fast rerun lifecycle.
With `runner.fastReruns=true`, a replacement script runner starts before
the previous runner exits. An existing aggregate holds the analytical
engine's lock, and superseded runners wait in `engine.set_metrics()` until
the lock becomes available. A blocked runner cannot reach a Streamlit
cancellation point. The engine lock is necessary for connection, population
and cache correctness.

Retained the candidate's small per-session/dashboard render gate. Its
allocation uses a process-wide guard only for session-state lookup and
creation. Waiting runners poll every 50 ms and reach a public Streamlit
cancellation point before doing analytical work. The owning runner releases
the gate in a `finally` on normal completion, errors and cancellation.
Independent sessions use independent gates and engines. The Docker startup
configuration also disables fast reruns, allowing Streamlit itself to
coalesce requests. That is the strongest mitigation because it also
serializes factory code and native widget callbacks. Downstream deployments
can set the same environment variable or TOML option. See
[dashboard-engine.md](dashboard-engine.md).

### Correctness findings and fixes

- The candidate still lost a completed Apply callback when its runner was
  superseded before obtaining the render slot. Reproduced with Channel B
  held in a query, Channel C applied, then Segment X applied. The original
  candidate returned 1 (B/X) instead of 2 (C/X). Apply and Reset now commit
  each group's validated predicate tuple in the form callback. Widget
  rendering and submission share the same predicate conversion, including
  raw formatted selections, ranges and required choices. Invalid drafts
  retain the previous applied tuple. This also preserves the preceding
  group's selection when native serialized reruns coalesce triggers.
  A follow-up reproduced Reset followed immediately by Apply to the same
  form while a query was blocked. Streamlit delivers the latest callback
  first and retains the older trigger, allowing the older Reset to
  overwrite Apply. Each group now handles one submit callback per script
  run, using the context's freshly allocated cursor dictionary to identify
  that run even when Streamlit reuses the script runner. The regression
  verifies both orders against the real server. Reset then Apply returns
  the selected C count of 5, and Apply then Reset returns the default A
  count of 2. Independent filter groups still each commit their own action.
  Full suite and plan-inspected toggle benchmark passed again (332 tests,
  1 / 1 / 0 source materializations, zero on eligible toggles and export).
- Engine replacement previously closed the existing engine before the new
  engine had been constructed and published. Failed construction or a
  cancelled publication could leave a closed engine in session state.
  Replacement now constructs and publishes first, closes the new engine
  if publication is interrupted, and closes the old engine after successful
  publication. A failed replacement regression switches back to the original
  dataset and verifies that its engine remains usable.
- The initial candidate's spinner disappeared once a fast-mode replacement
  began waiting for the render slot. A waiting runner now displays a
  transient spinner using Streamlit's normal spinner API. Acquisition is
  tracked inside the cleanup scope so cancellation while clearing that
  spinner also releases the gate.
- The gate covers dashboard rendering. Arbitrary code authors execute before
  `Dashboard.render()`, and Streamlit's own state hydration and callbacks,
  still follow native rerun behavior. Superseded clicks that Streamlit never dispatches can be coalesced. The
  tests preserve completed filter callbacks, the latest selection and
  session isolation. No analytical engine or shared-query changes were needed.

### Representative server reproduction

Added `scripts/benchmark_rapid_filter_reruns.py` using the real Trading
starter, including its grouped time series, references, one-way chart,
tables and 1,000-draw bootstrap displays. The prepared Trading dataset
contains 300,000 quotes. Each variant runs in a fresh Streamlit server with
Python 3.12.12, Streamlit 1.67.0, DuckDB 2.0.0 and default per-engine limits
(two DuckDB threads and 512 MB managed memory). WebSocket Apply messages
alternate among actual channel choices. RSS is sampled with `ps` and
Python thread counts are sampled at script starts.

First, the controlled concurrency experiment held the first filtered
aggregate for six seconds inside the engine lock, then executed real
analytical work and figure construction. It sent 301 Apply requests at
12 ms intervals, with a 640 MiB process RSS watchdog ceiling. These pilot
measurements used the gate before adding the wait spinner.

| Implementation | Initial / peak Python threads | Peak RSS (MiB) | Burst to final render (s) | Exit |
| --- | ---: | ---: | ---: | --- |
| Original, fast reruns | 6 / 332 | 627.4 | 11.23 | Survived |
| Render gate, fast reruns | 6 / 13 | 609.4 | 6.46 | Survived |
| Render gate, serialized reruns | 6 / 6 | 610.5 | 6.47 | Survived |

Repeated at a deliberately tighter 620 MiB RSS ceiling, chosen after the
initial measurements to exercise process termination. The fixed rows below
use the final implementation including the wait spinner:

| Implementation | Initial / peak Python threads | Peak RSS (MiB) | Burst to final render (s) | Exit |
| --- | ---: | ---: | ---: | --- |
| Original, fast reruns | 6 / 316 | 620.8 | — | SIGKILL (-9) |
| Render gate, fast reruns | 6 / 20 | 609.5 | 6.46 | Survived |
| Render gate, serialized reruns | 6 / 6 | 609.4 | 6.47 | Survived |

The wait spinner uses a short-lived Streamlit timer thread, which increases
the fast-mode peak relative to the pilot but keeps it far below the
original. Serialized mode stays at six threads.

The original server was killed by the watchdog in two 620 MiB runs, at
sampled RSS of 622.6 and 620.8 MiB. In both, the client observed
`ConnectionClosedError` with no close frame. Both fixed modes passed
repeated tests at the same threshold, including with the wait spinner.
This is a real process exit caused by the controlled RSS policy. Kernel/cgroup
OOM behavior and the deployed exit reason remain unverified.
The machine is macOS arm64, without a local Docker runtime, and the actual
hosting limit, production logs and exit status were unavailable. These
measurements demonstrate the causal resource-accumulation mechanism and
show why reproducing a process death depends on available headroom.

A separate burst of 60 Apply requests at 25 ms intervals without the
artificial hold exercised only the actual Trading queries and figures.

| Implementation | Initial / peak Python threads | Peak RSS (MiB) | Cold (s) | Burst (s) | Cached (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original, fast reruns | 6 / 10 | 620.0 | 1.78 | 2.17 | 0.131 |
| Render gate, fast reruns | 6 / 10 | 608.6 | 1.78 | 2.10 | 0.132 |
| Render gate, serialized reruns | 6 / 6 | 614.6 | 1.77 | 2.10 | 0.132 |

All surviving reported runs returned the independent SQL counts of 300,000
initially, 32,360 for WaddleMarket, and 300,000 again on cache return. The
final benchmark reserves WaddleMarket for the last request to distinguish
its rendering from any buffered intermediate response and verifies the
server health endpoint after cache return. The steady
workload timing differences are small. The controlled hold isolates the
long-query resource buildup where the fix has its effect.

Reproduction (run with the current locked virtual environment):

```sh
baseline=$(mktemp -d)
git archive 8f675ba | tar -x -C "$baseline"
uv run --locked python scripts/benchmark_rapid_filter_reruns.py \
  --checkout "$baseline" --requests 301 --interval .012 --hold-seconds 6 \
  --rss-limit-mib 620 --log /tmp/rapid-original.log
uv run --locked python scripts/benchmark_rapid_filter_reruns.py \
  --requests 301 --interval .012 --hold-seconds 6 \
  --rss-limit-mib 620 --log /tmp/rapid-fixed.log
uv run --locked python scripts/benchmark_rapid_filter_reruns.py \
  --requests 301 --interval .012 --hold-seconds 6 --fast-reruns false \
  --rss-limit-mib 620 --log /tmp/rapid-serialized.log
```

The watchdog emulates a fixed RSS limit and records the signal and logs.
Actual peak measurements vary by run. The 512 MB DuckDB memory setting
is a managed engine memory limit, and does not cap the server process.

### Verification

All **332 tests** passed, including three rapid-filter lifecycle tests.
The real-server tests cover both Streamlit rerun modes, repeated and
changing selections, two filter groups, Reset, Refresh, a conditional
layout display, Generate report and its download, independent browsers,
controlled DuckDB OOM exception and cache reuse. The test for the two groups
fails against the original candidate with an incorrect count of 1 versus 2.
The filter and wait spinners were observed in the real server's transient
messages. Headless Chrome 159 also verified actual Apply clicks on a
three-second aggregate in each mode. The ordinary filter spinner appeared,
the fast-mode replacement displayed the wait spinner, and serialized mode
retained the filter spinner during the wait. Both cleared on completion and
the KPI changed from 2 to 3. Existing widget, report, filter validation,
memory fallback and engine concurrency tests passed.

The million-row benchmark passed (45.0 ms cold rolling query, 0.2 ms
cached, 468.1 MB peak process RSS). Three plan-inspected dashboard toggle
runs retained source aggregate materializations of **1 / 1 / 0** for first
load, Apply, and cached return. Rolling toggle, mean-reference toggle and
export each had zero source materializations and zero planned Parquet scan
operators. Manifest resolution stayed at one per rerun. Export reused the
cached result and had the same chart digest as the preceding render.

The supported startup environment variable was verified with real Streamlit
1.67.0 servers in both modes and through `streamlit config show`. The project currently declares Streamlit
without a version range; no additional historical Streamlit releases
were tested. The Docker image itself could not be built locally because
the deployment runtime was unavailable.

## Binned grouping review follow-up

Implemented the four findings in
[binned-grouping-follow-up-plan.md](binned-grouping-follow-up-plan.md).
The API for named and inline bands is unchanged.

- Ordering conversion is performed at each result boundary using the
  projected source dimensions. The generic cache and population decorator
  no longer cast fields by name. A band named `category`, `scenario`, or
  `metric` cannot change the dtype of an unrelated analytical field.
  One-way `category` and `is_other` retain their existing meanings, and
  actual aliased band projections preserve interval metadata.
- Independent queries obtain the engine RLock before inspecting active
  bands or parent population state. Query planning and cache-key creation
  use the same lock for schema and state access. Synchronized two-thread
  regressions wait for the second call to attempt the lock while the first
  has an active inline band. Ordinary and different-band second calls
  match serial results, including controlled failure of the first query.
  Temporary views and local schema are cleaned up. Nested calls and
  combined-query OOM fallback still pass.
- Segmented references involving post-filter bands stage the original
  shared reporting population once per reference operation. Both reference
  modes aggregate their segments within that population. In the four-row
  reproduction, both segments use the primary `118-126` and `127-135`
  interval identities. The rank-window regression compares cold and warm
  results against independent SQL over one classified population, including
  explicit bounds, a boundary day, shared/scoped filters, absent groups,
  null groups, and different parent populations that reach the same segment.
  It checks named and inline bands and the displayed/exported reference
  values and cards. Warm compatible means add zero planned Parquet scans,
  including boundary discovery. Mixed warm mean and source-backed period
  ratio references use two Parquet aggregate statements across the two
  segments. Reference identity includes the parent reporting population.
- The shared interval compiler uses native finite numeric bounds and
  finite-endpoint comparisons for open tails. Named, post-filter and inline
  bands preserve exact decimal literals. Axis classification binds typed
  parameters, including the histogram's separate classification and display
  geometry. Exact fractional thresholds on discrete sources are mapped to
  equivalent comparisons within their native scale. Decimal quantiles
  retain DuckDB's numeric results. Wide BIGINT and UBIGINT quantiles use
  Decimal interpolation and exact extrema. The focused decimal reproduction
  returns counts 1 and 2, with the same result on the named, inline, manual
  CASE and axis paths. Tests include adjacent DECIMAL(38,18) values and
  integer boundaries beyond 2**53, both automatic modes, finite tails,
  nulls, and non-finite inputs. Typed explicit edges remain distinct in
  operation cache keys.

### Verification and performance

All **329 tests** passed, including 21 focused binned-grouping tests. The
independent million-row engine benchmark also passed. Repeated the three
million-row dashboard variants with plan inspection (three runs each).
Counts below distinguish planned Parquet operators in executed edge-discovery
relations from main source-backed aggregate materializations.

| Scenario | Inline discovery / aggregate | Mixed named/inline | Explicit |
| --- | ---: | ---: | ---: |
| Cold render | 1 / 1 | 1 / 1 | 0 / 1 |
| Apply new filters | 0 / 1 | 0 / 1 | 0 / 1 |
| Return cached | 0 / 0 | 0 / 0 | 0 / 0 |
| Enable cached rolling conversion | 0 / 0 | 0 / 0 | 0 / 0 |
| Export | 0 / 0 | 0 / 0 | 0 / 0 |
| Different band definition | 1 / 1 | 0 / 1 | 0 / 1 |

The rolling toggle uses cached-metric augmentation in each variant.
Separate latency runs (three per variant) use the same million-row fixture
without plan inspection.

| Phase | Inline (ms) | Mixed named/inline (ms) | Explicit (ms) |
| --- | ---: | ---: | ---: |
| Cold | 113.19 | 111.57 | 88.15 |
| Apply new | 44.34 | 43.10 | 34.58 |
| Return cached | 25.82 | 25.74 | 19.34 |
| Enable rolling | 36.45 | 36.49 | 27.42 |
| Export | 217.85 | 219.23 | 121.87 |
| Different band | 71.23 | 48.90 | 46.77 |
| Process peak RSS (MiB) | 293.1 | 293.7 | 285.2 |

These medians are comparable to the preceding implementation's measurements
below. The ordinary dashboard toggle regression repeated five timing runs
and three plan inspection runs. Its query counts remain 1 / 1 / 0, with zero
source queries on the rolling and mean toggles and export.

| Ordinary phase | Previous implementation (ms) | Follow-up (ms) |
| --- | ---: | ---: |
| Cold | 56.29 | 59.77 |
| Apply new | 15.08 | 15.36 |
| Return cached | 11.08 | 10.15 |
| First rolling | 15.43 | 15.61 |
| First mean reference | 15.34 | 15.61 |
| Export | 55.12 | 56.39 |
| Process peak RSS (MiB) | 273.9 | 267.9 |

In the independent million-row smoke run, histogram time was 65.0 ms
(previous 67.8 ms), box time 33.3 ms (previous 36.4 ms), and peak RSS
442.0 MiB (previous 457.4 MiB). Single-process timing and memory vary.
The BIGINT/UBIGINT Decimal cast adds one-time discovery work, but requires
only one scan. DuckDB's native interior quantiles for HUGEINT and UHUGEINT
still return DOUBLE, with exact extrema preserved separately. Plotly's
numeric geometry remains at browser floating-point precision. Ordered
band results and filter choices retain their original string labels.

## Binned grouping and reusable columns

Implemented the named-column and inline contracts in
[binned-grouping-plan.md](binned-grouping-plan.md). All grouping entry points
normalize names and bound BinSpecs to immutable ordered tuples. Query planning
canonicalizes matching named and inline definitions and retains the full local
spec in query identities. The backend uses shared finite edge discovery,
interval labels and SQL classification. Named bands are prepared VARCHAR
columns. Result band fields use Polars Enum to retain numeric interval order,
with raw string filter values. Manual CASE parity is checked after casting the
ordered string Enum to String. Null values remain separate group identities.

Inline projections are query-local views over the appropriate reporting and
history populations. They use the same stable metadata as named bands and are
removed after execution, including a combined-query OOM fallback and nested analytical calls with a
different local band definition. Scenario tables use their nested aggregate
request to stage both scenario and baseline. The edge
metadata cache is bounded independently of aggregate results and cleared when
the dataset version or explicit Refresh invalidates the engine. Upfront
numeric sources retain stable edges in later stages. Post-filter numeric
sources discover edges from the shared applicable population. Post-filter
rolling and filtering restrictions remain in place.

Focused coverage in `tests/test_binned_groups.py` exercises:

- Named, inline and manual CASE parity, custom labels and numeric interval
  order, both tail modes, exact endpoints, null and non-finite rows, quantile
  and equal-width edges, constant and empty sources, and declaration order.
- QuerySpec and explicit DataViews, TimeSeriesPlot and XYPlot, cached derived
  and rolling metrics, source and cached segmented references in both modes,
  scope predicates and metric grouping exclusions.
- OneWayPlot and BarPlot (including Other, shared bars and view-backed band
  categories), histogram and box grouping including marginal boxes,
  sampled ScatterPlot and ordered LinePlot, direct row projection,
  Bayesian bootstrap with seeded named/inline/manual parity, and
  scenario/baseline alignment.
- Plot-derived tables, offline HTML report generation, the named band filter
  and Apply, compatible mixed named/inline planning, hidden displays,
  cache return, source replacement, explicit refresh, changed definitions
  and combined-query memory fallback.

### Source work and timing

Run `PYTHONPATH=. uv run python scripts/benchmark_binned_groups.py --variant inline --inspect-plans`
and repeat for `named-inline` and `explicit`. The fixture is one million
Parquet rows with daily quotes, sales and conversion over age bands.
Three runs per variant. The table counts Parquet operators in plans for
executed boundary-discovery relations separately from source-backed aggregate
materializations. These are planned scan counts and materialization counts,
independent of runtime row-group statistics.

| Scenario | Inline discovery / aggregate | Mixed named/inline | Explicit |
| --- | ---: | ---: | ---: |
| Cold render | 1 / 1 | 1 / 1 | 0 / 1 |
| Apply new filter | 0 / 1 | 0 / 1 | 0 / 1 |
| Return cached | 0 / 0 | 0 / 0 | 0 / 0 |
| Enable cached-input rolling conversion | 0 / 0 | 0 / 0 | 0 / 0 |
| Export | 0 / 0 | 0 / 0 | 0 / 0 |
| Select another band definition | 1 / 1 | 0 / 1 | 0 / 1 |

The alternate inline age definition uses different automatic edges. The
named/inline variant uses a different explicit source band for its alternative
because a conflicting inline definition of an existing named band is rejected.
The explicit variant also uses explicit edges for its alternative. The rolling
toggle takes the cached-metric augmentation path in all three runs.

Median elapsed milliseconds from separate runs without plan inspection:

| Scenario | Inline | Mixed named/inline | Explicit |
| --- | ---: | ---: | ---: |
| Cold render | 110.4 | 110.0 | 85.6 |
| Apply new filter | 43.6 | 42.0 | 33.3 |
| Return cached | 25.9 | 25.4 | 18.7 |
| Enable rolling | 36.5 | 36.1 | 27.6 |
| Export | 220.6 | 216.4 | 119.9 |
| Different band | 69.5 | 48.1 | 45.9 |
| Process peak RSS (MiB) | 293.3 | 294.1 | 285.1 |

The cold mixed run includes named-column preparation. Ordinary dashboard
regression comparison used five runs of
`scripts/benchmark_dashboard.py toggles --runs 5` on the pre-change HEAD
and the working implementation. Both retained the 1 / 1 / 0 source-query
sequence and zero source queries for rolling and mean toggles and export.

| Ordinary dashboard phase | Before (ms) | After (ms) |
| --- | ---: | ---: |
| Cold render | 56.85 | 56.29 |
| Apply new filter | 15.05 | 15.08 |
| Return cached | 10.99 | 11.08 |
| First rolling | 15.31 | 15.43 |
| First mean reference | 15.66 | 15.34 |
| Export | 54.94 | 55.12 |
| Process peak RSS (MiB) | 267.9 | 273.9 |

Ordinary timings were comparable, with approximately 6 MiB higher peak RSS in
the measured process. Timing and memory vary across fresh processes.
The independent million-row engine smoke benchmark also passed.

### Remaining details

Non-aggregate operations follow the existing population decorator, which
prepares query-local view definitions before checking their operation caches.
With warm edge metadata these preparations perform no boundary scan. If edge
metadata is evicted independently, an operation may need to rediscover edges
before its cached result is checked. Aggregate hits and cached-metric
augmentation return before local view preparation. A bound bin is a grouping
definition, so other column-name arguments still take concrete names. The
nested bootstrap population exposes the group output as a named string field.

Updated authoring, dashboard-engine and category-ordering documentation.
All **321 tests** passed, including 13 focused binned-grouping regressions.

## Plot group simplification

Delete `as_subplots=True` to migrate a PlotGroup. Selected charts render
and export independently in author order. Group legend styling still
supplies defaults to each chart, and compatible displays share the same
query plan. The selection fixture used one Parquet materialization for
two charts and added zero on export.

## Shared event inputs for time series

`annotations` and `reference_periods` accept date-or-datetime-to-label
mappings or tuples of annotation objects. Markers retain their individual
styles. Reference periods use only timestamps and labels, sort starts
chronologically, and allow repeated labels. Duplicate starts, including
a date paired with its midnight datetime, receive a validation error.
The former label-to-date mapping receives an error with the new syntax.

The source, cached and staged paths use exact nanosecond bounds for
half-open intervals. The intraday regression kept the row one nanosecond
before the split in the old interval and assigned the boundary row to the
new interval. A rolling mean used minute source values on a second-grain
chart. Compatible cached means added zero Parquet scans. A zoomed DataView
chart in exported HTML preserved its value while clipping its geometry.

Equivalent mappings and annotation tuples produced identical values and
query counts. Cold rendering used one Parquet frame materialization and
three Arrow segment calculations, and export reused the resolved results.
The dashboard and export showed matching grouped segment references.
All **314 tests** passed.

## Average line presentation

Time-series legends use the primary traces. A single primary series stays
legend-free by default. Explicit legend settings remain available. Legend toggles control the reference traces and their
rounded, translucent cards. Reference values and cards follow the left
endpoint after segment and viewport clipping, facing into the visible area.

`reference_periods` accepts the same event inputs as `annotations`.
The display sorts the starts before passing the boundary pairs to the
engine. Regression checks retain the reference
values, zero Parquet scans for compatible cached segment means, and the
existing source-backed scans for segment ratios.

Headless Chrome verified badge geometry, contrasting translucent fills,
and the single-series legend default in the light and dark dashboard
and in both exported HTML themes. All **312 tests** passed.

## Average line modes

`average_lines=True` now means `"period"`. Both modes use the same
source-period mean for base metrics. Rolling references resolve the mode
from their unwindowed source and use its reference grain for means.
With `"period"`, a `DerivedMetric` is evaluated over the full reporting
period or segment.
Use `"mean"` for an additive derived metric when the intended line is a
daily average. The former `"overall"` spelling gives a migration error.
The starter now declares planned income per quote as a derived metric.

The regression fixture returned 3 policies per day in both modes and
£350 per policy as a mean of the defined daily ratios versus £400 per
policy as a ratio of totals, for both the derived and rolling plots.
Grouped and segmented references matched
across the dashboard, standalone plots and export. For two compatible
base-metric panels, first load and Apply each used one shared Parquet
materialization and one Arrow reference calculation. Switching modes
and returning to the cached selection added zero materializations.
All **309 tests** and the million-row benchmark passed.

## Exact bootstrap weight generation

The bootstrap now draws one Dirichlet weight vector per draw using the
original contribution multiplicities. Every metric and group uses those
same weights. The evaluator's per-group normalization cancels the common
scale. Exact compression, observed values, batching and cache keys retain
their existing behavior.

The Trading benchmark selected **Conversion uncertainty** and applied
`Direct` after loading `WaddleMarket`. It used 1,000 draws, 40,580 distinct
contribution vectors, seed 42, a 64 MiB working-memory setting and NumPy
2.5.4. Five fresh AppTest processes per sampler ran in alternating order.
The Gamma control substituted raw weights at the sampler call and shared
the same evaluator and dashboard code.

| Median | Gamma | Dirichlet |
| --- | ---: | ---: |
| Weight generation | 422.8 ms | 277.4 ms |
| Apply | 732.7 ms | 582.1 ms |
| Return to cached selection | 26.0 ms | 26.0 ms |
| Process peak RSS through Apply | 408.8 MiB | 409.9 MiB |

Returning to either cached selection generated zero batches. Observed
values matched exactly. Outputs at the same seed differed by up to
`2.18e-14` for conversion and `4.92e-12` for average premium on this
fixture. All draws matched within `1e-12` relative and absolute
tolerances. Fixed-seed runs with the new sampler were exactly repeatable
in the regression tests. All **18 bootstrap tests** passed, including
the identical-Gamma-weight normalization comparison and empty results.

## Native nanosecond pruning

Wide closed source ranges use the same native comparisons after
intersection with DuckDB's finite nanosecond range
(`-9223372036854775808` through `9223372036854775806`). A disjoint
source predicate returns no rows. A lower clamp explicitly excludes
negative infinity, whose sentinel sorts just above the finite minimum.
Nulls and positive infinity remain excluded. Reporting bounds and
rolling history keep their existing rules. With a narrower reporting
window, year-9999 and year-1 source endpoints matched the wrapped
predicate, including cached results. All **304 tests** passed. The
ordered Trading rerun confirmed output parity and **1 of 37** row groups
read, compared with 37 for the wrapped predicate. Median Apply over 12
pairs was 21.65 ms wrapped and 20.21 ms native.

The scatter cap was already committed and pushed as `2d20493` before
this experiment. The Trading benchmark uses all 300,000 real fixture
observations, an upfront premium column, grouped temporal metrics and a
rolling series. It compares the original microsecond Parquet file with
ordered and shuffled copies stored as `TIMESTAMP_NS`. The copies add a
deterministic sub-microsecond offset and use 8,192-row Parquet groups.

| Trading input | Selective week, runtime row groups read | Apply median over 12 cold pairs |
| --- | ---: | ---: |
| Ordered `TIMESTAMP_NS` | 37 → 1 | 21.62 → 20.14 ms |
| Shuffled `TIMESTAMP_NS` | 37 → 37 | 22.09 → 22.07 ms |
| Original `TIMESTAMP` | 6 → 6 | — |

For the ordered week, runtime scanned rows fell from 300,000 to 4,488.
The native path was faster in all 12 ordered Apply pairs. A broad ordered
range read 25 of 37 groups. Open ranges kept the wrapped predicate.
Compiled results matched for nanosecond endpoints, inclusive dates,
scoped date and category filters, and rolling history.

The engine uses native comparisons for closed, unscoped range predicates
on the reporting axis of Parquet-backed temporal queries when that axis
is `TIMESTAMP_NS`. Frame-backed engines, post-filter populations,
unwindowed reference queries, other timestamp types, and other query
shapes retain their existing path. Runtime pruning depends on Parquet
statistics and the layout of the data.

The full suite passed **301 tests** and the million-row benchmark passed.
Reproduce with `PYTHONPATH=. .venv/bin/python scripts/benchmark_timestamp_ns.py --runs 12`.
Individual runtime profiles and Apply samples are in the
[performance results](performance-optimisation-results.json). Cache byte
budgets, native prepared storage and broader planner changes remain
deferred pending evidence of a representative bottleneck.

## Opt-in scatter cap

`ScatterPlot(max_rows=20_000)` caps the chart's filtered observations.
DuckDB drops null x values, then ranks the projected rows using seed 42
and the projected values as tie-breakers. Each observation keeps its y,
group and hover values together. Duplicate observations remain eligible.
The resolver requests at most the cap plus one lookahead row to tell
whether to add the sample label, without preparing the full frame for
the chart. `data()`, plot-backed tables, uncapped scatters and ordered
lines retain full resolution. Demand retains the uncapped default.

The capped chart used one bounded Parquet materialization on cold load.
Cached chart requests and same-rerun export added zero scans. Parsed
dashboard and report figures matched for individual charts in a group. Tests cover empty, below-cap, exact-cap and over-cap
populations, repeatability, membership, duplicates and trace alignment.

| Demand scatter | Default, full → capped | Silver, full → capped |
| --- | ---: | ---: |
| Observations | 191,949 → 20,000 | 63,983 → 20,000 |
| Plotly payload | 5.20 → 0.55 MB (89.5% smaller) | 1.73 → 0.55 MB (68.5% smaller) |
| Cold server preparation | 2.39 → 7.25 ms | 2.35 → 4.42 ms |
| Cached server preparation | 0.10 → 0.13 ms | 0.10 → 0.12 ms |
| Headless Chrome render | 3,486 → 386 ms | 1,321 → 405 ms |
| Headless Chrome zoom | 1,437 → 142 ms | 474 → 146 ms |
| Fresh-process scatter peak RSS | 284 → 216 MB | 212 → 204 MB |

The table uses five latency samples per configuration. Each server
configuration ran in a fresh process, and browser measurements ran
separately. Every capped Chrome render was faster than every corresponding
full-resolution run. Both plans read the same four selected Parquet row
groups for each filter.

Whole-dashboard medians on initial load, first Silver Apply, return to
the cached default and export were 420 → 409, 187 → 180, 187 → 160 and
492 → 426 ms. Total chart payload on default load was 23.87 → 19.22 MB.
Fresh-process dashboard peak RSS was 1.526 → 1.512 GB in this run. The
previous prototype run showed a small increase, so the dashboard memory
results do not establish a consistent reduction. All **298 tests** passed.

Reproduce with `PYTHONPATH=. .venv/bin/python scripts/benchmark_performance_experiments.py scatter --configuration baseline --runs 5`,
then select `candidate` and repeat both with `--filtered` for Silver.
Use `--html` to generate a browser fixture and the script's `browser`
command to measure it. Run `scripts/benchmark_dashboard.py demand --runs 5`
with and without `--scatter-cap` for whole-dashboard measurements.
See the native nanosecond pruning section above for the follow-up experiment.

## Performance optimisations

Implemented section 1 of the [performance plan](performance-optimisation-plan.md)
against `621d89c` and ran its four follow-up experiments. The measurements in
[performance results](performance-optimisation-results.json) include commands,
fixture settings, versions, scans and process RSS.

### Engine and dashboard

- The dashboard pins a lazily resolved manifest for one render, including
  initialization, Refresh, sidebar, displays and export. Registration uses
  those same paths, and each file contributes one metadata stat. Added,
  removed and replaced files invalidate the engine cache on the next render.
  Explicit Refresh rebuilds and replaces any manifest already resolved
  during the render. Later work in that render reuses the replacement.
  Standalone engines still resolve current files. Render scope clears on
  exceptions and frame-backed engines need no manifest.
- Closed temporal intervals use their validated endpoints directly. This
  removes the scalar source bounds query without changing the reporting CTE,
  calendar grid, rolling history or open-interval lookups.
- `engine.explain(spec, analyze=True)` profiles compiled, source-backed SQL
  even when the result is cached. Default explain still returns its textual
  plan. DuckDB 2.0's operator and row-group measurements are recorded when
  available. The experiment treats missing counters as unavailable. In
  particular, the metadata-only `COUNT(*)` probe returned no operator tree.

| Fixture | First load, ms | Apply, ms | Cached return, ms | Export, ms | Manifest resolutions, first / cached |
| --- | ---: | ---: | ---: | ---: | --- |
| Trading | 1,579 → 1,616 | 858 → 872 | 103 → 103 | 323 → 326 | 28 / 23 → 1 / 1 |
| Demand | 423 → 420 | 189 → 187 | 189 → 186 | 498 → 491 | 30 / 17 → 1 / 1 |
| 32 files, 131,072 rows | 65.0 → 63.3 | 19.3 → 17.9 | 12.5 → 11.1 | 58.6 → 56.7 | 4 / 2 → 1 / 1 |

The server medians use five fresh AppTest sessions for each configuration,
with a fresh process for each fixture and configuration. DuckDB used its
2-thread, 512 MB DuckNDash defaults. Plan inspection ran separately from
latency measurements. Its operator counts describe textual plans.
Runtime rows and row groups in the experiment profiles come from DuckDB
runtime JSON. Trading's planned Parquet operators fell from 12 to 11 each
on first load and Apply, while Demand stayed at 15 and 13. Demand cache
return and export had zero DuckDB API calls. Trading's cache return and
export each perform the same Arrow-side work and plan zero Parquet scans.
The benchmark reports exact query hits, superset hits, cached augmentation
and source-backed queries separately from other engine cache lookups.
In the 32-file fixture, the first 7-day rolling and mean-reference toggles
each planned one Arrow scan and zero Parquet scans. The rolling toggle
recorded one query augmentation and zero source-backed queries. Their
medians were 18.7 → 16.4 ms and 19.9 → 16.9 ms, respectively.

Trading and both synthetic fixtures produced matching chart hashes in all
phases. Demand figures matched except for floating-point reduction order
in the two DoubleLift prediction series. A paired comparison on load,
Apply and cached return matched at a 1e-12 tolerance, with maximum absolute
difference 1.39e-16. The mixed explicit and implicit display test retained
the **1 / 1 / 0** aggregate materialization sequence and added zero resolved
aggregate work on export. The combined-memory fallback and standalone OOM
tests passed. The full suite passed **295 tests**, and the million-row
benchmark passed.

### Targeted experiments

- **Demand scatter cap. Advance an opt-in follow-up.** The seeded chart-only
  prototype projects the selected row's x, y, group and hover fields together
  and ranks them in DuckDB before Polars transfer. The prototype uses a
  distinct settings-aware cache key, adds a sample label, and exports the
  same figure. The parity check compares parsed Plotly figures so template
  key order has no effect. Separate checks cover sample membership,
  repeatability, and full-resolution standalone data and plot-backed tables.
  The candidate passed five fresh-process checks each for the default
  Demand selection and the Silver selection.
  The default Demand filter returned 191,949 points at 5.20 MB versus 20,000
  at 0.55 MB. Silver returned 63,983 points at 1.73 MB versus 20,000 at
  0.55 MB. Cold transfer for the default increased from about 2.4 to 7 ms,
  while serialization fell from 24 to 3 ms. Both plans scanned one Parquet
  source and all 18 row groups. Headless Chrome medians across five runs
  were 3,422 → 402 ms for Plotly render and 1,374 → 146 ms for an x-axis
  zoom. Whole-dashboard AppTest medians were 420 → 398 ms on load,
  186 → 160 ms on cached return and 491 → 425 ms on export. The isolated
  chart process used less peak RSS, while whole-dashboard peak RSS moved
  from 1.50 to 1.55 GB in this run. Recheck process memory on representative
  dashboards before release.
- **Native timestamps. Advance only the selective ordered TIMESTAMP_NS
  case for follow-up.** The actual compiled predicate rewrite matched
  DATE, second, millisecond, microsecond and nanosecond axes across
  bounded, open and inclusive-date intervals, scoped metrics and rolling
  history. Sub-microsecond bound parameters were checked separately.
  The ordered selective TIMESTAMP_NS fixture dropped from 64 row groups
  to 1. Ordinary TIMESTAMP, the shuffled fixture and broad ranges showed
  no comparable pruning. Leave the existing compiler in production.
- **Cache retention. Defer a public budget.** Across nine selections and
  two concurrent sessions, the 2 MiB per-session prototype reduced
  logical retained bytes from about 18.8 MB to 4.2 MB, with process peak
  RSS improving from about 297 MB to 278 MB. The estimate includes raw
  rows, aggregate frames and sidecars, bootstrap contributions and draws.
  It deduplicates identical Python objects and can count shared buffers
  more than once when distinct views reference them. Old selections were
  evicted, recent results were reused, source refresh cleared the cache,
  and oversized results were returned without retention.
- **Native prepared storage. Defer an opt-in.** The prototype retained
  dynamic post-filter expressions and matched the refreshed Parquet
  result after adding a file and a schema column. On the 131,072-row
  fixture, ordered Parquet did about the same uncached work as shuffled
  Parquet, while native prepared storage cut uncached latency from about
  10 to 6 ms. The roughly 11 ms import and sort cost breaks even at
  about three uncached changes on this fixture. Refresh similarly paid
  that import cost. Each session added about 0.8 MB on disk, and two
  native sessions peaked around 225 MB versus about 217 MB for shuffled
  Parquet. Both paths processed about 262,000 rows across two scan
  operators. The native scans read DuckDB tables in place of Parquet.
  These measurements are too small to establish the deployment
  memory envelope. Keep Parquet as the default.

Reproduce the dashboard and scan runs with
`PYTHONPATH=. .venv/bin/python scripts/benchmark_dashboard.py FIXTURE --runs 5`
and `--runs 1 --inspect-plans` in separate processes. Use `trading`, `demand`,
`many-files` and `toggles`. For the baseline, run the same harness and fixture
generator with the engine from `621d89c`. The experiment script emits its
exact invocation. The prototypes are confined to the benchmark scripts.

## Dashboard controls follow-up

Implemented the [dashboard controls plan](dashboard-controls-follow-up-plan.md)
against `52fddbb`.

- `Filter(format_func=...)` delegates selectbox and multiselect labels to
  Streamlit. The widget, applied predicates, reset, cache keys and report
  summaries keep the raw values. The focused fixtures use numeric choices
  7 and 10 with the labels £7k and £10k. Both widget types reject a shared
  formatted label for distinct values and identify the filter, label and
  values in the error. This applies to configured and source-derived choices.
- `Dashboard.layout` accepts inline `ControlGroup` items. Controls retain
  their usual keys and form Apply behavior. The dashboard allocates slots
  in author order and resolves dependent displays in the same rerun.
  Central and inline controls share name validation and contribute their
  applied settings to export metadata and invalidation. Repeated control
  labels are qualified by group, so `Central / Period: daily` and
  `Inline / Period: weekly` both appear in the report. Unique labels
  retain their original text.
- The dashboard uses one delayed spinner below the title for load and
  Refresh, filter Apply and Reset, or other analytical work. Report
  generation retains its own sidebar spinner. Required-filter validation
  closes the dashboard spinner before stopping the Streamlit run.

All **6 focused tests** and **288 full-suite tests** passed. The review
regressions cover both label collisions, and the focused suite rechecks
same-rerun inline Apply, filter Reset, cache reuse and spinner lifecycle.
Three compatible
plots used one Parquet frame materialization on first load, one on Apply
with a different raw selection, and zero on return to the cached selection.
Changing the inline grain added one materialization for all three plots,
and export added zero.

Headless Chrome verified initial load, Refresh, filter Apply and Reset,
inline Apply, report generation, a handled analytical failure and a
required-filter validation stop using deliberately slowed local work.
Dashboard spinners appeared in the main area below the title and the
export spinner appeared in the sidebar. Slow reruns showed their spinner
about 0.5–0.6 seconds after the action and cleared it around 1.5–1.6 seconds
after the action. A fast cached rerun showed no spinner. Offline reports
record applied settings and contain no interactive control widgets.

## Chart presentation follow-up

Implemented the [follow-up plan](chart-presentation-follow-up-plan.md)
against `0143567`. Dashboard and report still consume the same resolved
results.

- Reference values use native Plotly text and a translucent, strokeless
  rounded path behind the text. Pixel coordinates keep the radius and
  padding stable with axis changes. Width uses a fixed monospace font and
  the formatted value length. The path and text share the dotted line's
  legend group, without extra legend entries. The report's print button
  takes a fresh SVG from the interactive figure, including its visibility
  state. A browser print shortcut uses the initially prepared SVG.
- TimeSeriesPlot accepts date-or-datetime-keyed `reference_periods`. Boundaries start
  their periods, and the surrounding intervals remain included.
  `average_lines` continues to choose the calculation. Aligned means use
  matching cached period values where possible. Overall ratios use
  segment-specific source totals. Segment operations share the resolver
  and bounded session cache. Viewports affect trace geometry only.
- `bar_label_orientation` accepts auto, horizontal and vertical on displays
  with `bar_labels`. The angle applies to every value-label trace. The
  existing readability threshold and stack-total treatment still apply.

### Verification

Annotation bounds are separate scalar metadata work. The segmented fixture
recorded zero added Parquet frame scans for three cached interval means,
including the empty-interval variant, and three source-backed aggregate
frames for the corresponding segment totals. The original chart/table
result is unchanged by segmentation. The direct engine parity fixture
returned zero for the absent channel with full fill and NULL with activity
fill in both segments, with two cold Parquet materializations and zero
warm Parquet materializations. The warm calculation used two cached Arrow
materializations.

## Next-release build

Implemented the [build plan](next-release-build-plan.md) against `14348d3`.
The [feedback log](next-release-feedback.md) records the original reports.

- **Reset filters** restores the selected group's configured defaults or normal
  initial values in both the widgets and applied predicates. Required
  selectboxes retain a valid applied choice through incomplete edits. If
  source-derived choices supply neither a valid default nor a valid selection,
  the sidebar explains the issue and the dashboard stops before display
  queries. The authoring guide covers required choices and the Reset change.
- Compatible mean references reuse resolved period values. A rolling mean
  reference uses the unwindowed source metric at its required reference grain.
  The source path handles missing compatible inputs, derived formulas containing
  rolling dependencies, retained-grain group exclusions, and groups absent
  from the observed frame when the reference needs their filled calendar.
  Compatible fallback references share a source operation. Overall references
  retain totals or ratios of totals, including `average_lines=True`.
- Temporal queries, DataViews, plot-backed tables, and exports return observed
  period/group combinations, including observed nulls and zeroes. The
  cached rolling path checks calendar distance. For rolling fills it inserts
  only the days required by observed endpoints. Mean calculation accounts for
  missing slots in the reference population. Charts add presentation-only gap
  points and can show configured base fills inside gaps. Derived and rolling
  chart traces break across periods without observations.
- PlotGroup uses tighter spacing and accepts a `LegendStyle` default. Plots
  can override placement and the overflow height cap. Single-metric grouped
  series show group names and metric-aware hover text. References use dotted
  lines and theme-aware text on the same legend toggle. Date and datetime
  annotations support top/bottom placement, vertical text and a translucent
  backdrop. Inside bar labels use Plotly's fit/rotation behavior and retain
  the 12 px hide threshold.

### Source scans and timings

The mean-reference baseline was captured **before changing the result shape**.
Seven sessions used the million-row, eight-group daily fixture described below.
The three charts request quotes, sales and conversion. Times are server-side
AppTest medians in milliseconds and exclude browser rendering. The resolver
callback measure excludes chart construction and includes nested preparation.

| Measurement | Checked-out baseline | Reference reuse with original frame shape | Final observed shape |
| --- | ---: | ---: | ---: |
| First dashboard load | 99.16 | 99.23 | 98.25 |
| First mean-toggle rerun | 117.34 | 42.70 | 48.49 |
| First mean-toggle resolver callbacks | 76.43 | 2.52 | 4.15 |
| First mean-toggle Parquet scans | 3 | 0 | 0 |
| Cold render with means, Parquet scans | 4 | 1 | 1 |

The warm mean toggle uses one Arrow scan and adds zero source scans. The cold
render with means uses one shared series Parquet scan and one Arrow scan. Export
adds zero scans over either source on the same rerun.

A separate seven-session run exercised the whole flow with a configured cohort
filter and three compatible daily plots. The rolling toggle adds seven-day
conversion, and the mean toggle enables references on the same series.
Counts are inputs to materialized analytical DuckDB relations.

| Rerun | Parquet scans | Arrow scans | Server ms | Resolver ms |
| --- | ---: | ---: | ---: | ---: |
| First load | 1 | 0 | 98.81 | 20.38 |
| Apply cohort | 1 | 0 | 25.68 | 8.52 |
| Return to cached selection | 0 | 0 | 36.90 | 0.39 |
| First rolling toggle | 0 | 1 | 46.13 | 5.31 |
| First mean toggle | 0 | 1 | 54.72 | 4.20 |
| Export | 0 | 0 | 222.24 | 0.90 |

On a second million-row fixture with 64 groups and 12 observed days per group,
the daily result shrank from **23,360 to 768 rows**. The cache's Polars frame
estimate fell from **1,509,640 to 49,248 bytes**. Median cold query time over nine
sessions fell from **27.54 to 18.13 ms**. Every surviving value matched the
baseline at the same period/group key. Frame estimates exclude Python metadata.

### Verification and unresolved presentation checks

The focused acceptance tests cover form and immediate Reset, scoped required
choices, all-null and zero observations, gap markers, cached and source-backed
reference parity, cached rolling across a long gap, and exported styling.
The main aggregate **1 / 1 / 0** sequence, report reuse and OOM fallback remain
covered. The final run passed **262 tests** with
`python -m unittest discover -s tests`. The million-row benchmark passed with
`PYTHONPATH=. python scripts/benchmark.py --rows 1000000`.

The localhost Streamlit server started successfully. Desktop and narrow-browser
visual checks remain open because Safari automation timed out and the in-app
browser was unavailable. Figure specifications cover light/dark labels, layout,
viewport placement, and negative/stacked inside labels. The reported missing
annotation remains unconfirmed. Both reference modes and annotations coexist
in the tested viewport. Reference backdrops remain open because Plotly's
scatter text has no background setting, and a separate layout annotation
does not participate in the trace's legend toggle.

## Compute newly requested metrics from cached views

The engine tries to augment an aggregate cache miss before compiling a source
query. Derived formulas can use compatible cached base operands, including
operands in separate frames with identical bucket keys. An intermediate derived
value is eligible when its cached value preserves the calculation input without
fill or activity masking. DuckDB evaluates the formulas with the original operand
types. Cache entries keep their metric definitions, a temporal activity bitmap,
and raw values alongside requested base aggregates when display replacement
would hide a NULL. These fields stay private to the bounded query cache.

Aligned seven-day calendar windows reuse daily buckets on the same axis and
filtered population. Rolling conversion averages daily sales and quotes
independently before dividing. The existing fills, window startup, group
activity, and calendar gaps apply. A shared date predicate can clip input rows
and still permit reuse. Plot viewport changes leave the cache shape and
calculations unchanged.

The source path handles missing operands, differently filtered or grouped
populations, changed dependency definitions, refreshed sources, unsupported
operand types and aggregates, and grouping exclusions where a raw input cannot
be established. Rolling also falls back for explicit QuerySpec bounds, alternate
axes, other grains or window types and lengths, and datasets with post-filter
columns. Exact cache hits still work for these shapes. On an incomplete input
set, the existing compiler executes the requested query. Initial renders collect
private inputs only for requested base metrics, and the cache entry limit and
source invalidation apply to augmented results. Separate reference and annotation
requests retain their existing execution paths.

### First-toggle profile

Seven fresh sessions per version on DuckDB 2.0.0, using a million-row Parquet
fixture with 365 days, eight groups and 2,920 output rows. The dashboard first
shows daily sales and quotes, then a checkbox adds seven-day rolling conversion.
The fixture assigns row `i` to day `i % 365` and group `i % 8`, with quote
volume `1 + i % 3` and one sale every seventh row. Every 47th sales input
is NULL, and the sales metric has an explicit zero replacement. Times are
local medians in milliseconds, and AppTest excludes browser rendering.

| Operation | Phase 2 baseline | Cached augmentation |
| --- | ---: | ---: |
| Engine initial query | 25.48 | 25.73 |
| Engine first toggle | 45.15 | 3.14 |
| Server first render | 90.15 | 89.97 |
| Server first toggle | 71.45 | 28.62 |
| Server toggle off | 23.00 | 22.82 |
| Server second toggle on | 25.39 | 25.13 |

The initial query used one Parquet scan in both versions. The first toggle
went from one Parquet scan to one Arrow scan of cached inputs and zero Parquet
scans. The initial query entry grew from 116,800 to 163,885 bytes of Polars
frame data, an increase of 47,085 bytes for raw sales and the activity bitmap
on this fixture. The two entries after the first toggle total 256,960 and
351,130 logical frame bytes respectively. These totals exclude Python metadata
and count shared buffers in each entry's estimate. The engine retained one
query entry initially and two after the toggle in both versions.

The profiled result matched the source-backed baseline within floating-point
tolerance. All 249 tests and the million-row benchmark passed, including
viewport, filter and explicit-bound parity, refresh invalidation, the existing
1 / 1 / 0 materialization checks, export reuse and combined-query memory fallback.

## DataViews custom display contract

The [builder follow-up](data-views-phase-2.md#builder-follow-up-one-execution-contract-for-custom-displays)
unified plot convenience calls, dashboard rendering and report export.
`BaseDisplay` and `BasePlot` own the execution entry points. Custom displays
declare inputs in `data_requests()`, transform the primary frame in
`prepare_data()` and present the prepared results through the figure, render and
report hooks. Legacy overrides of `data()`, `figure()`, `render()` and
`report_sections()` raise migration errors. The
[authoring guide](authoring.md#custom-display-requests-and-results) shows how to
migrate an overridden `data()` method.

The resolver prepares primary frames once per display and effective filter
selection on a rerun. A plot-backed table declares a dependency on its
source display's primary frame and can resolve it with the source chart hidden.
A BootstrapDisplay first resolves the bootstrap operation and then resolves the
wrapped display on the derived population. Export uses prepared inputs from
the same rerun and can still render under its own theme. The extension tests and
the guide's custom plot example now use result hooks. Tests include custom
aggregate sharing, a native no-data display, hidden source charts and migration
errors for legacy hooks.

The follow-up suite passed all 242 tests, including the **1 / 1 / 0**
materialization checks, export reuse, both OOM cases and viewport behavior.
The million-row benchmark passed. The three-series Trading AppTest medians were
129.30 ms on first load, 59.36 ms on Apply and 23.04 ms on return to cache.
The main and Trading chart specifications, tables, KPIs and report sections
matched the baseline again within floating-point tolerance.

## DataViews phase 2

Implemented [the phase 2 handover](data-views-phase-2.md) against local baseline
`45baebf`. The dashboard plans the selected layout after controls and filters
resolve. `ViewResults` resolves named requests for dashboards, standalone calls
and reports. Compatible QuerySpecs share one aggregate frame and each consumer
gets its requested columns in order. Explicit DataViews contribute all declared
metrics. Numeric rolling grids form a separate shape because they omit null-axis
rows and stage axis-range predicates differently. The engine applies the same
shape rule to cached supersets.

The resolver keeps results for the current render and export. The engine retains
its bounded, source-aware cache for later reruns. An optional union that exhausts
memory falls back to the original queries. The dashboard remembers failed unions
per session up to the engine's cache-entry limit, keyed by source version, metrics
and effective query. Original query errors surface to the caller.

`TimeSeriesPlot.start` and `end` set the visible x-axis, including for
`.from_view(...)`. Predicates restrict row membership. Explicit
`QuerySpec.start` and `end` still control reporting calculations and permit
qualifying rolling history before the start. References calculate over the
effective query population. The intraday demo now declares its calculation range
on a DataView to keep the second-level grid and its history at the original size.

Categorical bars, one-way plots, raw plots, distributions, heatmaps, scenarios,
ROC, double lift and bootstrap declare their existing engine operations. Ordinary
categorical requests share exact operations, including pooled selection, order
and source-row reaggregation of Other. Explicit view-backed bars rank and
project their resolved aggregate. ROC and double lift carry diagnostics or
statistics with their frames. A plot-backed table requests the source plot's
prepared data, including any ordering dependency, and skips chart-only
references, bounds and marginal summaries. Bootstrap first resolves the source
operation, then opens a temporary engine over the derived draws or summary.
The nested display resolves there, and its analytical results can be reused for
export on the same rerun. The custom display follow-up above supersedes the
phase 2 legacy execution hooks.

### Validation and rolling profile

The mixed three-series AppTest recorded **1 / 1 / 0** main materializations on
first load, applying a new selection and returning to the original selection.
Export added zero main, reference or bounds materializations. The fixture
recorded one mean-reference and one bounds materialization for each new
selection, with zero categorical executions. Tests also cover scoped metrics,
two viewports with identical points and references, a date filter that changes
those values, explicit mid-bucket calculation bounds, a hidden chart supplying
a table and mixed explicit/implicit union OOM fallback. With every Trading
display visible, first load and Apply each materialized three aggregate
shapes, two reference operations, one bounds operation and two categorical
operations. Returning to the cached selection reused all of these. Export
reused the rerun's analytical results, including the nested bootstrap inputs.

Profiled the 300,000-row Trading Parquet grouped by pricing model, and a
58,400-row aligned fixture with 16 groups and 3,650 days. Both queried weekly
quotes and conversion using seven-week rolling windows. DuckDB 2.0.0 on arm64.
Cold times are the median of five fresh-engine materializations. Operator rows
and times are from `EXPLAIN (ANALYZE, FORMAT JSON)` in one sample, in milliseconds.

| Workload | Cold query, baseline → phase 2 | Rolling window operator, baseline → phase 2 |
| --- | ---: | --- |
| Grouped Trading | 35.18 → 26.43 ms | 2,212 rows / 3.06 ms → 340 rows / 0.32 ms |
| Aligned fixture | 44.54 → 18.12 ms | 58,464 rows / 34.22 ms → 8,448 rows / 2.19 ms |
| Trading with an additional 13-week window | 46.47 → 26.95 ms | 6,320 rows / 4.61 ms across two operators → 364 rows / 0.37 ms |
| Aligned fixture with an additional 13-week window | 70.80 → 20.26 ms | 167,040 rows / 58.18 ms across two operators → 8,544 rows / 2.71 ms |

Trading's source-to-rolling-bucket hash join emitted 300,241 rows and took
9.13 ms at baseline. The aligned plan removes this join by aggregating before
joining the compact calendar grid. Compatible window lengths share the input
buckets and use separate SQL window frames. The final aligned bucket is clipped
at the exact calculation endpoint. Finer sampling, alternate axes and duration
windows retain exact endpoint membership through the existing path. Derived
rolling formulas still use independently averaged base dependencies.

Median server-side AppTest time for the three Trading series with mean and
overall references was 148.15 → 128.14 ms on first load, 71.03 → 58.76 ms on
Apply for Balanced v1, and 25.55 → 23.15 ms on return to cached filters.
Measurements exclude browser rendering. Both profiled workloads matched phase 1
frames within `1e-12`, including the additional window variant. The main and
Trading apps also matched baseline chart specs, KPI values, tables and report
sections within floating-point tolerance. The 1,000,000-row benchmark and all
239 tests passed.

## DataViews phase 1

Authors can define a `DataView(name, QuerySpec(...))` alongside the displays
that use it and pass the object directly to `.from_view(...)`. Bar plots, time
series, XY plots, KPI cards, and tables support this API. The dashboard still
has one master dataset and one metric registry. A view accepts any valid
`QuerySpec`, including categorical, calendar, and scalar aggregates. Each
display validates the shape it needs. See the [authoring example](authoring.md#share-aggregated-data-across-displays).

The dashboard creates one render-local `ViewResults` for the active filters.
It runs a view only when a visible display needs it and shares the resulting
frame by effective query, including during report export. Consumers project the
columns they need. The engine's bounded session cache also reuses aggregates on
later reruns and invalidates them when the master changes or is refreshed.
Explicit date filters restrict input rows before daily and rolling aggregation.
Display-only start and end bounds still allow rolling lookback over qualifying rows.

View-backed bars select top N from the aggregated frame. A category's score is
the sum across its plotted groups, using the displayed metric or the view's
`rank_by` output. Selected categories keep the view's order. Alternate ranking
metrics stay out of the chart and its plot-backed table. A table bound to the
view still sees every row. Master-backed bars currently retain their existing
ranking and `Other` semantics.

### Phase 1 follow-up goals (historical)

1. **Use views as the underlying representation for every display.** Have a
   display with no explicit view declare the data it needs, then render from
   the resolved result through the same path as an explicit binding. Start with
   the existing `QuerySpec` displays. Define result shapes for raw rows,
   distributions, and specialized analyses as their displays move over. Preserve
   existing constructor calls while moving query planning out of render methods.
2. **Plan the minimum set of implicit views for the visible displays.** Group
   compatible requests after controls and filters resolve. For example, three
   plots requesting quotes, sales, and conversion at the same grain, axis,
   grouping, bounds, and filters should share one view requesting all three
   metrics. Each plot reads its own columns. The current dashboard already
   merges metric lists for compatible implicit `QuerySpec` requests and warms
   the engine cache. Use that logic as the starting point for a single planner
   that hands renderers the shared frame directly.

Keep compatibility checks tied to the effective query and result shape. Include
auxiliary requests such as reference lines in the plan when their semantics
allow reuse. Preserve the current fallback to smaller implicit queries if a
combined request exceeds memory. Validate the next phase with query counts and
output parity for mixed explicit and implicit displays, filtered reruns, hidden
displays, and report export.

Phase 1 validation passed all 235 tests. On a synthetic 1.2-million-row dashboard
with six weekly bars and 16 filters, one explicit view reduced aggregate
materializations from six to one. Median server-side AppTest time went from
212 ms to 142 ms on first load and from 279 ms to 57 ms on Apply with new filters.
Returning to cached filters took about 47 ms. These measurements exclude browser
rendering.

## Completed: remove Dataset.time_column

Implemented [explicit-time-axes.md](explicit-time-axes.md). Dataset now describes
only source/preparation/column stages. TimeSeriesPlot requires a nonempty x, and
QuerySpec requires explicit x for all temporal grains. Overall QuerySpec remains
valid without x but rejects start/end; use a range Predicate on the intended date
column instead. Overall x retains its ordinary grouping/numeric-window meaning.
There is no schema/date-filter inference or compatibility fallback.

Removed dataset-axis fallbacks from engine compilation, population staging,
figures, bounds and references. The engine _time_column helper remains a schema
validator. Rolling window.column defaults to query.x, retaining alternate-date
cohorts, pre-reporting history, exact endpoints, scoped metrics and activity rules.
Updated examples, AppTest source strings, benchmark and documentation. The one
remaining overall implicit-bound test now uses an explicit timestamp predicate.
Prepared figure callers use their query axis or explicit x as before.

Validation: all 168 tests pass, including five new general explicit-axis tests.
Coverage includes constructor/query validation, two-date cache/reference separation,
annotations/figures, overall date filtering without grouping, post-filter column
staging, reporting-history preservation and filters independent of the chosen axis.
The million-row benchmark passes: weekly cold query 0.4019 s, cached 0.0004 s,
98 rows; intraday query 1.4741 s, cached 0.0006 s, 120 points. These are local smoke
measurements, not capacity guarantees. Commands:
`.venv/bin/python -m unittest discover -s tests` and
`.venv/bin/python scripts/benchmark.py --rows 1000000`.

All four dataset example dashboards were manually run with Streamlit AppTest and
rendered without exceptions; no dashboard-specific tests were added to the suite.
AST comparisons confirm preparation_sql is unchanged in every example and the
benchmark. No runtime dataset.time_column reference remains; source/schema checks
still use _time_column. git diff --check passes. Existing local work was preserved.
No commit or deployment was requested. Historical API references below describe
prior builds and are superseded by this migration.


## Completed: period-based rolling averages (supersedes earlier rolling fixes)

Implemented [rolling-metrics.md](rolling-metrics.md). Every RollingMetric now
aggregates base metric values per period, applies explicit source replacements,
and uses DuckDB window AVG. Zero participates, NULL is ignored, all-NULL windows
remain NULL. Startup and resumption use valid values immediately without extending
calendar windows beyond N positions or resetting at gaps. Partial periods use
actual values without extrapolation; there are no daily coverage checks.

Derived sources independently average base dependencies, then evaluate their
nested formula graph. Intermediate derived null replacements are not injected;
explicit SQL remains authored. Shared base averages are compiled once per
compatible window. Numeric coordinates and exact duration unit buckets follow the
same averaging model. Display/window grains, history, alternate-date cohorts,
scopes, output activity masking, Controls and caches remain independent.

Breaking API: removed Dataset.missing_dates, additive on metrics/helpers,
RollingMetric.aggregation and RollingMetric.null_value. Set null_value on source
metrics where zero is intended. Metric helpers default to preserving NULL; an
absent temporal COUNT bucket is NULL, while a real observed zero remains zero.
Removed trading quote zero replacement to skip missing weeks. Migrated examples,
tests and benchmark; no preparation SQL was changed. Do not restore the old
coverage/divisor code or use the historical specifications below as current API.

Implementation: duckndash/rolling.py is a query-local compiler for bounded
snapshot period grids, scoped base period aggregates and shared SQL window
averages. It materializes the average relation once per compatible window and
uses reserved __de_ metadata names. engine.py expands derived graphs over those
base averages. Nonrolling derived semantics and overall references remain;
rolling mean references use unwindowed source values at the window unit grain.

Validation: 163 tests pass, including eight focused rolling oracle tests. The
million-row benchmark passes with independent calendar and duration period-grid
AVG checks, Controls/cache/connection reuse, distributions, analytical displays,
ROC and concurrent sessions. Weekly cold query ~0.404 s, cached ~0.0004 s, 98 rows;
intraday timings and fill/reference checks are in the benchmark output. Timings
are local smoke measurements, not a production capacity guarantee.
Commands: `.venv/bin/python -m unittest discover -s tests` and
`.venv/bin/python scripts/benchmark.py --rows 1000000`.

Manual verification: independent weekly-count averages match all 316 unfiltered
trading group/week points and all 1,106 channel-filtered points. PondCompare,
QuackQuote and WaddleMarket each reproduce the Balanced v1 gap and June 30
resumption; the new values match the period AVG immediately. No dataset-dashboard
regression tests were added. Streamlit state tests normalize NULL/NaN equivalently
and compare floats to eight decimal places rather than binary encodings.
Existing local work was preserved. No commit or deployment was requested.


## Memory-safe dashboard batching

Reproduced the reported 8 MiB allocation failure at 482.2/488.2 MiB in a fresh
process: the combined weekly quotes_rolling/conversion/conversion_rolling query
exceeds the default 512MB budget, while individual display queries succeed. No
Streamlit server processes were found during the focused process check; this
failure does not require process accumulation to reproduce.

Dashboard now falls back from an OOM in an optional combined batch to rendering
the original display requests. Individual-query errors still propagate. Failed
batch signatures are cached per engine/session with an entry-count bound, so
reruns skip the failed optimisation. No global memory default was increased.

Verified all three grouped trading trends plus references against the full
300,000-row dataset at 512MB using AppTest, including a subsequent rerun. Added
general fallback/error-propagation tests; all 161 tests pass. Existing engine,
rolling-mean and dashboard worktree edits were preserved. The trading script
currently contains unrelated pasted UI text; the integration check constructed
an equivalent dashboard without importing or modifying that author file.

## Expanding rolling starts and partial edge periods

Verified the reported defects against trading data: coverage checks required all
days in the full theoretical window, rejecting group startup history and partial
last weeks. The author's explicit quote null_value=0 then turned those unknowns
into zero runs/drops. Rolling calendar/duration coverage is now clipped to each
group's shared observed extent (using the rolling date column and alternate-axis
cohort constraints). Genuine missing interior dates remain unknown. Scopes and
metric values do not redefine that extent.

Calendar aggregation="mean" now divides by elapsed calendar periods from the
first observed group period, capped at N: one, two, three, ... N. History before
reporting start contributes to both numerator and divisor. Partial edge periods
count once without extrapolating a partial week's volume. Interior no-activity
periods count; unknown interior gaps stay unknown. Activity masking still stops
outputs beyond the last reporting activity, and fill="all" can retain tails.
This supersedes the fixed-divisor behaviour recorded in the initial build below.

Validation: all 159 tests pass, including six general rolling-mean tests for
partial first/last weeks, staggered/null groups, unknown interior gaps versus
no activity, startup durations, history/reporting filters, scopes and references.
Updated the former duration assertion that treated absent pre-start history as
unknown. Commands: `.venv/bin/python -m unittest discover -s tests` and
`.venv/bin/python scripts/benchmark.py --rows 1000000` (million-row checks pass,
including calendar mean equivalence once full history is available).
Manual independent SQL weekly counts confirm first/last values for all four
trading pricing-model groups: initial averages now 1,946 / 570 / 554 / 3,284;
the two June-ending trial groups retain partial-final-week averages 910.71/930.29
rather than dropping to zero. No dashboard-specific tests were introduced.
Existing local source-reload edits and other work were preserved.

## Explicit rolling calendar averages

Corrected trading quote volumes: the original RollingMetric reevaluated COUNT(*)
over seven weeks, producing a total. RollingMetric now accepts
aggregation="mean" for additive CalendarWindow sources; source aggregation remains
the default so rolling conversion keeps its ratio-of-totals semantics. Calendar
means divide the window result by its configured number of periods. This is a
fixed-period rate (seven-week total / seven), including partial windows; it does
not adapt the denominator to observed weeks. Unknown coverage, final null/fill,
activity boundaries, scopes and pre-reporting history retain existing semantics.
No filled observations enter the source or intermediate expressions.

The trading series and title explicitly identify average weekly quotes. Mean
reference lines for these metrics use the window calendar grain, independent of
display sampling, with matching hover/metadata. Overall references still unwrap
to source totals. Other metrics retain their existing reference semantics.

Validation: all 156 tests pass via `.venv/bin/python -m unittest discover -s tests`.
Three new general tests in tests/test_rolling_means.py cover totals versus means,
fixed denominators, history, activity tails/all overrides, scoped filters,
derived use, null coverage, reference units/metadata, validation and cache changes.
The million-row benchmark passes via
`.venv/bin/python scripts/benchmark.py --rows 1000000`.
A manual check of all 316 trading group/week rows confirms each defined quote
average equals the original window total / seven (peak 4,990.14 versus 34,931).
No dashboard-specific regression tests were added. Preserved the existing local
source-reload changes in ui.py, test_hot_reload.py and their documentation.


## Development source reload fix

Reproduced the reported DuckDB `sales` column-not-found error by retaining a
session engine while reimporting DuckNDash modules. The retained engine uses old
class identities and can mistake a new DerivedMetric for a base SQL metric.
Dashboard now closes/recreates a retained engine when its concrete class differs
from the currently imported DuckDBEngine. Ordinary reruns still reuse connections
and caches; applied filters remain in session state.

An isolated AppTest regression covers annotation edits with module reimports,
derived/rolling metrics, applied filters, old-connection cleanup and subsequent
normal reuse. All 153 tests pass via
`uv run --locked python -m unittest discover -s tests`. The exact binder failure
was reproduced outside Positron; native Positron UI interaction was not tested.
The author's local trading_dashboard.py edit was preserved.

## Rolling activity boundaries

At the author's clarification, fill="activity" now masks rolling outputs outside
the first/last observed reporting buckets, including tails whose windows still
contain earlier values. This applies to rolling averages and derived outputs too.
fill="all" retains full-axis evaluation. Source history remains available for
calculations inside activity; no source rows or intermediate values are filled.
General regression tests cover calendar/duration tails, inheritance/overrides,
reporting filters, derived metrics and history inside activity. All 152 tests pass;
the million-row benchmark also passes with explicit activity/all rolling-tail
checks. Commands: `.venv/bin/python -m unittest discover -s tests` and
`.venv/bin/python scripts/benchmark.py --rows 1000000`.

## Test scope

Removed `tests/test_battle_test_starters.py` and its four dataset-dashboard tests
at the author's request. The trading, competitor, demand and scenario dashboards
are flexible author examples, not regression contracts. Keep tests focused on
general engine, plotting and UI functionality using controlled fixtures; retain
the synthetic data-generation tests. No dashboard implementation was changed.
The full remaining suite passes: 152 tests via
`.venv/bin/python -m unittest discover -s tests`.
Historical checkpoint counts below describe their original runs.

## Completed build: fill policies and average references

Follow [time-series-fill-averages-plan.md](time-series-fill-averages-plan.md),
implemented and verified. Activity-limited filling is the default per
metric; fill="all" explicitly restores full-axis filling. Reference lines gain
"mean" (period values) and "overall" (reporting-population metric) modes, including
per-metric selection. Rolling references use the unwindowed source. Labels move
inside the right endpoint and retain linked legend toggles; background boxes are
deferred.

The screenshot motivating this change showed full-period quote totals presented
as averages, plus clipped reference labels. Preserve existing local trading and
demand dashboard edits. The plot code now lives in duckndash/plots/aggregate.py,
not the former plots.py. Inspect current files before applying the plan.

Builder instructions: [fill-averages-builder-prompt.md](fill-averages-builder-prompt.md).
Do not treat historical average-reference behaviour below as the new specification.

Metric/DerivedMetric.fill defaults to activity; RollingMetric inherits its source
unless overridden. Shared reporting observations define first/last display buckets
per group, independent of scopes or nonzero tests. Explicit replacements and
automatic additive zeros stay inside that span, including COUNT's generated zeros;
rolling outputs stay null outside the span, even with earlier window observations.
Pre-reporting history still contributes inside the span. Use
fill="all" to migrate charts that intentionally need the former full-axis filling.
All metric helper families pass through the policy and cache definitions include it.

References accept mean, overall, True (overall), False and per-y mappings. Means
aggregate unwindowed source expressions at display grain with the requested
metric's resolved null/fill settings, including all non-null fills. Overall remains
grain-independent and suitable for ratios of totals. Registry immutability,
mixed/null-group alignment, post-filter restrictions, batching and applied Controls
are retained. Labels extend top left from each right endpoint and use trace text
for linked toggling; hover/metadata identifies mode and source grain.

Trading's quote-volume reference is now mean, and conversion is overall. Those
two settings are the only edits to the starting trading experiment; its seven-week
rolls, unknown-data declaration, explicit quote replacement and pricing-model
grouping remain. demand_dashboard.py is byte-identical to the starting snapshot.

Validation: 13 focused fill/reference tests pass. The current full suite passes all 152 tests
after removal of the four dashboard-specific tests described above. The original
155-test run had one pre-existing demand-starter assertion tied to the author's
former custom confusion-table shape. Updated two intentional legacy-fill
assertions: inactive singleton endpoints now stay singleton, and an explicit
full-axis rolling override uses fill="all". Tests also cover valid
history-only groups with unrelated post-filter columns and reserved activity
metadata aliases, so new filling does not erase rolling groups or shadow columns.

Commands: `.venv/bin/python -m unittest discover -s tests`, focused
`-p test_fill_references.py`, and
`.venv/bin/python scripts/benchmark.py --rows 1000000`.

Million-row benchmark passes: weekly query 0.1627 s, intraday query 0.9343 s,
combined fill/reference checks 2.3168 s in one local synthetic run. Activity mean
uses 120 buckets (8,333.3333 requests); all-axis mean uses 122 (8,196.7213).
The benchmark also verifies unwrapped duration-source means and retained rolling
membership, totals, cache reuse and session isolation. These are smoke timings,
not production capacity guarantees.

The reported trading chart was visually checked in both supplied light/dark TOML
themes: labels extend inward, and toggling a series hides its reference line and
label together. Both temporary preview servers were stopped. No boxes/collision
system, broad plotting refactor, denominator inference, commit or publishing.
Guide/README/authoring migration notes describe the new defaults and modes.
Whole-worktree whitespace checking still reports the author's existing trailing
space at demand_dashboard.py:38; the changed implementation/docs/tests pass scoped
git diff --check, and that unrelated file was preserved.

## Plot package tidy-up

Replaced plots.py plus the standalone rows.py/roc.py plot implementations with
`duckndash/plots/`: base (BasePlot/shared helpers), aggregate (XY/time/one-way/bar),
distributions (histogram/box), analytical (heatmap/double-lift/ROC) and rows
(scatter/line). Public root/plots exports and all constructor signatures are
preserved. BaseDisplay remains in root base.py, which retains the former BasePlot
import for extensions. The exact ROC calculation is an internal engine.py helper.
Plot method bodies were checked against the starting worktree, not the last
commit, to retain all existing local behaviour. No dashboard content was edited.

Validation: all 12 public plot constructor signatures are unchanged; 21 plot
class/helper implementations retain the same ASTs apart from relocating the
BasePlot theme import. Root/plots imports and former plots.py/base.py serialized
class references are covered by a compatibility test. The million-row benchmark
passes. Full suite: 143 tests, 142 pass; the demand starter test is blocked by an
unfinished local `dnd.HeatmapPlot(x=)` expression in demand_dashboard.py, left
untouched. The remaining 142 tests also pass independently. No commit made.

## Follow-up: confusion matrix examples

Demand now includes a GBM confusion heatmap and matching conventional 2×2 table
at CLASSIFICATION_THRESHOLD=0.5 (an author variable, not a dashboard Control).
Both respect evaluation filters, use actual classes as rows and predicted classes
as columns, and treat prediction >= cutoff as positive. Invalid/missing binary
pairs are excluded. Local public HeatmapPlot/DataTable subclasses fill absent
cells with zeros and pivot the same aggregate data; no engine changes were needed.
OOT Silver/Bronze have no positive predictions at .5, so preserving the zero column
matters. Product-row classification is distinct from quote conversion/choice.

## Completed build: battle-test authoring improvements

The implementation specification is [battle-test-improvements-plan.md](battle-test-improvements-plan.md),
agreed 15 November 2026. All four builds are implemented and verified. The overall goal is to let authors
and coding agents build the Duck and Cover analytical dashboards through reusable
public components, with less custom SQL, Plotly and Streamlit glue, while keeping
population/aggregation semantics explicit.

Build order: (1) derived columns and metric helpers, (2) public extensions and
row-level plots, (3) exact ROC/AUC, (4) in-app runner and Streamlit-native themes.
Update documentation/examples and verify each build before proceeding. General
helpers live directly under metrics (Count, Sum, Mean), with model.BrierScore and
model.Accuracy; no basic namespace or ratio helpers. Post-filter statistics use
shared filtered rows, before metric scopes; they cannot be filters or rolling inputs.

Preserve existing local edits, especially models.py, plots.py, README/handoff and
the four dashboard starters. Inspect their current contents before implementation.
The builder prompt is [battle-test-builder-prompt.md](battle-test-builder-prompt.md).
Packaging, deployment, MCP and synthetic regeneration are outside this build.

### Checkpoint 1 verified: columns/helpers

Column stages and metrics.Count/Sum/Mean, metrics.model.BrierScore/Accuracy are
implemented. Shared filters/reporting bounds precede post-filter windows, scopes
follow; post-filter columns cannot filter or enter rolling dependencies. Separate
history populations preserve existing rolling semantics. All analytical query
paths use the stages; post-filter bins follow their population. Source/upfront
metadata and bins remain stable. Definitions/files/populations govern caches.

119 tests pass, including 9 column/helper tests. Baseline had two failures caused
by tests implicitly assuming unknown dates; these now explicitly request unknown,
preserving the author's no_activity default. The million-row benchmark passes;
new filtered-statistic check matches direct SQL (7 rows; 0.0192 s query, 0.0045 s
cached, local synthetic run). Competitor/demand starters render on full data.
The competitor rank now uses a post-filter Column (not preparation SQL), with the
author's RANK expression partitioned by collection month as well as risk/site/tier.
A scoped competitor selector picks which ranks to average. Dashboard routes
metric scopes only to aggregating displays, so box/histogram views still work.
Demand demonstrates an upfront residual histogram and model helpers. Documentation
is in authoring.md and the column/helper section of dashboard-engine.md.

### Checkpoint 2 verified: extensions/rows

Exported BaseDisplay and BasePlot; all built-ins inherit the public contract and
grids/dashboard accept external subclasses. Dataclass extensions resolve controls;
default BasePlot figure/render and customise are available. Existing batching is
preserved. ScatterPlot/LinePlot and engine.rows project selected columns after
stages, preserve duplicate x/null y, omit null x and reject explicit scoped filters.
Lines sort by x within groups with optional tie order. No sampling/capping occurs.

123 tests pass; four focused tests cover custom Plotly/native displays, controls,
hidden-query suppression, grids, duplicates, ordering, projection and columns.
Demand's residual scatter renders against full data. Million-row benchmark passes;
the one-day row example sends 2,740 points / 66,689 JSON bytes, 0.0043 s query in
this local run. Docs/API examples are in dashboard-engine.md and authoring.md.

### Checkpoint 3 verified: exact binary ROC/AUC

ROCPlot and engine.roc return exact per-score tied thresholds, a separate AUC frame
and per-model diagnostic dictionary (ROCResult). Shared/static filters and column
stages apply; explicit scopes are rejected. Null pairs/weights and zero weights
are excluded; other non-null invalid binary/probability/weight values raise.
Single-class/empty populations have null AUC, empty curves and reasons. Curves
include the origin and all tied-score blocks, with no point reduction. Tables can
reuse primary curves; legend/captions show AUC and eligibility, and overrides run last.

130 tests pass, including seven ROC tests with independent pairwise weighted AUC.
OOT/Silver AUC matches saved sklearn results within 1e-12: logistic 0.6015718752,
GBM 0.6040630778 (99,655 exact threshold points combined). Demand renders with ROC.
Million-row weighted tied-score benchmark: 101 points, AUC 1, 0.0339 s query /
0.0007 s cached locally. Exact curves may approach raw row counts; no caps/sampling.
No runtime fitting or dependencies added. Full API/limits are in dashboard-engine.md.

### Checkpoint 4 verified: runner/themes and final audit

run accepts a Dashboard or factory, configures the page first and centralises
expected data/configuration errors, unexpected-error logging and stop/rerun flow.
All four starters and main.py use it, retaining author captions/missing-data
instructions. Streamlit's native TOML chart palettes replace hardcoded categorical
colours, preserving series/reference and grouped/distribution coordination.
Native Plotly is the fallback outside an app. Trace meta identifies role, metric,
source and grouping values; author callbacks run last. Theme examples and separate
process commands are documented, with no independent style/theme-selection API.

Final suite: **142 tests pass**, including full-data integration of all four
starters, exact rank/filter comparisons, saved ROC evaluation and scenario identities.
Million-row benchmark passes: filtered stats 7 rows / 0.0163 s, exact weighted ROC
101 thresholds / 0.0357 s, and explicitly filtered raw scatter 2,740 rows / 66,822
JSON bytes. Existing windows, controls, distribution and analytical checks pass.
Both light/dark TOML themes were visually inspected in the browser; reference and
grouped bar/line/histogram/box coordination were checked. Local preview processes
were stopped afterwards. All original data files are byte-unchanged; no dependency
or generator changes, commit or release. Authored no_activity default, solid
one-way lines, all-cover demand default and existing starter content are preserved.

The authoring entry point is **authoring.md**; full signatures and frame contracts
are in dashboard-engine.md. **battle-test-verification.md** records the completion
audit, actual commands and remaining friction (payloads, explicit competitive
populations, returned-product weighting, deliberate rolling restrictions and
future joins/dashboard authoring). Do not automatically implement those as new scope.

## Future priorities: authoring documentation first

The agreed future direction is recorded in [ROADMAP.md](ROADMAP.md). The initial
manual is now available in [authoring.md](authoring.md). The most
important future development is accurate, runnable authoring documentation that
enables GitHub Copilot, Codex, Claude Code, Cursor and similar coding agents to
implement an author's dashboard specification using DuckNDash's existing Python
components. Broader documentation/authoring refinement remains future work, not an
instruction to start implementing roadmap items automatically.

Product emphasis: assemble familiar business dashboards from ready-made
components in Python, analogous to the authoring experience of Power BI with code
instead of a GUI. The analytical engine supports that component-based experience.
Continue battle testing and use its friction/examples to inform the manual.
Packaging/public distribution and deployment recipes are future items. A bespoke
MCP layer is deferred: documentation and ordinary code authoring come first.

## Dashboard starters

Added four editable root-level Streamlit scripts for the main Duck and Cover
datasets: trading_dashboard.py, competitor_dashboard.py, demand_dashboard.py and
scenario_dashboard.py. Launch with `uv run --locked streamlit run <script>`; see
README.md for commands and the example displays. These are starting templates,
not completed analytical dashboards. Each exposes build_dashboard(data_dir=...)
and includes comments suggesting extensions. They use `import duckndash as dnd`.

Trading demonstrates metrics/derived conversion, applied grain, time series,
one-way and a summary. Competitors uses returned offers, defaulting to PondCompare
and all tiers; no response-rate or matched-panel claims. Demand defaults to OOT/all covers
and includes actual/predicted rates, Brier scores and double lift. Scenarios derives
expected sales/premium rowwise and groups all comparisons by scenario, including
ScenarioTable versus base. No truth joins or model fitting are needed. Supporting
truth/panel/event files are left as extension inputs.

All four starters were rendered against the full committed datasets with Streamlit
AppTest; trading filter Apply/Clear and applied grain were also exercised. All
110 existing tests pass. Existing demo, engine, generator and generated artifacts
remain unchanged.

Competitor snapshot time series must use `missing_dates="no_activity"`: the
collections are monthly observations, so unobserved intervening dates must not
trigger the engine's daily completeness check for unknown data. The starter uses
monthly grain. Verified all 10 insurers have 18 non-null monthly means matching
direct SQL over the returned offers; the Streamlit dashboard renders successfully.

## Completed build: Duck and Cover datasets

The agreed specification is retained in
[duck-and-cover-data-plan.md](duck-and-cover-data-plan.md), now implemented. Full
schema/process/validation documentation is in [duck-and-cover-data.md](duck-and-cover-data.md).
The local handoff/plan edits were preserved.

Default outputs are in **data/duck_and_cover/** (about 109 MiB):

| File | Rows |
|---|---:|
| trading.parquet | 300,000 |
| competitor_risks.parquet | 3,000 |
| competitor_quotes.parquet | 3,833,072 |
| demand_evaluation.parquet | 900,000 |
| pricing_scenarios.parquet | 90,000 (30,000 paired OOT quotes) |
| events.parquet | 6 |
| trading_truth.parquet | 300,000 |
| risk_truth.parquet | 195,000 (153,220 actually quoted) |
| competitor_response_truth.parquet | 1,620,000 |
| traffic_expectations.parquet | 13,104 |

Supporting JSON files record demand assumptions, competitor products/appetites,
actual fitted model configuration/evaluation, accounting/scenario/planted-effect
reference results and the full manifest (schemas, counts, seed, versions, hashes,
source provenance and reproduction command). Two fitted .joblib pipelines are
included. validation.json reports **211 passing checks**; reproducibility.json
records actual content comparison against a second full generation.

```sh
uv sync --locked --group generation
uv run --locked --group generation python scripts/generate_duck_and_cover.py
uv run --locked --group generation python scripts/generate_duck_and_cover.py --validate-only
uv run --locked --group generation python -m unittest discover -s tests

# Reproduce into a separate directory, then compare:
uv run --locked --group generation python scripts/generate_duck_and_cover.py \
  --seed 42 --trading-rows 300000 --panel-risks 3000 --scenario-sample 30000 \
  --output-dir /tmp/duck-and-cover-default-reproduction
uv run --locked --group generation python scripts/generate_duck_and_cover.py \
  --validate-only --output-dir data/duck_and_cover \
  --compare-to /tmp/duck-and-cover-default-reproduction
```

Generation refuses existing files; use a new directory or explicit --overwrite
for intentional regeneration. Small profiles use --trading-rows, --panel-risks and
--scenario-sample with the same process, real training and validators. The default
seed is 42; all timestamps are timezone free and monetary outputs are decimal(18,2).

- The market shares correlated, persistent risk/claims factors and joint complete-
  offer demand across trading and scenarios. Independent seeded streams isolate
  risks, traffic, pricing, outcomes, failures and the other generation stages.
- Both classifiers are actual sklearn fits over all 533,883 training product rows.
  Holdout periods are not used to fit encoders/scalers. Quote-time features exclude
  outcomes, IDs and latent truth. Independent binary forecasts may sum above one;
  scenario probabilities instead come from the coherent latent choice process.
- Competitor submissions do not age; stable risk/site IDs repeat over month,
  insurer and product. Failures create no offer placeholders and are separately
  recorded. Different products per tier and the product/scenario multiplicities
  require care when joining/counting; see the schema guide.
- Public prices include fixed 10% MDD where applicable; larger flocks increase but
  do not guarantee eligibility. Scenario costs and £20 expense stay fixed while
  rounded offers are re-scored; profit is probability weighted, not conditional.
- The full suite was generated, validated and independently regenerated. All
  Parquet, model/config artifacts and reference/validation reports match. Only
  the manifest reproduction command's output-directory path differs.
- The full **110-test suite passes** with the generation group. Original runtime
  versions, project metadata, DuckNDash modules, main.py, fixtures.py and existing
  data fixtures were verified unchanged. No dashboards or analytical/plot code
  were added or modified. This work is recorded as v3.2.

The data build above was completed in v3.2. Dashboard construction and battle
testing now have the starter scripts described at the top of this handoff;
record capability gaps/friction as the analysis grows. Generated data and model
artifacts are included in the v3.2 commit.

### Follow-up: stronger observable demand signal

Implemented the requested demand adjustment after diagnosing weak model results.
Age, breed, region and flock now influence budgets and cover preferences separately
from claims costs; young ducks and Runner/Call breeds have extra price sensitivity.
Hidden budget/preference/elasticity variation is smaller, while random purchases,
the existing calendar events and OOT demand shift remain. Coefficients are recorded
in demand_assumptions.json. No model tuning, new model features or truth leakage.

Full seed-42 OOT pooled product AUC improved from **0.5630 to 0.6169** (logistic)
and **0.5708 to 0.6501** (GBM); the latent-probability diagnostic scores 0.6748.
The same configurations were retrained on regenerated outcomes. Product purchase
rates changed, so raw before/after log loss is not directly comparable. The full
suite was regenerated twice with matching content, all 211 validation checks and
110 tests pass, and schema/row counts remain as above. Two new statistical checks
guard observable-versus-hidden demand variation; a new test holds offers fixed
to verify meaningful observable demand effects. Engine, demo, original fixtures
and original locked dependency versions remain unchanged. See the data guide for
the measured signal balance, model results and scenario tradeoffs.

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

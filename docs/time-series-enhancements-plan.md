# Time-series annotations, averages and intraday windows

Status: agreed on 13 November 2026; implemented on 14 November 2026. Read HANDOFF.md and the
current usage guide first. Preserve existing local edits.

## Summary

Add separate date and datetime annotations, per-series aggregate reference lines,
second/minute/hour display grains and elapsed-duration rolling metrics.

Authors prepare timezones and choose reporting ranges. No timezone conversion,
automatic sampling or point-count limits. Preserve calendar semantics, controls,
batching and local edits. Synthetic data and battle testing follow this build.

## Public API

### Separate annotation types

```python
DateAnnotation("2026-11-13", "Rating update")
DatetimeAnnotation("2026-11-13 14:30:00", "Deployment")
DatetimeAnnotation("2026-11-13T14:30:00.250", "Incident")

TimeSeriesPlot("Conversion", y="conversion", annotations=(
    DateAnnotation("2026-11-13", "Rating update"),
    DatetimeAnnotation("2026-11-13T14:30:00", "Deployment"),
))
```

- Export immutable DateAnnotation(at, text) and DatetimeAnnotation(at, text).
- DateAnnotation accepts Python date objects and strictly yyyy-mm-dd strings.
  Reject datetime objects/timestamp strings rather than discarding their time.
- DatetimeAnnotation accepts Python datetime objects and ISO timestamp strings
  with space or T separator. Require a time component; preserve fractional
  seconds supported by Python datetime.
- Both accept timezone-free values only; authors align annotations/data upstream.
- Dates are positioned at midnight; datetime annotations use exact timestamps.
- TimeSeriesPlot.annotations=() accepts either type, singly or in a mixed collection.
- Render neutral dashed vertical lines with labels above the plotting area.
- Combine entries resolving to the same coordinate into one line, joining labels
  with line breaks in author order, including dates and midnight datetimes.
- Positions do not change with grain. Omit markers outside effective reporting
  bounds and do not expand the range to include them.
- Presentation settings do not affect analytical cache keys. Shaded periods and
  point callouts remain excluded.

### Aggregate average lines

```python
TimeSeriesPlot("Conversion by product", y=("conversion", "planned_conversion"),
               group_by=("product",), average_lines=True)
```

- Default average_lines=False. One reference per metric/group, or per metric
  when ungrouped. No additional pooled reference when groups are supplied.
- Recalculate metrics from underlying reporting-period rows, preserving filters
  and scopes. Do not average plotted points or period/group ratios.
- For rolling metrics, use their unwindowed source over the reporting period.
  Recursively remove rolling wrappers from derived dependencies, keeping expressions.
- Use plot x to define the reference population, including alternate-column windows.
- Solid lines match their series' explicit colours and span first to last non-null
  displayed points, including legitimate zero-filled points.
- Omit null references/all-null series. Singletons retain a label at their sole
  coordinate without inventing an extent.
- Label the metric-formatted value above the right endpoint. Reserve space;
  automatic label collision avoidance is excluded.
- Link references to main-series legend toggles without separate entries.
- Run customise after annotations/references are added.

### Duration windows

```python
RollingMetric(failures, DurationWindow(minutes=5), name="failures_5m")
```

- Export immutable DurationWindow accepting exactly one of seconds=, minutes=,
  hours=, plus optional column=.
- Accept positive integer durations or Control references. Preserve existing
  Apply/resolution behaviour; configurable metrics require explicit stable names.
- Generate fixed-window suffixes 5s, 5min or 5h, with descriptive labels.
- Evaluate (endpoint - duration, endpoint], independently of display grain.
- Preserve scopes, derived dependencies, pre-reporting history and final null
  replacements. Default column to x; alternate timestamps retain cohort semantics.
- Reject nested rolling metrics. Keep CalendarWindow calendar-period semantics
  and NumericWindow behaviour unchanged.
- Window sums are totals; authors explicitly define rates when needed.

## Timestamp processing and integration

- Add "second", "minute" and "hourly" grains to QuerySpec/TimeSeriesPlot,
  including control bindings.
- Intraday x must be timestamp. Return chronological bucket starts and preserve
  subsecond filtering precision; no time-of-day pooling across days.
- Accept date or datetime bounds: dates cover whole days; datetime bounds are
  inclusive exact instants. Normalise before intersecting query/filter bounds.
- Honour exact datetime bounds even at daily/coarser grains.
- Use non-overlapping primary buckets. Evaluate rolling metrics immediately before
  the next bucket boundary, capped by the inclusive reporting endpoint. Handle
  source timestamp precision explicitly to avoid lost/double-counted boundaries.
- Display/bucket timezone-free prepared timestamps as supplied.
- Complete intraday axes at selected grain. Under no_activity, empty additive
  buckets become zero; ratios retain existing null behaviour.
- Under unknown, empty raw intraday buckets are unknown; retain existing
  daily/coarser coverage rules.
- Calendar rolling completeness stays calendar-day based. Duration completeness
  requires observations in each declared-unit bucket intersecting the interval;
  document that this is bucket coverage, not continuous-ingestion proof.
- Document second-level output size (86,400 points/day/group) without imposing limits.

### Engine and UI

- Extract shared reporting-bound resolution for primary, rolling and average queries.
- Add engine.time_series_averages(spec), returning group/metric columns without
  mutating the active registry. Cache by effective population/resolved definitions;
  reuse across display grains when populations match.
- Extend figure_from_data(..., average_frame=None): require references when enabled;
  never infer them from plotted points.
- data() and plot-derived tables retain primary results only. Preserve batching,
  engine lifetime and metric-update caching.
- Keep date_range as a whole-day timestamp selector.
- Add Filter(..., widget="datetime_range") with paired ISO datetime text inputs,
  source-bound defaults/hints and unrestricted blank endpoints. Invalid/reversed
  inputs prevent group application; preserve independent Apply/Clear.
- Integrate DurationWindow with registration, dependency traversal, controls,
  generated labels and cache fingerprints.

## Tests and handover

- Annotations: separate input contracts, midnight merging, timestamp precision,
  author order, clipping and grain-independent coordinates.
- Averages: unequal-denominator ratios, multiple metrics/groups, scopes, derived/
  rolling sources, alternate columns, partial periods, nulls, singletons, colours
  and linked legend behaviour.
- Intraday: second/minute/hour boundaries, midnight crossings, subseconds,
  inclusive endpoints, mixed bounds and missing intervals.
- Duration: membership endpoints, grain independence, history, alternate columns,
  ratios, missing coverage and controls.
- Regression: calendar/numeric windows, filter Apply/Clear, batching, cache
  invalidation, session isolation and mixed displays.
- Run the full unittest suite. Extend benchmarks with short-range second-level
  traffic, duration metrics and averages; verify totals, boundaries and cache reuse.
- Update exports, demo, README, guide and handoff with examples/precise semantics.
- Builder: inspect current code, preserve local edits, implement and verify this
  wave only. Leave synthetic data and battle testing for the next phase.


## Completion

Implemented the annotation types, per-series unwindowed aggregate references,
intraday grains, DurationWindow, shared exact bounds and datetime-range filters.
Prepared figures accept average_frame and optional reporting_bounds; normal
engine-backed figures supply exact bounds automatically. Native nanosecond bucket
arithmetic includes explicit flooring before DuckDB calendar operations to avoid
rounding across boundaries. Existing local edits and calendar/numeric semantics
were preserved. All 100 tests pass, and the million-row benchmark includes
short-range traffic, duration membership, references and cross-grain cache reuse.
The subsequent synthetic-data and battle-testing phase remains deferred.

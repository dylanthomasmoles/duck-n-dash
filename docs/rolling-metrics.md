# Rolling metrics: period values, then SQL AVG

This specification supersedes the earlier raw-row rolling, coverage checks and
manual-divisor fixes. All RollingMetric instances now calculate averages.

```python
import duckndash as dnd

quotes = dnd.Metric('quotes', 'COUNT(*)')  # missing periods stay NULL
sales = dnd.Metric('sales', 'SUM(CAST(sold AS INTEGER))', null_value=0)
conversion = dnd.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)')
weekly_quotes = dnd.RollingMetric('quotes', dnd.CalendarWindow('weeks', 7),
                                 name='weekly_quotes')
rolling_conversion = dnd.RollingMetric('conversion', dnd.CalendarWindow('weeks', 7),
                                      name='rolling_conversion')
```

## Calculation order

1. Apply shared filters and each base metric's named scopes. Aggregate source
   rows into period values for each group. Missing temporal periods are NULL,
   including absent COUNT buckets; an observed COUNT of zero remains zero.
2. Apply explicit base-metric `null_value` replacements. `fill='activity'` limits
   replacements to first/last observed source periods per group. `fill='all'`
   permits replacements throughout the required period grid. Scopes and metric
   values do not establish or shorten shared activity.
3. Apply SQL `AVG` to those values inside the window. Zeros count, NULLs are
   ignored, all-NULL windows are NULL, and startup uses available history at once.
   NULL periods occupy calendar positions and never extend or reset the window.
4. For derived sources, average base dependencies independently, then evaluate
   the formula graph. Nested derived metrics are supported; intermediate derived
   formulas are not averaged again and their null replacements are not inserted.
   Explicit authored SQL COALESCE/NULLIF retains its meaning. Cycles and nested
   rolling metrics are rejected.
5. Mask the rolling output outside its reporting activity when fill='activity'.
   Rolling fill defaults to its source's policy. It does not override source
   period replacement settings or replace an all-NULL average afterward.

For a three-period window, `10, NULL, 20, 40` produces `10, 10, 15, 30` inside
activity. With explicit zero replacement, those inputs become `10, 0, 20, 40`
and produce `10, 5, 10, 20`. A gap does not poison subsequent windows.

For derived conversion the result is `AVG(period_sales) / AVG(period_quotes)`.
Each dependency can have different non-NULL periods. To average period ratios
instead, define a base Metric with the aggregate ratio SQL. Missing values and
zeros remain the author's choices, not properties inferred from the expression.

## Windows and display sampling

Calendar windows include the current calendar period and preceding N-1 periods.
Weeks use Monday bucket dates from `date_trunc('week', date)`, including weeks
crossing years. Neither week number alone nor ordinary year/week pairs are keys.

Every temporal query/plot requires an explicit x; Dataset has no time_column.
A rolling window without column uses that axis. Overall reporting populations
use explicit date-column range predicates, never QuerySpec start/end.

Display grain remains independent. Each point is evaluated at display-period end,
capped by the exact reporting endpoint. Historical periods are complete; current
and other boundary periods contain only observations through that endpoint.
Partial periods count once without extrapolation. Explicit date filters restrict
the input rows for all windows, including windows on the reporting axis and
windows on an alternate date column. Plot or query start/end bounds set the
display range. Earlier rows that pass the filters can enter the window. Future
observations cannot enter a point.

Duration windows retain exact `(endpoint-duration, endpoint]` membership. Values
are aggregated into seconds/minutes/hours according to the DurationWindow unit.
Boundary buckets are intersected with those exact bounds; each partial bucket
counts once. Fractional endpoints can intersect N+1 unit buckets for an N-unit
duration. Empty buckets follow metric null/fill settings before averaging.

Numeric windows retain inclusive `[endpoint-width, endpoint]` membership. Values
are aggregated at distinct observed numeric coordinates per group before averaging.
Duplicate source coordinates form one metric value. No continuous numeric grid
is invented; temporal activity filling does not apply to numeric coordinates.

## References and execution

Mean references use unwindowed source-period values at the rolling calendar or
duration unit grain, even if display sampling differs. Overall references evaluate
the unwindowed source over the reporting population. Neither averages plotted
rolling points. A derived source's mean reference averages its period formulas;
it can differ from a formula of independent dependency averages.

DuckDB owns execution. A query-local compiler shares compatible period grids,
base period values and average results across dependencies. Bounded snapshot
periods preserve exact boundary membership without completing source rows.
Result caches, applied Controls, shared/static filters and session isolation remain.

## Breaking API migration

- Remove Dataset.missing_dates. There are no completeness/coverage checks.
- Remove additive from Metric/DerivedMetric and all helper constructors. There
  are no implicit zeros; write null_value=0 where zero is intended.
- Remove RollingMetric.aggregation. Every rolling metric is a period average,
  including numeric/duration windows. Existing rolling totals change meaning.
- Remove RollingMetric.null_value. Configure replacements on source metrics;
  use a separately named source if different plots need different input policies.
- RollingMetric keeps source/window/name/alias/format/fill. Default generated names
  remain source + window suffix; the temporary `_mean` suffix is no longer added.
- Keep intentional SQL zero definitions such as COALESCE where appropriate.
  Explicit replacements also affect ordinary nonrolling uses of that metric.
- Update expected values that formerly represented window totals or global
  missing-date rejection. Do not change preparation SQL to compensate.

The four dataset dashboards remain flexible examples, not regression contracts.
Tests target general functionality with controlled fixtures and independent oracles.

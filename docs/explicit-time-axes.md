# Explicit time axes: migration from Dataset.time_column

Dataset describes paths, preparation SQL and column stages. It no longer accepts
time_column and does not infer a preferred date from its schema or filters.

```python
import duckndash as dnd

dataset = dnd.Dataset('quotes.parquet')
quote_trend = dnd.TimeSeriesPlot('Quote trend', x='quote_date', y='quotes')
inception_trend = dnd.TimeSeriesPlot('Inception trend', x='inception_date', y='quotes')
query = dnd.QuerySpec(('quotes',), x='quote_date', grain='weekly')
```

Remove time_column from Dataset and put that column on each temporal plot/query's
x. TimeSeriesPlot requires a nonempty x, as does QuerySpec for every grain other
than overall. Missing axes fail before SQL execution; schema/type validation still
checks that calendar axes are dates/timestamps and intraday axes are timestamps.
Engine temporal bounds/reference helpers also require the query's explicit axis.

Overall queries retain optional x for ordinary grouping and numeric rolling.
They reject start/end, even when x is present: an overall x is not a reporting-date
preference. To restrict the population, use an explicit range predicate:

```python
from datetime import date

total = dnd.QuerySpec(('quotes',), filters=(
    dnd.Predicate('quote_date', 'range', (date(2026, 1, 1), date(2026, 1, 31))),
))
```

This returns a total, without grouping by quote_date. Filters apply before
post-filter derived columns. A range filter on another date column does not
select or replace the plot/query axis.

Rolling window.column defaults to the explicit query axis. Alternate window
columns, reporting-axis cohort constraints and retained history work as before.
QuerySpec start/end keep inclusive date/datetime semantics for calculation
bounds. TimeSeriesPlot start/end set the viewport. Raw first-period reporting
aggregation and rolling pre-reporting history keep their existing distinction.

Figures, annotations, activity spans, bounds and references use the same explicit
axis. Queries on different date columns retain separate cache/batching identities.
Prepared figure_from_data callers supply query.x or its existing explicit x
argument; no Dataset fallback is available. The internal engine _time_column
helper remains a schema validator, not a Dataset property.

This is a breaking API change without a compatibility shim. Source SQL, time
bucket definitions, rolling formulas and non-temporal aggregation are unchanged.

# DuckDB Streamlit dashboard engine

A code-first dashboard library: Parquet → DuckDB → Polars results → Plotly graph_objects → Streamlit.

```sh
uv sync --locked
uv run --locked streamlit run main.py
uv run --locked python -m unittest discover -s tests
```

The bundled demo contains synthetic daily pricing data. Regenerate it with `uv run python fixtures.py`.

See **[the v1 class and usage guide](docs/dashboard-engine.md)** for complete examples, filter behaviour, time semantics, bins and extension points. The example app in [main.py](main.py) uses both plot templates and independent filter groups.

## Minimal dashboard

```python
from dashboard_engine import (
    Dashboard, Dataset, Metric, Filter, FilterGroup, XYPlot, RollingMetric, CalendarWindow,
)

Dashboard(
    "Trading",
    Dataset("data/quotes.parquet", time_column="date", missing_dates="no_activity"),
    metrics=(
        Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)",
               alias="Net income per quote", format=".2f"),
        RollingMetric("nipq", CalendarWindow(periods=28)),
    ),
    filters=(FilterGroup("Products", (Filter("product"),)),),
    plots=(XYPlot("Rolling NIPQ", x="date", y=("nipq", "nipq_28d"), grain="daily"),),
).render()
```

All reading, filtering, binning and aggregation run in DuckDB. Polars holds final results and supplies Plotly series; project code does not import pandas. Streamlit currently installs pandas transitively.

For sales-only selections that preserve all quote denominators, see [scoped filters and derived metrics](docs/dashboard-engine.md#scoped-filters-and-derivedmetric-sales-selection-with-all-quotes).

For scatter, line and spline styling, see [customise examples](docs/dashboard-engine.md#plot-styling-with-customise).

## Container

```sh
docker build -t dashboard-engine .
docker run --rm -p 127.0.0.1:8080:8080 dashboard-engine
```

The app accepts Cloud Run's `PORT` environment variable. This v1 reads bundled/local Parquet; it does not query BigQuery. `pricing.py` and its original plan fixtures remain as a separate legacy example and regression tests, outside the new engine.

## Current limits

Local paths/globs only, one prepared dataset, trusted author SQL, calendar-date resolution and one query at a time per dashboard session. Use UTC/business-date preparation SQL for timestamp inputs. Benchmark your own data before selecting production memory and concurrency settings; no claim of production validation across 1–20 GB is made.

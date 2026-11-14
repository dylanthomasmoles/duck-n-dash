"""Runnable example: uv run streamlit run main.py."""
from pathlib import Path
from datetime import datetime

import streamlit as st

from dashboard_engine import (
    BinSpec, Dashboard, Dataset, Filter, FilterGroup, Metric, DerivedMetric, OneWayPlot,
    XYPlot, TimeSeriesPlot, RollingMetric, CalendarWindow, Control, ControlGroup, PlotGroup, BarPlot, HistogramPlot, BoxPlot,
    HeatmapPlot, DoubleLiftPlot, DataTable, ScenarioTable, KPICard, QuerySpec, DateAnnotation, DatetimeAnnotation, DurationWindow,
)


def build_dashboard():
    dataset = Dataset(str(Path(__file__).parent / "data" / "quotes.parquet"),
                      time_column="date", missing_dates="no_activity",
                      preparation_sql="""
                          SELECT *, CAST(date AS TIMESTAMP) + age * INTERVAL '1 second' AS event_time,
                              net_income / NULLIF(quotes, 0) AS actual_response,
                              planned_income / NULLIF(quotes, 0) AS current_prediction,
                              planned_income / NULLIF(quotes, 0) * (1 + (age - 45) / 1000.0) AS candidate_prediction
                          FROM source
                      """)

    nipq = DerivedMetric("nipq", "income / NULLIF(quotes, 0)", "Net income / quote", ".2f")
    rolling_days = Control("rolling_days", "number", 7, label="Rolling days")
    display_grain = Control("display_grain", "selectbox", "daily",
                            options=("daily", "weekly", "monthly", "annually"))
    display_others = Control("display_others", "checkbox", True, label="Display others")
    metrics = (
        Metric("quotes", "SUM(quotes)", "Quotes", ",.0f", additive=True),
        Metric("income", "SUM(net_income)", "Net income", ",.0f", additive=True),
        nipq,
        RollingMetric("quotes", DurationWindow(seconds=30, column="event_time"), name="quotes_30s"),
        RollingMetric(nipq, CalendarWindow(periods=rolling_days), name="nipq_rolling"),
        Metric("planned_nipq", "SUM(planned_income) / NULLIF(SUM(quotes), 0)", "Planned income / quote", ".2f"),
    )

    customer_filters = FilterGroup(name="Customer", filters=(Filter("age", label="Age", widget='numeric_range'),), title='Customer Filters')

    rolling_trend = TimeSeriesPlot("NIPQ and rolling average", x="date", y=("nipq", "nipq_rolling"), grain=display_grain,
                    customise=lambda fig: fig.update_traces(mode="lines", line_shape="spline",
                                                          selector=lambda trace: trace.name.startswith("Net income / quote · ")))

    return Dashboard(
        "Pricing dashboard engine", dataset, metrics,
        filters=(
            FilterGroup("products", (Filter("product", label="Product line"), Filter("channel", label="Sales channel")), title="Product features"),
            FilterGroup("reporting", (Filter("date", "date_range"),), title="Reporting period"),
            customer_filters,
        ),
        controls=(ControlGroup("smoothing", rolling_days, title="Smoothing"),
                  ControlGroup("display", (display_grain, display_others), title="Display")),
        plots=(
            PlotGroup("Trading trends", (
                TimeSeriesPlot("Income per quote", y=("nipq", "planned_nipq"), grain="weekly",
                               average_lines=True, annotations=(DateAnnotation("2026-03-01", "Illustrative rating update"),)),
                rolling_trend,
                XYPlot("Dylans Test Plot A", x="age", y="quotes"),
                XYPlot("Dylans Test Plot B", x="age", y="quotes"),
                XYPlot("Dylans Test Plot C", x="age", y="quotes"),
            ), max_columns=3),
            PlotGroup("Factor diagnostics", (
                OneWayPlot("Product one-way", x="product", bar="quotes", y="nipq", display_others=display_others, max_categories=2),
                OneWayPlot("Age one-way", x="age", bar="quotes", y=("nipq", "planned_nipq"), bins=BinSpec(n=10), group_by=("product",), shared_bars=True, display_others=display_others),
            ), max_columns=2),
            PlotGroup("Distributions", (
                BarPlot("Quote volume by age", x="age", y="quotes", bins=BinSpec(n=10), group_by="product"),
                HistogramPlot("Customer age distribution", x="age", group_by="product",
                              normalization="probability_density", marginal="box"),
                BoxPlot("Age summaries by channel", x="age", group_by="channel"),
            ), max_columns=2),
            PlotGroup("Analytical displays", (
                KPICard("Total quotes", metric="quotes"),
                KPICard("Overall NIPQ", metric="nipq"),
                DataTable("Weekly trading", query=QuerySpec(("quotes", "nipq"), grain="weekly")),
                DataTable.from_plot("Rolling trend data", rolling_trend),
                ScenarioTable("Products versus Home", scenario_column="product", base="Home",
                              metrics=("quotes", "nipq"), group_by="channel"),
                HeatmapPlot("NIPQ by age and channel", x="age", y="channel", z="nipq",
                            x_bins=BinSpec(n=5), rank_by="quotes", hover_metrics=("quotes",)),
                DoubleLiftPlot("Illustrative paired predictions", actual="actual_response",
                               base_prediction="current_prediction", candidate_prediction="candidate_prediction",
                               exposure="quotes", buckets=4),
            ), max_columns=1),
            PlotGroup("Intraday example", (
                TimeSeriesPlot("First-day event traffic", x="event_time", y=("quotes", "quotes_30s"),
                               grain="second", start=datetime(2026, 1, 1), end=datetime(2026, 1, 1, 0, 1, 30),
                               average_lines=True,
                               annotations=(DatetimeAnnotation("2026-01-01 00:00:45", "Illustrative deployment"),)),
            ), max_columns=1),
        ),
    )


def main():
    st.set_page_config(page_title="Dashboard engine", layout="wide")
    try:
        build_dashboard().render()
    except ValueError as error:
        st.error(f"Dashboard configuration error: {error}")
    except Exception:
        import logging
        logging.exception("Dashboard failed")
        st.error("Unable to load dashboard. Generate the example data with `uv run python fixtures.py` and check the logs.")


if __name__ == "__main__":
    main()

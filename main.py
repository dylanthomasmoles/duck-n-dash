"""Runnable example: uv run streamlit run main.py."""
from pathlib import Path

import streamlit as st

from dashboard_engine import (
    BinSpec, Dashboard, Dataset, Filter, FilterGroup, Metric, OneWayPlot,
    XYPlot, RollingMetric, CalendarWindow,
)


def build_dashboard():
    dataset = Dataset(str(Path(__file__).parent / "data" / "quotes.parquet"),
                      time_column="date", missing_dates="no_activity")
    nipq = Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)", "Net income / quote", ".2f")
    metrics = (
        Metric("quotes", "SUM(quotes)", "Quotes", ",.0f", additive=True),
        Metric("income", "SUM(net_income)", "Net income", ",.0f", additive=True),
        nipq,
        RollingMetric(nipq, CalendarWindow(), alias="NIPQ · 7DMA"),
        Metric("planned_nipq", "SUM(planned_income) / NULLIF(SUM(quotes), 0)", "Planned income / quote", ".2f"),
    )

    customer_filters = FilterGroup(name="Customer", filters=(Filter("age", label="Age", widget='numeric_range'),), title='Customer Filters')

    return Dashboard(
        "Pricing dashboard engine", dataset, metrics,
        filters=(
            FilterGroup("products", (Filter("product", label="Product line"), Filter("channel", label="Sales channel")), title="Product features"),
            FilterGroup("reporting", (Filter("date", "date_range"),), title="Reporting period"),
            customer_filters,
        ),
        plots=(
            XYPlot("Income per quote", y=("nipq", "planned_nipq"), grain="weekly", controls=True),
            XYPlot("NIPQ and 7DMA", x="date", y=("nipq", "nipq_7d"), grain="daily", controls=True,
                   customise=lambda fig: fig.update_traces(mode="lines", line_shape="spline",
                                                          selector=dict(name="NIPQ · 7DMA"))),
            OneWayPlot("Product one-way", x="product", bar="quotes", y="nipq", other_control=True),
            OneWayPlot("Age one-way", x="age", bar="quotes", y=("nipq", "planned_nipq"), bins=BinSpec(n=10), group_by=("product",), shared_bars=True),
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

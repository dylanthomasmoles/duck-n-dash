"""Runnable example: uv run streamlit run main.py."""
from pathlib import Path

import streamlit as st

from dashboard_engine import (
    BinSpec, Dashboard, Dataset, Filter, FilterGroup, Metric, OneWayPlot,
    QuerySpec, XYPlot,
)


def build_dashboard():
    dataset = Dataset(str(Path(__file__).parent / "data" / "quotes.parquet"),
                      time_column="date", missing_dates="no_activity")
    metrics = (
        Metric("quotes", "SUM(quotes)", "Quotes", ",.0f", additive=True),
        Metric("income", "SUM(net_income)", "Net income", ",.0f", additive=True),
        Metric("nipq", "SUM(net_income) / NULLIF(SUM(quotes), 0)", "Net income / quote", ".2f"),
        Metric("planned_nipq", "SUM(planned_income) / NULLIF(SUM(quotes), 0)", "Planned income / quote", ".2f"),
    )
    return Dashboard(
        "Pricing dashboard engine", dataset, metrics,
        filters=(
            FilterGroup("products", (Filter("product"), Filter("channel")), title="Product features"),
            FilterGroup("reporting", (Filter("date", "date_range"),), title="Reporting period"),
        ),
        plots=(
            XYPlot("Income per quote", QuerySpec(("nipq", "planned_nipq"), grain="weekly"), controls=True),
            XYPlot("Rolling NIPQ by product", QuerySpec(("nipq",), grain="daily", group_by=("product",), rolling_days=28)),
            OneWayPlot("Product one-way", "product", "quotes", ("nipq",), other_control=True),
            OneWayPlot("Age one-way", "age", "quotes", ("nipq", "planned_nipq"), bins=BinSpec(n=10)),
        ),
    )


def main():
    st.set_page_config(page_title="Dashboard engine", layout="wide")
    try:
        build_dashboard().render()
    except Exception:
        import logging
        logging.exception("Dashboard failed")
        st.error("Unable to load dashboard. Generate the example data with `uv run python fixtures.py` and check the logs.")


if __name__ == "__main__":
    main()

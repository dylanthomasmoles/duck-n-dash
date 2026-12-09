"""Copy this example to your project and run it with Streamlit.

It creates a tiny Parquet file next to the script. Expect 3 quotes and 2
sales overall, or 2 quotes and 1 sale after applying the Direct filter.
"""
from datetime import date
from pathlib import Path

import polars as pl

import duckndash as dnd


def build_dashboard():
    path = Path(__file__).with_name("demo_quotes.parquet")
    if not path.exists():
        pl.DataFrame({
            "day": [date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 2)],
            "channel": ["Direct", "Partner", "Direct"],
            "sold": [1, 1, 0],
        }).write_parquet(path)

    dataset = dnd.Dataset(str(path))
    metrics = (
        dnd.Metric("quotes", "COUNT(*)", "Quotes", ",.0f"),
        dnd.Metric("sales", "SUM(sold)", "Sales", ",.0f"),
    )
    quote_count = dnd.KPICard("Quote count", "quotes")
    sales_count = dnd.KPICard("Sales count", "sales")
    trend = dnd.TimeSeriesPlot("Quotes by day", x="day", y="quotes", grain="daily")

    return dnd.Dashboard(
        "Trading", dataset, metrics,
        filters=dnd.FilterGroup("channel", dnd.Filter("channel"), title="Channel"),
        layout=(
            dnd.Row(quote_count, sales_count),
            dnd.Markdown("Each row in the source represents one quote."),
            trend,
        ),
    )


if __name__ == "__main__":
    dnd.run(build_dashboard)

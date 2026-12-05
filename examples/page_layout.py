"""Run with uv run --locked python -m streamlit run examples/page_layout.py."""
from pathlib import Path

import duckndash as dnd


def build_dashboard():
    data = Path(__file__).resolve().parents[1] / "data" / "duck_and_cover" / "trading.parquet"
    dataset = dnd.Dataset(str(data))
    metrics = (
        dnd.Metric("quotes", "COUNT(*)", "Quotes", ",.0f"),
        dnd.Metric("sales", "SUM(CAST(sold AS INTEGER))", "Sales", ",.0f"),
        dnd.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)", "Conversion", ".1%"),
    )
    grain = dnd.Control("grain", "selectbox", "weekly", label="Trend grain",
                        options=("daily", "weekly", "monthly"))
    filters = dnd.FilterGroup("customers", dnd.Filter("region"), title="Customers")
    controls = dnd.ControlGroup("trend", grain, title="Trend")

    quote_count = dnd.KPICard("Quote count", "quotes")
    conversion_rate = dnd.KPICard("Quote conversion", "conversion")
    quotes_over_time = dnd.TimeSeriesPlot("Quotes over time", x="quote_datetime",
                                          y="quotes", grain=grain)
    conversion_by_channel = dnd.OneWayPlot("Conversion by channel", x="channel",
                                           bar="quotes", y="conversion")
    channel_summary = dnd.DataTable("Channel summary", query=dnd.QuerySpec(
        ("quotes", "sales", "conversion"), group_by=("channel",)))

    return dnd.Dashboard(
        "Trading performance", dataset, metrics,
        filters=filters,
        controls=controls,
        layout=(
            dnd.Markdown("Trading results for the selected regions."),
            dnd.Row(quote_count, conversion_rate),
            quotes_over_time,
            dnd.Markdown("## Where conversion differs"),
            dnd.Markdown("Each channel uses its own quote count as the denominator."),
            dnd.Row(conversion_by_channel, channel_summary),
        ),
    )


if __name__ == "__main__":
    dnd.run(build_dashboard)

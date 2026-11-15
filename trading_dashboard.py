"""Trading starter: uv run --locked streamlit run trading_dashboard.py."""
from pathlib import Path

import duckndash as dnd
# import streamlit

DATA_DIR = Path(__file__).resolve().parent / "data" / "duck_and_cover"


def build_dashboard(data_dir=DATA_DIR):
    # One source row = one complete quote, including quotes that did not sell.
    dataset = dnd.Dataset(str(data_dir / "trading.parquet"),
                          time_column="quote_datetime", missing_dates="no_activity")
    metrics = (
        dnd.Metric("quotes", "COUNT(*)", "Quotes", ",.0f", additive=True),
        dnd.Metric("sales", "SUM(CAST(sold AS INTEGER))", "Sales", ",.0f", additive=True),
        dnd.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)", "Conversion", ".1%"),
        dnd.Metric("gwp", "SUM(written_premium)", "Written premium (£)", ",.0f", additive=True),
        dnd.DerivedMetric("average_premium", "gwp / NULLIF(sales, 0)", "Premium per sale (£)", ",.2f"),
    )
    grain = dnd.Control("grain", "selectbox", "weekly", label="Trend grain",
                        options=("daily", "weekly", "monthly"))
    return dnd.Dashboard(
        "Duck and Cover · Trading", dataset, metrics,
        filters=(
            dnd.FilterGroup("period", dnd.Filter("quote_datetime", "date_range"), title="Quote period"),
            dnd.FilterGroup("customers", (dnd.Filter("channel"), dnd.Filter("breed"),
                                         dnd.Filter("region")), title="Customers"),
        ),
        controls=dnd.ControlGroup("display", grain, title="Display"),
        plots=(
            dnd.PlotGroup("Headline", (
                dnd.KPICard("Quote count", "quotes"),
                dnd.KPICard("Quote conversion", "conversion"),
                dnd.KPICard("Premium per sale", "average_premium"),
            ), max_columns=3),
            dnd.PlotGroup("Trading examples", (
                dnd.TimeSeriesPlot("Quote volumes", y="quotes", grain=grain),
                dnd.TimeSeriesPlot("Conversion trend", y="conversion", grain=grain,
                                   annotations=(dnd.DateAnnotation("2026-04-01", "Rural flock demand shift"),)),
                dnd.OneWayPlot("Conversion by breed", x="breed", bar="quotes", y="conversion"),
            ), max_columns=2),
            dnd.DataTable("Channel summary", query=dnd.QuerySpec(
                ("quotes", "sales", "conversion", "gwp", "average_premium"), group_by=("channel",))),
        ),
    )
    # Extend here: rolling conversion, age bins, pricing-version or MDD comparisons.
    # Filtering sold=True would change the quote denominator; use metric scopes
    # if adding purchased-product filters that should preserve all quotes.


def main():
    dnd.run(build_dashboard, page_title="Duck and Cover · Trading",
            caption='One row per quote. Conversion includes unsuccessful quotes; premiums are GBP.',
            missing_data_message='Missing generated data. Run `uv run --locked --group generation python scripts/generate_duck_and_cover.py`.')

if __name__ == "__main__":
    main()

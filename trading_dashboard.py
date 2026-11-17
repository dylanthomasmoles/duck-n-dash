"""Trading starter: uv run --locked streamlit run trading_dashboard.py."""
from duckndash import CalendarWindow
from pathlib import Path

import duckndash as dnd
# import streamlit

DATA_DIR = Path(__file__).resolve().parent / "data" / "duck_and_cover"


def build_dashboard(data_dir=DATA_DIR):
    # One source row = one complete quote, including quotes that did not sell.
    dataset = dnd.Dataset(str(data_dir / "trading.parquet"))
    metrics = (
        dnd.Metric("quotes", "COUNT(*)", "Quotes", ",.0f"),
        dnd.Metric("sales", "SUM(CAST(sold AS INTEGER))", "Sales", ",.0f", null_value=0),
        dnd.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)", "Conversion", ".1%"),
        dnd.Metric("gwp", "SUM(written_premium)", "Written premium (£)", ",.0f", null_value=0),
        dnd.DerivedMetric("average_premium", "gwp / NULLIF(sales, 0)", "Premium per sale (£)", ",.2f"),
        dnd.DerivedMetric("premium_per_quote", "gwp / NULLIF(quotes, 0)", "Premium per quote (£)", ",.2f"),
        dnd.RollingMetric("quotes", CalendarWindow(grain='weeks', periods=7), name='quotes_rolling', alias='Quotes per week · 7-week rolling average'),
        dnd.RollingMetric("conversion", CalendarWindow(grain='weeks', periods=7), name='conversion_rolling')
    )
    grain = dnd.Control("grain", "selectbox", "weekly", label="Trend grain",
                        options=("daily", "weekly", "monthly"))

    bootstrap = dnd.BootstrapSpec(
        ("conversion", "average_premium", "premium_per_quote"),
        group_by="pricing_model", draws=1_000, seed=42)

    uncertainty = dnd.BootstrapDisplay(
        "Conversion uncertainty", bootstrap,
        dnd.HistogramPlot("Conversion uncertainty", x="conversion", group_by="pricing_model",
                          normalization="probability_density", bins=dnd.BinSpec(n=40)))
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
                dnd.TimeSeriesPlot("Average weekly quotes (7-week rolling)", y="quotes_rolling", grain=grain, group_by='pricing_model', average_lines="mean", x='quote_datetime',
                style=dnd.PlotStyle(series=(dnd.SeriesStyle(
                    metric="quotes_rolling", role="metric",
                    line=dnd.LineStyle(shape="spline"),
                    marker=dnd.MarkerStyle(show=False)),))),
                dnd.TimeSeriesPlot("Conversion", y="conversion", grain=grain, group_by='pricing_model', average_lines="overall",
                                   annotations=(dnd.DateAnnotation("2026-04-01", "Rural flock demand shift"),), x='quote_datetime'),
                dnd.TimeSeriesPlot("Rolling Conversion", y="conversion_rolling", grain=grain, group_by='pricing_model',
                                   annotations=(dnd.DateAnnotation("2026-04-01", "Rural flock demand shift"),), x='quote_datetime'),
                dnd.OneWayPlot("Conversion by breed", x="breed", bar="quotes", y="conversion", group_by='pricing_model',shared_bars=True),
            ), max_columns=2),
            dnd.DataTable("Channel summary", query=dnd.QuerySpec(
                ("quotes", "sales", "conversion", "gwp", "average_premium"), group_by=("channel",))),
            dnd.PlotGroup("Bayesian uncertainty", (
                uncertainty,
                dnd.BootstrapDisplay("Premium per quote uncertainty", bootstrap,
                    dnd.BoxPlot("Premium per quote uncertainty", x="premium_per_quote", group_by="pricing_model")),
                dnd.BootstrapDisplay("Joint conversion and sold premium", bootstrap,
                    dnd.ScatterPlot("Joint conversion and sold premium", x="conversion", y="average_premium",
                                    group_by="pricing_model", hover_columns="draw")),
                dnd.DataTable.from_plot("Metric credible intervals", dnd.BootstrapDisplay(
                    "Metric credible intervals", bootstrap, uncertainty.display, view="summary")),
            ), max_columns=2),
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

"""Competitor starter: uv run --locked streamlit run competitor_dashboard.py."""
from pathlib import Path

import duckndash as dnd
#import streamlit as st

DATA_DIR = Path(__file__).resolve().parent / "data" / "duck_and_cover"


def build_dashboard(data_dir=DATA_DIR):
    # One row = one returned product offer, not one submitted risk or insurer.
    # Snapshot collections are discrete observations, not daily activity with
    # unknown intervening days. Aggregate the returned rows within each month.
    dataset = dnd.Dataset(str(data_dir / "competitor_quotes.parquet"),
        columns=(
            dnd.Column("screen_id", "(snapshot_month, comparison_site, cover_tier, risk_id)"),
            dnd.Column("screen_rank", """RANK() OVER (
                PARTITION BY snapshot_month, comparison_site, cover_tier, risk_id
                ORDER BY premium
            )"""),
        ),
        post_filter_columns=(dnd.Column("price_rank", """RANK() OVER (
            PARTITION BY snapshot_month, cover_tier, risk_id, comparison_site
            ORDER BY premium
        )"""),))
    metrics = (
        dnd.metrics.Count("offers", alias="Returned offers"),
        dnd.metrics.Mean("average_premium", "premium", "Mean offer (£)", ",.2f"),
        dnd.Metric("median_premium", "MEDIAN(premium)", "Median offer (£)", ",.2f"),
        dnd.metrics.Mean("rank", "price_rank", "Average rank", ".2f", scope="rank_competitor"),
        dnd.Metric("first_place_screens",
                   "COUNT(DISTINCT screen_id) FILTER (WHERE screen_rank = 1)"),
        dnd.metrics.CountDistinct("market_screens", "screen_id", exclude_group_by=("insurer",)),
        dnd.DerivedMetric("top_of_screen", "first_place_screens / NULLIF(market_screens, 0)",
                          alias="Top of screen", format=".1%"),
    )
    return dnd.Dashboard(
        "Duck and Cover · Competitors", dataset, metrics,
        filters=(
            dnd.FilterGroup("period", dnd.Filter("snapshot_month", "date_range"), title="Collection period"),
            dnd.FilterGroup("market", (
                dnd.Filter("comparison_site", "selectbox", default="PondCompare"),
                dnd.Filter("cover_tier", "multiselect"),
                dnd.Filter("insurer"),
            ), title="Market selection"),
            dnd.FilterGroup("rank_competitor", dnd.Filter("insurer", "selectbox",
                default="Duck and Cover", label="Competitor for rank trend", scope="rank_competitor"),
                title="Rank trend"),
        ),
        plots=(
            dnd.BarPlot("Top of screen by insurer", x="snapshot_month", y="top_of_screen",
                        group_by="insurer", stacked=True, max_categories=None, show_other=False),
            dnd.TimeSeriesPlot("Monthly offer prices", y="average_premium", grain="monthly", group_by="insurer", x="snapshot_month",
                               annotations=(dnd.DateAnnotation("2025-10-01", "FeatherSure repricing"),)),
            dnd.TimeSeriesPlot("Average rank by tier", x="snapshot_month", y="rank", grain="monthly",
                group_by="cover_tier", customise=lambda fig: fig.update_yaxes(autorange="reversed")),
            dnd.PlotGroup("Market examples", (
                dnd.OneWayPlot("Prices by insurer", x="insurer", bar="offers", y="average_premium"),
                dnd.BoxPlot("Offer distributions", x="premium", group_by="insurer"),
            ), max_columns=2),
            dnd.DataTable("Insurer and tier summary", query=dnd.QuerySpec(
                ("offers", "average_premium", "median_premium"), group_by=("insurer", "cover_tier"))),
        ),
    )
    # Extend here: join competitor_risks.parquet on risk_id for demographic views.
    # For response rates, start with competitor_response_truth.parquet instead:
    # failed submissions are absent here. quote_id repeats across month/insurer/product.


def main():
    dnd.run(build_dashboard, page_title="Duck and Cover · Competitors",
            caption=(
                "Returned product offers only. Starts on PondCompare. Means weight returned products; "
                "multiple products per tier and different appetites affect comparisons.\n\n"
                "Top of screen uses the original rank. Each month divides an insurer’s distinct "
                "rank-1 screens by all distinct screens in the filtered market. Use the chart "
                "legend to hide insurers and keep the denominator fixed. Use the Market selection "
                "insurer filter to limit the denominator to screens quoted by those insurers. "
                "Tied winners each receive credit.\n\n"
                "Average rank is recalculated within each monthly risk/site/tier after Market selection "
                "filters. The Rank trend selector applies afterwards and only to average rank. "
                "Lower is better; clearing that selector averages all remaining competitors."
            ),
            missing_data_message='Missing generated data. Run `uv run --locked --group generation python scripts/generate_duck_and_cover.py`.')

if __name__ == "__main__":
    main()

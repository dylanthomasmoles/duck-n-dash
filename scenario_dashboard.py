"""Scenario starter: uv run --locked streamlit run scenario_dashboard.py."""
# import streamlit
from pathlib import Path

import duckndash as dnd


DATA_DIR = Path(__file__).resolve().parent / "data" / "duck_and_cover"


def build_dashboard(data_dir=DATA_DIR):
    # Three paired scenarios per sampled quote. These are expected outcomes,
    # calculated by the latent choice process, not fitted model forecasts.
    dataset = dnd.Dataset(str(data_dir / "pricing_scenarios.parquet"), preparation_sql="""
        SELECT *,
            probability_bronze + probability_silver + probability_gold AS expected_sale,
            premium_bronze * probability_bronze + premium_silver * probability_silver
                + premium_gold * probability_gold AS expected_premium
        FROM source
    """)
    metrics = (
        dnd.Metric("quotes", "COUNT(DISTINCT quote_id)", "Sampled quotes", ",.0f"),
        dnd.Metric("expected_sales", "SUM(expected_sale)", "Expected sales", ",.1f", additive=True),
        dnd.Metric("expected_gwp", "SUM(expected_premium)", "Expected premium (£)", ",.0f", additive=True),
        dnd.Metric("expected_profit", "SUM(profit)", "Expected profit (£)", ",.0f", additive=True),
        dnd.Metric("conversion", "AVG(expected_sale)", "Expected conversion", ".1%"),
        dnd.Metric("profit_per_quote", "AVG(profit)", "Expected profit / quote (£)", ",.2f"),
    )
    return dnd.Dashboard(
        "Duck and Cover · Scenarios", dataset, metrics,
        plots=(
            dnd.PlotGroup("Scenario examples", (
                dnd.BarPlot("Expected profit by scenario", x="scenario", y="expected_profit"),
                dnd.BarPlot("Expected conversion by scenario", x="scenario", y="conversion"),
            ), max_columns=2),
            dnd.ScenarioTable("Changes versus base", scenario_column="scenario", base="base",
                              metrics=("expected_sales", "expected_gwp", "expected_profit")),
            dnd.DataTable("Scenario summary", query=dnd.QuerySpec(
                ("quotes", "expected_sales", "conversion", "expected_gwp", "expected_profit", "profit_per_quote"),
                group_by=("scenario",))),
        ),
    )
    # Extend here: join trading.parquet on quote_id for shared breed/region filters.
    # Keep every scenario for each selected quote. Do not total money or sales
    # across mutually exclusive scenarios; all example queries group by scenario.


def main():
    dnd.run(build_dashboard, page_title="Duck and Cover · Scenarios",
            caption='The same OOT quotes at base and ±10% prices. Expected annual profit includes claims cost and £20 per-policy expense. Each scenario is a separate alternative.',
            missing_data_message='Missing generated data. Run `uv run --locked --group generation python scripts/generate_duck_and_cover.py`.')

if __name__ == "__main__":
    main()

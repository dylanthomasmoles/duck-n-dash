"""Run with uv run --locked python -m streamlit run examples/page_layout.py."""
from pathlib import Path

import duckndash as dnd
import streamlit as st


def build_dashboard():
    data = Path(__file__).resolve().parents[1] / "data" / "duck_and_cover" / "trading.parquet"
    dataset = dnd.Dataset(str(data))
    metrics = (
        dnd.Metric("quotes", "COUNT(*)", "Quotes", ",.0f"),
        dnd.Metric("sales", "SUM(CAST(sold AS INTEGER))", "Sales", ",.0f"),
        dnd.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)", "Conversion", ".1%"),
    )
    filters = dnd.FilterGroup("customers", dnd.Filter("region"), title="Customers")

    quote_count = dnd.KPICard("Quote count", "quotes")
    conversion_rate = dnd.KPICard("Quote conversion", "conversion")
    def trend():
        if not st.toggle("Show quote trend", value=True, key="show_trend"):
            return None
        with st.form("trend_settings"):
            grain = st.selectbox("Trend grain", ("weekly", "daily", "monthly"), key="trend_grain")
            st.form_submit_button("Apply settings")
        return dnd.TimeSeriesPlot("Quotes over time", x="quote_datetime", y="quotes", grain=grain)

    def compare_models():
        models = ("Balanced v1", "Balanced v1 · A", "Value v2 · B", "Value v2 · rollout")
        st.session_state.setdefault("baseline", models[0])
        st.session_state.setdefault("comparison", models[1])
        left, right = st.columns(2)
        with left:
            baseline = st.selectbox("Baseline model",
                                    [model for model in models if model != st.session_state.get("comparison")],
                                    key="baseline")
        with right:
            comparison = st.selectbox("Comparison model", [model for model in models if model != baseline],
                                      key="comparison")
        bootstrap = dnd.BootstrapSpec(("conversion",), group_by="pricing_model", draws=1_000, seed=42)
        distributions = dnd.BootstrapDisplay(
            "Conversion by model", bootstrap,
            dnd.HistogramPlot(
                "Conversion by model", x="conversion", group_by="pricing_model",
                normalization="probability_density", bins=dnd.BinSpec(n=40),
                filters=(dnd.Predicate("pricing_model", "in", (baseline, comparison)),),
            ),
        )
        difference = dnd.BootstrapDisplay(
            "Conversion difference", bootstrap,
            dnd.HistogramPlot("Conversion difference", x="conversion", bins=dnd.BinSpec(n=40)),
            baseline={"pricing_model": baseline}, comparison={"pricing_model": comparison},
        )
        return dnd.PlotGroup("Model comparison", (distributions, difference))

    conversion_by_channel = dnd.OneWayPlot("Conversion by channel", x="channel",
                                           bar="quotes", y="conversion")
    channel_summary = dnd.DataTable("Channel summary", query=dnd.QuerySpec(
        ("quotes", "sales", "conversion"), group_by=("channel",)))

    return dnd.Dashboard(
        "Trading performance", dataset, metrics,
        filters=filters,
        report_exclude=lambda: () if st.session_state.include_comparison else (
            "Conversion by model", "Conversion difference",
        ),
        report_settings={
            "Report note": lambda: st.session_state.report_note,
            "Trend grain": lambda: st.session_state.get("trend_grain") if st.session_state.show_trend else None,
            "Baseline model": lambda: st.session_state.baseline,
            "Comparison model": lambda: st.session_state.comparison,
        },
        layout=(
            dnd.Markdown("Trading results for the selected regions."),
            dnd.Row(quote_count, conversion_rate),
            lambda: st.text_input("Report note", key="report_note"),
            trend,
            lambda: st.toggle("Include model comparison in report", value=True, key="include_comparison"),
            compare_models,
            dnd.Markdown("## Where conversion differs"),
            dnd.Markdown("Each channel uses its own quote count as the denominator."),
            dnd.Row(conversion_by_channel, channel_summary),
        ),
    )


if __name__ == "__main__":
    dnd.run(build_dashboard)

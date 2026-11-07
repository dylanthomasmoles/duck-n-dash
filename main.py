import logging
import os

import plotly.graph_objects as go
import streamlit as st

from fixtures import PLAN_PATH, PRODUCTS, YEARS
from pricing import load_dashboard

logging.basicConfig(level=logging.INFO)
cached_dashboard = st.cache_data(ttl=300, max_entries=64, show_spinner="Loading pricing data…")(
    load_dashboard
)


def metric(value, fmt):
    return "—" if value is None else format(value, fmt)


def currency(value):
    return "—" if value is None else f"£{value:,.0f}"


def trend(rows, title, actual, plan, plan_label, tick_format, tick_prefix=""):
    figure = go.Figure()
    months = [row["month"] for row in rows]
    for name, key in (("Actual", actual), (plan_label, plan)):
        figure.add_scatter(
            x=months, y=[row[key] for row in rows], name=name, mode="lines+markers",
            connectgaps=False,
        )
    figure.update_layout(
        title=title, xaxis_title="Month", yaxis_tickformat=tick_format,
        yaxis_tickprefix=tick_prefix,
        legend=dict(orientation="h", y=1.02, x=0),
    )
    return figure


def main():
    st.set_page_config(page_title="Pricing portfolio", layout="wide")
    st.title("Pricing portfolio")
    table = os.getenv("BQ_TABLE", "")
    source = "BigQuery" if table else "local synthetic fixture"
    st.caption(f"Synthetic data · Actuals from {source} · Plans from local Parquet")
    with st.sidebar.form("filters"):
        year = st.selectbox("Reporting year", YEARS, index=len(YEARS) - 1)
        products = st.multiselect("Product lines", PRODUCTS, default=PRODUCTS)
        st.form_submit_button("Apply filters")

    if not products:
        st.info("Select at least one product line.")
        return

    try:
        rows = cached_dashboard(
            year, tuple(sorted(products)), PLAN_PATH,
            os.getenv("BQ_PROJECT", ""), os.getenv("BQ_LOCATION", ""), table,
        )
    except Exception:
        logging.exception("Failed to load pricing actuals or plan")
        st.error("Pricing data is unavailable. Check the BigQuery configuration and local plan file.")
        return
    if not rows:
        st.info("No actuals are available for these filters.")
        return

    *months, totals = rows
    columns = st.columns(4)
    columns[0].metric("Earned premium", currency(totals["earned_premium"]))
    columns[1].metric("Incurred loss ratio", metric(totals["loss_ratio"], ".1%"))
    columns[2].metric("Claim frequency", metric(totals["claim_frequency"], ".1%"))
    columns[3].metric("Average claim cost", currency(totals["average_claim_cost"]))
    if totals["missing_plans"]:
        st.warning("Plan comparisons are unavailable for months with incomplete plan coverage.")

    st.plotly_chart(trend(months, "Monthly earned premium", "earned_premium",
                          "planned_premium", "Plan", ",.0f", "£"), key="premium")
    st.plotly_chart(trend(months, "Monthly incurred loss ratio", "loss_ratio",
                          "target_loss_ratio", "Target", ".1%"), key="loss_ratio")


if __name__ == "__main__":
    main()

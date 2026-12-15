"""Demand starter: uv run --locked streamlit run demand_dashboard.py."""
from pathlib import Path

import polars as pl
import duckndash as dnd
import numpy as np
#import streamlit as st


DATA_DIR = Path(__file__).resolve().parent / "data" / "duck_and_cover"
CLASSIFICATION_THRESHOLD = 0.5
CLASSES = ("Not purchased", "Purchased")


def build_dashboard(data_dir=DATA_DIR, *, scatter_max_rows=None):
    # Three product rows per quote; purchased is the product-specific binary target.
    dataset = dnd.Dataset(str(data_dir / "demand_evaluation.parquet"),
        columns=(
            dnd.Column("residual", "purchased - prediction_gbm"),
            dnd.Column("predicted_gbm_class", f"""CASE WHEN prediction_gbm >= {CLASSIFICATION_THRESHOLD} THEN 1
                         ELSE 0 END"""),
        ))
    metrics = (
        dnd.Metric("product_rows", "COUNT(*)", "Product rows", ",.0f", null_value=0),
        dnd.Metric("actual_rate", "AVG(purchased)", "Actual purchase rate", ".1%"),
        dnd.Metric("logistic_rate", "AVG(prediction_logistic)", "Logistic mean prediction", ".1%"),
        dnd.Metric("gbm_rate", "AVG(prediction_gbm)", "GBM mean prediction", ".1%"),
        dnd.metrics.model.BrierScore("logistic_brier", actual="purchased", prediction="prediction_logistic", alias="Logistic Brier"),
        dnd.metrics.model.BrierScore("gbm_brier", actual="purchased", prediction="prediction_gbm", alias="GBM Brier"),
    )
    # Both displays share one aggregation. Missing/invalid pairs are excluded;
    # repeated product rows remain separate observations, not quote conversion.
    confusion = dnd.HeatmapPlot("GBM confusion heatmap", x="predicted_gbm_class", y="purchased",
        z="product_rows", x_bins=dnd.BinSpec(n=2), y_bins=dnd.BinSpec(n=2), show_other=False,
        customise=lambda fig: (fig.update_traces(texttemplate="%{z:,.0f}", selector={"type": "heatmap"}),
                               fig.update_xaxes(title="Predicted class"),
                               fig.update_yaxes(title="Actual class", autorange="reversed")))
                               
    class_bins = dnd.BinSpec(
    mode="explicit",
    edges=(-np.inf, CLASSIFICATION_THRESHOLD, np.inf),
    labels=CLASSES,
    )

    confusion = dnd.HeatmapPlot(
        "GBM confusion heatmap",
        x="predicted_gbm_class",
        y="purchased",
        z="product_rows",
        x_bins=class_bins,
        y_bins=class_bins,
        show_other=False,
        customise=lambda fig: (fig.update_traces(texttemplate="%{z:,.0f}", selector={"type": "heatmap"}),
                               fig.update_xaxes(title="Predicted class"),
                               fig.update_yaxes(title="Actual class", autorange="reversed"))
    )
    return dnd.Dashboard(
        "Duck and Cover · Demand", dataset, metrics,
        filters=dnd.FilterGroup("evaluation", (
            dnd.Filter("evaluation_split", "selectbox", default="out_of_time_test"),
            dnd.Filter("cover_level", "selectbox", default=None),
        ), title="Evaluation population"),
        plots=(
            dnd.PlotGroup("Headline", (
                dnd.KPICard("Observed purchase rate", "actual_rate"),
                dnd.KPICard("Logistic Brier score", "logistic_brier"),
                dnd.KPICard("GBM Brier score", "gbm_brier"),
            ), max_columns=3),
            dnd.DoubleLiftPlot("Logistic versus GBM", actual="purchased",
                               base_prediction="prediction_logistic", candidate_prediction="prediction_gbm",
                               ranking="difference", buckets=10),
            dnd.ROCPlot("Model ROC curves", actual="purchased",
                        prediction=("prediction_logistic", "prediction_gbm")),
            dnd.PlotGroup(f"GBM confusion matrix · cutoff {CLASSIFICATION_THRESHOLD:g} (rows actual, columns predicted)", (
                confusion,
                dnd.DataTable.from_plot("GBM confusion table", confusion),
            ), max_columns=1),
            dnd.OneWayPlot("Actual and predicted by product", x="cover_level", bar="product_rows",
                           y=("actual_rate", "logistic_rate", "gbm_rate")),
            dnd.HistogramPlot("GBM residual distribution", x="residual", bins=dnd.BinSpec(n=30)),
            dnd.ScatterPlot("GBM residuals versus prediction", x="prediction_gbm", y="residual",
                            max_rows=scatter_max_rows),
            dnd.DataTable("Evaluation summary", query=dnd.QuerySpec(
                ("product_rows", "actual_rate", "logistic_rate", "gbm_rate", "logistic_brier", "gbm_brier"),
                group_by=("evaluation_split", "cover_level"))),
        ),
    )
    # Extend here: join trading.parquet on quote_id for age/channel/time views.
    # Keep the three-product grain explicit; never join latent truth as features.
    # model_evaluation.json already contains split/product AUC and log-loss results.


def main(*, scatter_max_rows=None):
    dnd.run(lambda: build_dashboard(scatter_max_rows=scatter_max_rows), page_title="Duck and Cover · Demand",
            caption='Starts on out-of-time predictions across all covers. Brier: lower is better. Double lift ranks GBM − logistic; pooled product rows are not quote conversion.',
            missing_data_message='Missing generated data. Run `uv run --locked --group generation python scripts/generate_duck_and_cover.py`.')

if __name__ == "__main__":
    main()

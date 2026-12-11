import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d


class DataViewTests(unittest.TestCase):
    def test_view_shape_validation(self):
        scalar = d.DataView("totals", d.QuerySpec(("quotes",)))
        categorical = d.DataView("channels", d.QuerySpec(("quotes",), x="channel"))
        with self.assertRaisesRegex(TypeError, "DataView object"):
            d.BarPlot.from_view("Quotes", "weekly", y="quotes")
        with self.assertRaisesRegex(ValueError, "explicit x axis"):
            d.XYPlot.from_view("Quotes", scalar, y="quotes")
        with self.assertRaisesRegex(ValueError, "calendar DataView"):
            d.TimeSeriesPlot.from_view("Quotes", categorical, y="quotes")
        with self.assertRaisesRegex(ValueError, "without an x axis"):
            d.KPICard.from_view("Quotes", categorical, metric="quotes")

    def test_grouped_top_n_uses_view_values_and_hides_rank_metric(self):
        records = pl.DataFrame({
            "channel": [None, "A", "A", "B", "B", "C"],
            "product": ["x", "x", "y", "x", "y", "x"],
            "sales": [None, 1, 0, 4, 4, 1],
            "quotes": [None, 1, 100, 10, 10, 1],
        })
        metrics = (d.Metric("sales", "SUM(sales)"), d.Metric("quotes", "SUM(quotes)"),
                   d.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)"))
        with d.DuckDBEngine.from_frame(records, metrics) as engine:
            view = d.DataView("channels", d.QuerySpec(("conversion", "sales"),
                              group_by=("channel", "product")))
            bars = d.BarPlot.from_view("Conversion", view, x="channel", y="conversion", max_categories=1)
            self.assertEqual(bars.data(engine).rows(), [("A", "x", 1.0), ("A", "y", 0.0)])
            alternate = d.BarPlot.from_view("Conversion", view, x="channel", y="conversion",
                                            max_categories=1, rank_by="sales", stacked=True)
            self.assertEqual(d.DataTable.from_plot("Selected", alternate).data(engine).rows(),
                             [("B", "x", 0.4), ("B", "y", 0.4)])
            complete = d.BarPlot.from_view("Conversion", view, x="channel", y="conversion", max_categories=4)
            self.assertEqual(complete.data(engine)["channel"].to_list(), ["A", "A", "B", "B", "C", None])
            self.assertIn("sales", d.DataTable.from_view("All", view).data(engine).columns)
            scalar = d.DataView("total", d.QuerySpec(("sales",)))
            self.assertEqual(d.KPICard.from_view("Sales", scalar, metric="sales").data(engine).rows(), [(10,)])

    def test_dashboard_reuses_one_view_for_charts_tables_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trading.parquet"
            pl.DataFrame({
                "day": [date(2026, 1, 5), date(2026, 1, 12), date(2026, 1, 12)],
                "channel": ["Direct", "Broker", "Direct"],
                "sold": [1, 1, 0],
            }).write_parquet(path)
            script = f"""
import duckndash as d
metrics = (d.Metric("quotes", "COUNT(*)"), d.Metric("sales", "SUM(sold)"),
           d.DerivedMetric("conversion", "sales / NULLIF(quotes, 0)"))
weekly = d.DataView("weekly", d.QuerySpec(("quotes", "conversion"),
                    x="day", grain="weekly", group_by=("channel",)))
same_query = d.DataView("same query", weekly.query)
bars = tuple(d.BarPlot.from_view(f"Bar {{i}}", weekly, y="conversion",
                               max_categories=None if i == 0 else 1) for i in range(6))
line = d.TimeSeriesPlot.from_view("Trend", weekly, y="conversion", average_lines="overall",
                                 annotations=d.DateAnnotation("2026-01-12", "Launch"))
d.Dashboard("Views", d.Dataset({str(path)!r}, post_filter_columns=(d.Column("extra", "sold + 1"),)),
            metrics,
            filters=d.FilterGroup("filters", d.Filter("channel")),
            plots=(d.PlotGroup("Bars", bars), line, d.XYPlot.from_view("XY", same_query, y="quotes"),
                   d.DataTable.from_view("Weekly", weekly),
                   d.DataTable.from_plot("Bar data", bars[0]))).render()
"""
            calls = []
            compile_query = d.DuckDBEngine._compile
            population = d.DuckDBEngine._population
            staged = []

            def compile_once(engine, spec):
                calls.append(spec)
                return compile_query(engine, spec)

            def track_population(engine, filters, spec=None):
                if spec is not None and spec.metrics == ("quotes", "conversion"):
                    staged.append(spec)
                return population(engine, filters, spec)

            with (
                patch.object(d.DuckDBEngine, "_compile", compile_once),
                patch.object(d.DuckDBEngine, "_population", track_population),
            ):
                app = AppTest.from_string(script).run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.get("plotly_chart")), 8)
                bar_spec = json.loads(app.get("plotly_chart")[0].proto.spec)
                self.assertEqual(bar_spec["layout"]["xaxis"]["ticktext"], ["2026-01-05", "2026-01-12"])
                line_spec = json.loads(app.get("plotly_chart")[-2].proto.spec)
                self.assertEqual(line_spec["layout"]["annotations"][0]["text"], "Launch")
                self.assertEqual(list(app.dataframe[0].value.columns), ["day", "channel", "quotes", "conversion"])
                self.assertEqual(list(app.dataframe[1].value.columns), ["day", "channel", "conversion"])
                self.assertEqual(len(calls), 1)

                app.sidebar.multiselect[0].set_value(["Direct"])
                next(button for button in app.sidebar.button if button.label == "Apply filters").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(len(calls), 2)

                app.sidebar.multiselect[0].set_value([])
                next(button for button in app.sidebar.button if button.label == "Apply filters").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(len(staged), 2)

                next(button for button in app.sidebar.button if button.label == "Generate report").click().run()
                self.assertFalse(app.error)
                self.assertEqual(len(calls), 2)
                report = app.session_state["dashboard:Views:engine:report"][1]
                self.assertIn(b"<h3>Weekly</h3>", report)
                self.assertIn(b"<th>Day</th><th>Channel</th><th>quotes</th><th>conversion</th>", report)

                next(button for button in app.sidebar.button if button.label == "Refresh data").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(len(calls), 3)
                app.session_state["dashboard:Views:engine"][1].close()

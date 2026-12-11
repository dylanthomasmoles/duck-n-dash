import base64
import json
import tempfile
import unittest
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import polars as pl
import plotly.graph_objects as go
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.reports import snapshot
from duckndash.views import ViewResults


@dataclass
class ScaledTrend(d.BasePlot):
    name: str

    def data_requests(self, *, chart=True):
        return {'series': d.Aggregate(d.QuerySpec(("quotes",), x="day", grain="daily"))}

    def prepare_data(self, results, metrics):
        return results['series'].with_columns(pl.col('quotes') * 10)

    def figure_from_data(self, frame, metrics):
        return go.Figure(go.Scatter(x=frame['day'], y=frame['quotes']))


def chart_y(spec):
    y = json.loads(spec)["data"][0]["y"]
    if isinstance(y, dict):
        return np.frombuffer(base64.b64decode(y["bdata"]), dtype=y["dtype"]).tolist()
    return y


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

    def test_mixed_weekly_requests_materialize_once_per_filter_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "facts.parquet"
            pl.DataFrame({
                "day": [date(2026, 1, day) for day in (5, 7, 13, 17, 20)],
                "channel": ["A", "B", "B", "A", "A"],
                "sold": [1, 0, 1, 1, 0],
            }).write_parquet(path)
            script = f"""
import duckndash as d
metrics = (d.Metric('quotes', 'COUNT(*)'), d.Metric('sales', 'SUM(sold)'),
           d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
           d.RollingMetric('quotes', d.CalendarWindow('weeks', 2), name='rolling'))
sales = d.DataView('Sales query', d.QuerySpec(('sales', 'quotes'), x='day', grain='weekly'))
trend = d.TimeSeriesPlot('Rolling', 'day', 'rolling', grain='weekly', average_lines='mean',
                         annotations=d.DateAnnotation('2026-01-17', 'Launch'))
d.Dashboard('Mixed', d.Dataset({str(path)!r}), metrics,
            filters=d.FilterGroup('filters', d.Filter('channel')),
            plots=(trend, d.TimeSeriesPlot.from_view('Sales', sales, y='sales'),
                   d.TimeSeriesPlot('Conversion', 'day', 'conversion', grain='weekly'),
                   d.DataTable.from_plot('Rolling data', trend))).render()
"""
            operations = Counter()
            materializations = Counter()
            aggregates = []
            cached = d.DuckDBEngine._cached
            compile_query = d.DuckDBEngine._compile

            def track_cache(engine, key, compute):
                operations[key[0]] += 1

                def materialize():
                    materializations[key[0]] += 1
                    return compute()

                return cached(engine, key, materialize)

            def track_compile(engine, spec):
                aggregates.append(spec.metrics)
                return compile_query(engine, spec)

            with (patch.object(d.DuckDBEngine, "_cached", track_cache),
                  patch.object(d.DuckDBEngine, "_compile", track_compile)):
                app = AppTest.from_string(script).run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertEqual(aggregates, [("rolling", "sales", "quotes", "conversion")])
                self.assertEqual(list(app.dataframe[0].value.columns), ["day", "rolling"])
                self.assertEqual(list(app.dataframe[0].value["rolling"]), [2, 2, 1.5])
                self.assertEqual({name: materializations[name] for name in ("query", "time_means", "time_bounds", "one_way")},
                                 {"query": 1, "time_means": 1, "time_bounds": 1, "one_way": 0})
                initial = materializations.copy()
                for selection, expected_queries in ((["B"], 2), ([], 2)):
                    app.sidebar.multiselect[0].set_value(selection)
                    next(button for button in app.sidebar.button if button.label == "Apply filters").click().run()
                    self.assertFalse(app.exception)
                    self.assertEqual(materializations["query"], expected_queries)
                self.assertEqual(materializations["time_means"], initial["time_means"] + 1)
                self.assertEqual(materializations["time_bounds"], initial["time_bounds"] + 1)

                before_report = operations.copy()
                next(button for button in app.sidebar.button if button.label == "Generate report").click().run()
                self.assertFalse(app.error)
                self.assertEqual(materializations["query"], 2)
                self.assertEqual(operations["time_means"] - before_report["time_means"], 1)
                self.assertEqual(operations["time_bounds"] - before_report["time_bounds"], 1)
                report = app.session_state["dashboard:Mixed:engine:report"][1]
                self.assertIn(b"<h3>Rolling data</h3>", report)
                # The hidden chart still supplies its table, without chart-only requests.
                before = operations.copy()
                app.sidebar.multiselect[1].set_value(["Rolling data"]).run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.get("plotly_chart")), 0)
                self.assertEqual(len(app.dataframe), 1)
                self.assertEqual(operations["time_means"], before["time_means"])
                self.assertEqual(operations["time_bounds"], before["time_bounds"])
                app.session_state["dashboard:Mixed:engine"][1].close()

    def test_viewport_leaves_points_and_references_intact(self):
        facts = pl.DataFrame({"day": [date(2026, 1, d) for d in (5, 7, 13, 17, 20)],
                              "sold": [1, 0, 1, 1, 0], "channel": ["A", "B", "B", "A", "A"]})
        metrics = (d.Metric("quotes", "COUNT(*)"), d.Metric("sales", "SUM(sold)", scope="sales"),
                   d.RollingMetric("quotes", d.CalendarWindow("weeks", 2), name="rolling"))
        local = (d.Predicate("channel", "eq", "A", scope="sales"),)
        original = d.TimeSeriesPlot("Original", "day", ("rolling", "sales"), grain="weekly",
                                    filters=local, average_lines={"rolling": "mean", "sales": "overall"})
        zoomed = replace(original, name="Zoomed", start=date(2026, 1, 8), end=date(2026, 1, 15))
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            resolved = ViewResults(engine)
            resolved.plan((original, zoomed), ())
            with patch.object(engine, "query", wraps=engine.query) as query:
                full = original.figure_from_results(*resolved.prepare(original))
                zoom = zoomed.figure_from_results(*resolved.prepare(zoomed))
                self.assertEqual(query.call_count, 1)
                self.assertEqual(full.data[:2], zoom.data[:2])
                self.assertEqual(list(zoom.data[0].y), [2, 2, 1.5])
                for full_reference, zoom_reference, value in zip(full.data[2:], zoom.data[2:], (5 / 3, 2)):
                    self.assertEqual(set(full_reference.y), {value})
                    self.assertEqual(set(zoom_reference.y), {value})
                    self.assertTrue(zoom_reference.text[-1])
                    self.assertEqual(zoom_reference.x[-1], zoom.layout.xaxis.range[-1])
                    self.assertNotEqual(full_reference.x[-1], zoom_reference.x[-1])
                self.assertEqual(zoom.layout.xaxis.range[0][:10], "2026-01-08")
                self.assertEqual(zoom.layout.xaxis.range[1][:10], "2026-01-15")

            date_filter = (d.Predicate("day", "range", (date(2026, 1, 7), date(2026, 1, 15))),)
            filtered = zoomed.figure(engine, date_filter)
            self.assertEqual(list(filtered.data[0].y), [1, 1])
            self.assertEqual(list(filtered.data[2].y), [1, 1])
            one_sided = replace(zoomed, end=None).figure(engine)
            self.assertEqual(one_sided.layout.xaxis.autorange, "max")
            end_only = replace(zoomed, start=None).figure(engine)
            self.assertEqual(end_only.layout.xaxis.autorange, "min")
            self.assertEqual(end_only.data[2].x[-1], end_only.layout.xaxis.range[-1])

            bounded = replace(original.query, start=date(2026, 1, 8), end=date(2026, 1, 15))
            view = d.DataView("Bounded", bounded)
            chart = d.TimeSeriesPlot.from_view("Bounded zoom", view, y=("rolling", "sales"),
                                              start=date(2026, 1, 1), end=date(2026, 1, 31),
                                              average_lines=original.average_lines)
            self.assertTrue(chart.data(engine).equals(engine.query(bounded)))
            self.assertEqual(chart.data(engine)["rolling"].to_list(), [None, 1.5])
            bounded_figure = chart.figure(engine)
            self.assertEqual(bounded_figure.layout.xaxis.range[1][:10], "2026-01-31")
            self.assertEqual(list(bounded_figure.data[2].y), [1])

    def test_custom_prepared_data_is_shared_by_figures_tables_and_reports(self):
        facts = pl.DataFrame({"day": [date(2026, 1, day) for day in (1, 2, 3)], "sold": [0, 1, 1]})
        metrics = (d.Metric("quotes", "COUNT(*)"),)
        plot = ScaledTrend("Scaled")
        table = d.DataTable.from_plot("Prepared", plot)
        expected = [10, 10, 10]
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            self.assertEqual(plot.data(engine)["quotes"].to_list(), expected)
            self.assertEqual(list(plot.figure(engine).data[0].y), expected)
            self.assertEqual(table.data(engine)["quotes"].to_list(), expected)
            report = snapshot("Custom", (plot, table), (plot.name, table.name), engine)
            chart, prepared = report.sections
            self.assertEqual(chart_y(chart.content), expected)
            self.assertEqual([int(row[-1]) for row in prepared.content[1]], expected)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "facts.parquet"
            facts.write_parquet(path)
            script = f"""
import duckndash as d
from {__name__} import ScaledTrend
plot = ScaledTrend("Scaled")
d.Dashboard("Custom", d.Dataset({str(path)!r}),
    (d.Metric("quotes", "COUNT(*)"), d.Metric("sales", "SUM(sold)")),
    plots=(plot, d.TimeSeriesPlot("Sales", "day", "sales"), d.DataTable.from_plot("Prepared", plot))).render()
"""
            compile_query = d.DuckDBEngine._compile
            queries = []
            prepared = []
            original_prepare = ScaledTrend.prepare_data
            reports = []

            def compile_once(engine, spec):
                queries.append(spec.metrics)
                return compile_query(engine, spec)

            def prepare_once(display, results, metrics):
                prepared.append(display.name)
                return original_prepare(display, results, metrics)

            def capture_report(*args, **kwargs):
                report = snapshot(*args, **kwargs)
                reports.append(report)
                return report

            with (patch.object(d.DuckDBEngine, "_compile", compile_once),
                  patch.object(ScaledTrend, "prepare_data", prepare_once),
                  patch("duckndash.reports.snapshot", side_effect=capture_report)):
                app = AppTest.from_string(script).run()
                self.assertFalse(app.exception)
                self.assertEqual(chart_y(app.get("plotly_chart")[0].proto.spec), expected)
                self.assertEqual(app.dataframe[0].value["quotes"].tolist(), expected)
                self.assertEqual(queries, [("quotes", "sales")])
                self.assertEqual(prepared, ["Scaled"])

                app.button(key="Custom:generate_report").click().run()
                self.assertFalse(app.error)
                report = reports[-1]
                self.assertEqual(chart_y(report.sections[0].content), expected)
                self.assertEqual([int(row[-1]) for row in report.sections[2].content[1]], expected)
                self.assertEqual(queries, [("quotes", "sales")])
                self.assertEqual(prepared, ["Scaled", "Scaled"])

                with patch.object(ScaledTrend, "figure_from_data", side_effect=AssertionError("Hidden chart rendered")):
                    app.multiselect(key="Custom:plots").set_value(["Prepared"]).run()
                    self.assertFalse(app.exception)
                    self.assertEqual(len(app.get("plotly_chart")), 0)
                    self.assertEqual(app.dataframe[0].value["quotes"].tolist(), expected)
                    app.button(key="Custom:generate_report").click().run()
                    self.assertFalse(app.error)
                    report = reports[-1]
                    self.assertEqual(len(report.sections), 1)
                    self.assertEqual([int(row[-1]) for row in report.sections[0].content[1]], expected)
                self.assertEqual(queries, [("quotes", "sales")])
                app.session_state["dashboard:Custom:engine"][1].close()

    def test_legacy_execution_overrides_fail_with_migration_guidance(self):
        for hook, replacement in (("data", "prepare_data"), ("figure", "figure_from_results"),
                                  ("render", "render_from_results"), ("report_sections", "report_from_results")):
            with self.subTest(hook=hook):
                legacy = type("LegacyPlot", (d.OneWayPlot,), {hook: lambda *args: None})
                with self.assertRaisesRegex(TypeError, rf"LegacyPlot\.{hook}.*Migrate to .*{replacement}"):
                    legacy("Legacy", x="category", bar="quotes")

    def test_reference_label_faces_inward_at_the_left_viewport_edge(self):
        facts = pl.DataFrame({"day": [date(2026, 1, day) for day in (1, 2, 3)]})
        metrics = (d.Metric("quotes", "COUNT(*)"),)
        plot = d.TimeSeriesPlot("Trend", "day", "quotes", average_lines="mean",
                                start=date(2026, 1, 3), end=date(2026, 1, 4))
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            figure = plot.figure(engine)
            reference = figure.data[1]
            self.assertEqual(list(reference.x), [figure.layout.xaxis.range[0]])
            self.assertEqual(list(reference.y), [1])
            self.assertEqual(reference.mode, "text")
            self.assertEqual(reference.textposition, "top right")

    def test_numeric_rolling_superset_does_not_change_nonrolling_rows(self):
        facts = pl.DataFrame({"score": [1, 2, None]})
        metrics = (d.Metric("quotes", "COUNT(*)"),
                   d.RollingMetric("quotes", d.NumericWindow(1), name="rolling"))
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            rolled = d.XYPlot("Rolling", "score", ("quotes", "rolling"))
            raw = d.XYPlot("Raw", "score", "quotes")
            resolved = ViewResults(engine)
            resolved.plan((rolled, raw), ())
            self.assertEqual(resolved.prepare(rolled, chart=False)[0]["score"].to_list(), [1, 2])
            self.assertEqual(resolved.prepare(raw, chart=False)[0]["score"].to_list(), [1, 2, None])
            self.assertEqual(raw.data(engine)["score"].to_list(), [1, 2, None])

import unittest
from datetime import date

import numpy as np
import polars as pl

import duckndash as dnd
from duckndash.bootstrap import _evaluate, _prepare


class GroupExclusionTests(unittest.TestCase):
    def setUp(self):
        frame = pl.DataFrame({
            "period": ["June", "June", "June", "June", "July", "July", None, None],
            "screen": [1, 1, 2, 3, 4, 5, 6, 7],
            "insurer": ["A", "B", "A", "B", "A", "B", "A", "B"],
            "rank": [1, 2, 2, 1, 1, 1, 1, 1],
        })
        metrics = (
            dnd.Metric("wins", "COUNT(DISTINCT screen) FILTER (WHERE rank = 1)"),
            dnd.metrics.CountDistinct("market", "screen", exclude_group_by=("insurer",)),
            dnd.metrics.CountDistinct("overall", "screen", exclude_group_by=("period", "insurer")),
            dnd.metrics.CountDistinct("scoped", "screen", scope="market_filter",
                                      exclude_group_by=("insurer",)),
            dnd.DerivedMetric("share", "wins / NULLIF(market, 0)"),
            dnd.DerivedMetric("percent", "100 * share"),
        )
        self.engine = dnd.DuckDBEngine.from_frame(frame, metrics)
        self.addCleanup(self.engine.close)

    def test_aggregates_preserve_period_and_join_null_keys(self):
        spec = dnd.QuerySpec(("wins", "market", "overall", "scoped", "percent"),
                             x="period", group_by=("insurer",),
                             filters=(dnd.Predicate("insurer", "eq", "B", scope="market_filter"),))
        frame = self.engine.query(spec)
        self.assertEqual(frame.rows(), [
            ("July", "A", 1, 2, 7, 1, 50.0), ("July", "B", 1, 2, 7, 1, 50.0),
            ("June", "A", 1, 3, 7, 2, (1 / 3) * 100), ("June", "B", 1, 3, 7, 2, (1 / 3) * 100),
            (None, "A", 1, 2, 7, 1, 50.0), (None, "B", 1, 2, 7, 1, 50.0),
        ])

    def test_bar_plot_uses_filtered_population_for_both_grains(self):
        plot = dnd.BarPlot("First place", x="period", y="share", group_by="insurer", stacked=True)
        june = dnd.Predicate("period", "eq", "June")
        full = plot.data(self.engine, (june,))
        self.assertEqual(sorted(full.select("insurer", "share").rows()), [
            ("A", 1 / 3), ("B", 1 / 3),
        ])
        only_a = plot.data(self.engine, (june, dnd.Predicate("insurer", "eq", "A")))
        self.assertEqual(only_a.select("insurer", "share").rows(), [("A", 1 / 2)])
        self.assertEqual(plot.figure_from_data(full, self.engine.metrics).layout.barmode, "relative")

    def test_excluding_bar_category_counts_categories_hidden_by_levels(self):
        plot = dnd.BarPlot("Insurers", x="insurer", y="share", levels=("A",), show_other=False)
        self.assertEqual(plot.data(self.engine).select("category", "share").rows(), [("A", 3 / 7)])

    def test_heatmap_uses_broader_denominator_and_preserves_cells(self):
        frame = self.engine.heatmap(
            "period", "insurer", "share", x_levels=("June", "July"), y_levels=("A",),
            show_other=False,
        )
        self.assertEqual(frame.select("x_category", "y_category", "share").rows(),
                         [("June", "A", 1 / 3), ("July", "A", 1 / 2)])

    def test_calendar_and_rolling_values_keep_the_reporting_axis(self):
        dates = [date(2025, 1, 1), date(2025, 1, 2)]
        frame = pl.DataFrame({
            "day": [dates[0], dates[0], dates[0], dates[1], dates[1]],
            "step": [1, 1, 1, 2, 2],
            "insurer": ["A", "B", "B", "A", "B"],
            "screen": [1, 1, 2, 3, 4],
        })
        metrics = (
            dnd.metrics.CountDistinct("screens", "screen"),
            dnd.metrics.CountDistinct("market", "screen", exclude_group_by=("insurer",)),
            dnd.DerivedMetric("share", "screens / market"),
            dnd.RollingMetric("share", dnd.CalendarWindow(periods=2), name="daily_share"),
            dnd.RollingMetric("share", dnd.NumericWindow(width=1), name="numeric_share"),
        )
        with dnd.DuckDBEngine.from_frame(frame, metrics) as engine:
            spec = dnd.QuerySpec(("share", "daily_share"), x="day", grain="daily",
                                 group_by=("insurer",))
            values = engine.query(spec)
            self.assertEqual(values.rows(), [
                (dates[0], "A", .5, .5), (dates[0], "B", 1., 1.),
                (dates[1], "A", .5, .5), (dates[1], "B", .5, .75),
            ])
            numeric = engine.query(dnd.QuerySpec(("numeric_share",), x="step", group_by=("insurer",)))
            self.assertEqual(numeric["numeric_share"].to_list(), [.5, 1., .5, .75])
            overall = engine.time_series_averages(spec)
            self.assertEqual(overall.select("share", "daily_share").rows(), [(.5, .5), (.75, .75)])

    def test_calendar_reuses_scoped_dependencies_at_their_retained_grain(self):
        first, gap, last = (date(2025, 1, day) for day in (1, 2, 3))
        frame = pl.DataFrame({
            "day": [first, first, last, last],
            "insurer": [None, "A", None, "A"],
            "region": ["North", "North", "North", "North"],
            "screen": [1, 1, 2, 3],
        })
        metrics = (
            dnd.metrics.CountDistinct("screens", "screen"),
            dnd.metrics.CountDistinct("market", "screen", scope="selected",
                                      exclude_group_by=("insurer",)),
            dnd.DerivedMetric("share", "screens / NULLIF(market, 0)"),
            dnd.DerivedMetric("percent", "100 * share"),
        )
        spec = dnd.QuerySpec(("screens", "market", "share", "percent"), x="day", grain="daily",
                             group_by=("region", "insurer"),
                             filters=(dnd.Predicate("insurer", "eq", "A", scope="selected"),))
        with dnd.DuckDBEngine.from_frame(frame, metrics) as engine:
            self.assertEqual(engine.query(spec).rows(), [
                (first, "North", "A", 1, 1, 1., 100.),
                (first, "North", None, 1, 1, 1., 100.),
                (gap, "North", "A", None, None, None, None),
                (gap, "North", None, None, None, None, None),
                (last, "North", "A", 1, 1, 1., 100.),
                (last, "North", None, 1, 1, 1., 100.),
            ])
            sql = engine.explain(spec)["sql"].upper()
            self.assertEqual(sql.count('COUNT(DISTINCT'), 2)
            self.assertEqual(sql.count('FILTER(WHERE'), 1)

    def test_bootstrap_reuses_weights_across_grains(self):
        a, b = dnd.Metric("sales", "SUM(sales)"), dnd.Metric(
            "market_sales", "SUM(sales)", exclude_group_by=("insurer",))
        share = dnd.DerivedMetric("share", "sales / market_sales")
        frame = pl.DataFrame({"customer": [1, 1, 2], "insurer": ["A", "B", "B"], "sales": [1, 1, 3]})
        spec = dnd.BootstrapSpec(("share",), group_by="insurer", unit="customer",
                                 compression="none", draws=3)
        with dnd.DuckDBEngine.from_frame(frame, (a, b, share)) as engine:
            result = engine.bayesian_bootstrap(spec)
            self.assertEqual(result.observed.rows(), [("A", .2), ("B", .8)])
            self.assertEqual(result.diagnostics["group_count"], 2)
            self.assertEqual(result.diagnostics["sampling_units"], 2)
            prepared = _prepare(engine, spec, ())
            draws = _evaluate(engine, *prepared, np.array([[2., 3.]]), 0).sort("insurer")
            # A's only customer gives 1 after normalization. B and the market
            # share both customers and normalize their combined weight to 2.
            self.assertAlmostEqual(draws["share"][0], 1 / (2 * (2 * 2 + 3 * 3) / 5))
            self.assertAlmostEqual(draws["share"][1], (2 * 1 + 3 * 3) / (2 * 2 + 3 * 3))

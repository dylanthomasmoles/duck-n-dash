import unittest

import polars as pl

import duckndash as dnd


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

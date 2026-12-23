"""Period calculations must match a fresh engine with no daily cache."""
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import duckdb
import polars as pl
from polars.testing import assert_frame_equal

import duckndash as d
from duckndash.views import ViewResults
from test_cached_metrics import facts, DAILY
from test_observed_periods import scans


METRICS = (
    d.Metric('sales', 'SUM(sold)', null_value=99, fill='all'),
    d.Metric('quotes', 'COUNT(*)'), d.Metric('nonnull', 'COUNT(sold)'),
    d.Metric('amount', 'SUM(money)'), d.Metric('volume', 'SUM(quoted)'),
    d.DerivedMetric('ratio', 'sales / NULLIF(volume, 0)', null_value=-5),
    d.DerivedMetric('cost', 'amount / NULLIF(nonnull, 0)'),
    d.DerivedMetric('nested', 'CAST(cost AS DECIMAL(18,2)) + amount'),
    d.DerivedMetric('integer', 'quotes // 2 + nonnull'),
    d.RollingMetric('ratio', name='moving'),
    d.Metric('distinct_n', 'COUNT(DISTINCT sold)'), d.Metric('biased', 'SUM(quoted) + 1'),
    d.Metric('avg_q', 'AVG(quoted)'),
    d.DerivedMetric('a', 'distinct_n / quotes'), d.DerivedMetric('b', 'biased / quotes'),
    d.DerivedMetric('c', 'avg_q / quotes'),
)
RATIOS = ('ratio', 'cost', 'nested', 'integer')
SPLITS = tuple((date(2026, 1, day), str(day)) for day in (2, 4, 6, 8))


class PeriodReuseTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'facts.parquet'
        self.frame = facts().with_columns(pl.col('quoted').cast(pl.Decimal(14, 2)).alias('money'))
        self.frame.write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path))

    def check(self, spec, boundaries=()):
        def refs(engine):
            if boundaries:
                return engine.time_series_reference_periods(spec, modes=True, boundaries=boundaries)
            return ((None, None, None, engine.time_series_averages(spec)),)

        with d.DuckDBEngine(self.dataset, METRICS) as cold:
            expected = refs(cold)
        with d.DuckDBEngine(self.dataset, METRICS) as warm:
            frame = warm.query(spec)
            self.assertFalse(any(name.startswith('__de_') for name in frame.columns))
            seen = []
            with scans(seen), patch.object(warm, '_effective_time_bounds', wraps=warm._effective_time_bounds) as bounds:
                actual = refs(warm)
                self.assertEqual([s[:3] for s in expected], [s[:3] for s in actual])
                for a, b in zip(expected, actual):
                    assert_frame_equal(a[-1], b[-1], rel_tol=1e-10, abs_tol=1e-10)
                self.assertEqual(sum(n for n, _ in seen), 0)
                bounds.assert_not_called()

    def test_hidden_inputs_fill_types_and_exact_segments(self):
        spec = replace(DAILY, metrics=RATIOS)
        self.check(spec)
        self.check(spec, SPLITS)
        self.check(replace(spec, x='moment', start=datetime(2026, 1, 1, 12),
                           end=datetime(2026, 1, 10, 10)), SPLITS)
        self.check(replace(spec, metrics=(*RATIOS, 'moving', 'sales'), group_by=()))
        self.check(replace(spec, group_by=(d.BinSpec('explicit', column='quoted', edges=(0, 4, 20)),)))
        for groups in ((), ('cohort',)):
            self.check(replace(spec, group_by=groups, filters=(d.Predicate('cohort', 'eq', 'missing'),)))

    def test_mixed_only_unproven_graphs_use_source(self):
        spec = replace(DAILY, metrics=('a', 'cost', 'b', 'ratio', 'c'))
        with d.DuckDBEngine(self.dataset, METRICS) as cold:
            expected = cold.time_series_averages(spec)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            engine.query(spec)
            with patch.object(engine, '_metric', wraps=engine._metric) as source:
                assert_frame_equal(engine.time_series_averages(spec), expected)
                self.assertEqual([call.args[0] for call in source.call_args_list], ['a', 'b', 'c'])

    def test_changed_inputs_and_eviction_use_source(self):
        spec = replace(DAILY, metrics=('ratio',))
        changed = (replace(METRICS[0], formula='SUM(quoted)'), *METRICS[1:])
        scoped = (replace(METRICS[0], scope='sales'), *METRICS[1:])
        for metrics, query in (
            (changed, spec),
            (scoped, replace(spec, filters=(d.Predicate('cohort', 'eq', 'A', scope='sales'),))),
            (METRICS, replace(spec, start=date(2026, 1, 4))),
            (METRICS, spec),
        ):
            with self.subTest(query=query), d.DuckDBEngine(self.dataset, METRICS, cache_entries=1) as engine:
                engine.query(spec)
                engine.set_metrics(metrics)
                if metrics is scoped:
                    engine.query(query)
                elif metrics is METRICS and query == spec:
                    engine.query(replace(spec, grain='weekly'))
                with patch.object(engine, '_source_totals', wraps=engine._source_totals) as fallback:
                    actual = engine.time_series_averages(query)
                    fallback.assert_called_once()
                with d.DuckDBEngine(self.dataset, metrics) as cold:
                    assert_frame_equal(actual, cold.time_series_averages(query))

        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            engine.query(spec)
            before = engine.time_series_averages(spec)
            self.frame.with_columns(pl.lit(0).alias('sold')).write_parquet(self.path)
            engine.refresh()
            after = engine.time_series_averages(spec)
            self.assertFalse(before.equals(after))
            with d.DuckDBEngine(self.dataset, METRICS) as cold:
                assert_frame_equal(after, cold.time_series_averages(spec))

    def test_nanosecond_split_and_floating_sums(self):
        from duckndash.models import time_bound_ns
        boundary = time_bound_ns(SPLITS[0][0])
        pl.DataFrame({'day': pl.Series([boundary-1, boundary], dtype=pl.Datetime('ns')),
                      'cohort': ['A', 'A'], 'sold': [0.3, 0.7], 'quoted': [1, 2]}).write_parquet(self.path)
        self.check(replace(DAILY, metrics=('ratio',)), SPLITS[:1])

    def test_unsupported_segment_batch_and_oom_retry(self):
        plots = [d.TimeSeriesPlot(n, 'day', n, group_by='cohort', average_lines=True,
                                  reference_periods=dict(SPLITS)) for n in ('a', 'b', 'c')]
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            resolver = ViewResults(engine)
            resolver.plan(plots, ())
            seen = []
            with scans(seen):
                expected = [plot.figure_from_results(*resolver.prepare(plot)).to_dict() for plot in plots]
            self.assertEqual(sum(n for n, _ in seen), 6)
            original = engine.time_series_reference_periods
            attempts = []

            def limited(spec, **kwargs):
                if len(spec.metrics) > 1:
                    attempts.append(spec.metrics)
                    raise duckdb.OutOfMemoryException('combined')
                return original(spec, **kwargs)

            with patch.object(engine, 'time_series_reference_periods', limited):
                for _ in range(2):
                    resolver = ViewResults(engine, resolver.failures)
                    resolver.plan(plots, ())
                    self.assertEqual([plot.figure_from_results(*resolver.prepare(plot)).to_dict()
                                      for plot in plots], expected)
            self.assertEqual(attempts, [('a', 'b', 'c')])

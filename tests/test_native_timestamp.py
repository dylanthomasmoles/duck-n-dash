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
from duckndash.models import time_bound_ns
from duckndash.engine import _TIMESTAMP_NS_MIN, _TIMESTAMP_NS_MAX
from scripts.benchmark_timestamp_ns import WrappedEngine


class NativeTimestampTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'quotes.parquet'
        self.day = date(2026, 1, 2)
        ns = time_bound_ns(self.day)
        end = time_bound_ns(self.day, upper=True)
        with duckdb.connect() as con:
            con.execute(f"""COPY (
                SELECT make_timestamp_ns(ns) AS ts, value
                FROM (VALUES ({ns - 1}, 1), ({ns}, 2), ({ns + 1}, 4),
                      ({end}, 8), ({end + 1}, 16)) t(ns, value)
            ) TO ? (FORMAT PARQUET)""", [str(self.path)])
        self.dataset = d.Dataset(str(self.path))
        self.metrics = (d.Metric('sales', 'SUM(value)'), d.Metric('scoped', 'SUM(value)', scope='only'),
                        d.RollingMetric('sales', d.CalendarWindow('days', 2), name='rolling'))
        self.bound = d.Predicate('ts', 'range', (self.day, self.day))
        self.spec = d.QuerySpec(('sales',), x='ts', grain='daily', filters=(self.bound,))

    def test_inclusive_day_and_exact_timestamp_boundaries(self):
        with d.DuckDBEngine(self.dataset, self.metrics) as engine:
            spec = self.spec
            explain = engine.explain(spec)
            self.assertIn('"ts" >= make_timestamp_ns($1)', explain['sql'])
            self.assertIn('"ts" <= make_timestamp_ns($2)', explain['sql'])
            self.assertEqual(engine.query(spec)['sales'].to_list(), [14])
            instant = datetime(2026, 1, 2)
            exact = replace(spec, filters=(replace(self.bound, value=(instant, instant)),))
            self.assertEqual(engine.query(exact)['sales'].to_list(), [2])

    def test_wide_source_bounds_match_wrapped_with_narrow_reporting_and_cache_hit(self):
        for bounds in ((date(2026, 1, 1), date.max), (date.min, date(2026, 1, 3))):
            with (
                self.subTest(bounds=bounds),
                d.DuckDBEngine(self.dataset, self.metrics) as engine,
                WrappedEngine(self.dataset, self.metrics) as wrapped,
            ):
                spec = replace(self.spec, metrics=('sales', 'rolling'), start=self.day, end=self.day,
                               filters=(replace(self.bound, value=bounds),))
                expected = wrapped.query(spec)
                self.assertEqual(expected.select('sales', 'rolling').row(0), (14, 7.5))
                self.assertIn('"ts" >= make_timestamp_ns($1)', engine.explain(spec)['sql'])
                assert_frame_equal(engine.query(spec), expected)
                with patch.object(engine, '_compile', side_effect=AssertionError('expected cache hit')):
                    assert_frame_equal(engine.query(spec), expected)

    def test_disjoint_ranges_return_no_rows(self):
        with d.DuckDBEngine(self.dataset, self.metrics) as engine:
            for bounds in ((date(9998, 1, 1), date.max), (date.min, date(1600, 1, 1))):
                with self.subTest(bounds=bounds):
                    spec = replace(self.spec, metrics=('sales', 'rolling'), start=self.day, end=self.day,
                                   filters=(replace(self.bound, value=bounds),))
                    self.assertIn('FROM prepared WHERE FALSE', engine.explain(spec)['sql'])
                    self.assertTrue(engine.query(spec).is_empty())

    def test_finite_endpoints_and_null_and_infinity_exclusion(self):
        with d.DuckDBEngine(self.dataset, self.metrics) as engine:
            for endpoint in (_TIMESTAMP_NS_MIN, _TIMESTAMP_NS_MAX):
                rows = engine._connection.sql(
                    'SELECT isfinite(make_timestamp_ns(?)), epoch_ns(make_timestamp_ns(?))',
                    params=[endpoint, endpoint]).fetchall()
                self.assertEqual(rows, [(True, endpoint)])
            where, params = engine._where((replace(self.bound, value=(date.min, date.max)),),
                                          native_time_axis='ts')
            self.assertEqual(params, [_TIMESTAMP_NS_MIN, _TIMESTAMP_NS_MAX])
            rows = engine._connection.sql(f"""
                SELECT value FROM (VALUES
                    (make_timestamp_ns({_TIMESTAMP_NS_MIN}), 1),
                    (make_timestamp_ns({_TIMESTAMP_NS_MAX}), 2),
                    (TIMESTAMP_NS '-infinity', 3), (TIMESTAMP_NS 'infinity', 4),
                    (NULL::TIMESTAMP_NS, 5)
                ) as samples(ts, value) WHERE {where} ORDER BY value
            """, params=params).fetchall()
            self.assertEqual(rows, [(1,), (2,)])

    def test_scoped_predicate_and_rolling_history_match_wrapped_path(self):
        scope = replace(self.bound, value=(datetime(2026, 1, 2),) * 2, scope='only')
        with (d.DuckDBEngine(self.dataset, self.metrics) as engine,
              WrappedEngine(self.dataset, self.metrics) as wrapped):
            scoped = replace(self.spec, metrics=('sales', 'scoped'), filters=(self.bound, scope))
            self.assertEqual(engine.query(scoped).select('sales', 'scoped').row(0), (14, 2))
            assert_frame_equal(engine.query(scoped), wrapped.query(scoped))
            rolling = replace(self.spec, metrics=('rolling',), start=self.day, end=self.day)
            assert_frame_equal(engine.query(rolling), wrapped.query(rolling))
            # Explicit bounds keep the observation just before the selected day
            # available as history when the source predicate permits it.
            history = replace(rolling, filters=(replace(self.bound, value=(date(2026, 1, 1), self.day)),))
            self.assertEqual(engine.query(history)['rolling'].to_list(), [7.5])
            assert_frame_equal(engine.query(history), wrapped.query(history))

    def test_open_non_time_and_staged_or_other_timestamp_types_stay_wrapped(self):
        staged = replace(self.dataset, post_filter_columns=(d.Column('copy', 'value'),))
        micros = replace(self.dataset, preparation_sql='SELECT * REPLACE (CAST(ts AS TIMESTAMP) AS ts) FROM source')
        for dataset in (staged, micros):
            with self.subTest(dataset=dataset), d.DuckDBEngine(dataset, self.metrics) as engine:
                self.assertNotIn('"ts" >= make_timestamp_ns(', engine.explain(self.spec)['sql'])
        with (d.DuckDBEngine.from_frame(pl.read_parquet(self.path), self.metrics) as frame_engine,
              d.DuckDBEngine(self.dataset, self.metrics) as engine):
            self.assertNotIn('"ts" >= make_timestamp_ns(', frame_engine.explain(self.spec)['sql'])
            open_spec = replace(self.spec, filters=(replace(self.bound, value=(None, self.day)),))
            self.assertIn('epoch_ns(CAST("ts" AS TIMESTAMP_NS)) <=', engine.explain(open_spec)['sql'])
            overall = d.QuerySpec(('sales',), filters=(self.bound,))
            self.assertIn('epoch_ns(CAST("ts" AS TIMESTAMP_NS)) >=', engine.explain(overall)['sql'])

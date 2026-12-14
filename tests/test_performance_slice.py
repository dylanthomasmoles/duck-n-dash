from dataclasses import replace
from collections import Counter
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import duckdb
import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.models import _dataset_render, time_bound_ns


METRIC = d.Metric('volume', 'SUM(value)')
SPEC = d.QuerySpec(('volume',), x='day', grain='daily')


class PerformanceSliceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.first = self.folder / 'first.parquet'
        self.write(self.first, [3, 5])
        self.dataset = d.Dataset(str(self.folder / '*.parquet'))

    def write(self, path, values):
        pl.DataFrame({'day': [date(2026, 1, i + 1) for i in range(len(values))],
                      'value': values}).write_parquet(path)

    def test_dashboard_resolves_manifest_once_on_cold_warm_refresh_and_export(self):
        app = AppTest.from_string(f"""
import duckndash as d
d.Dashboard('Manifest', d.Dataset({self.dataset.paths!r}), (d.Metric('volume','SUM(value)'),),
    plots=(d.KPICard('Volume','volume'), d.TimeSeriesPlot('Series','day','volume'))).render()
""")
        calls = []
        original = d.Dataset.files

        def record(dataset):
            calls.append(dataset.paths)
            return original(dataset)

        with patch.object(d.Dataset, 'files', record):
            app.run()
            self.assertFalse(app.exception)
            engine = app.session_state['dashboard:Manifest:engine'][1]
            self.addCleanup(engine.close)
            self.assertEqual(calls, [self.dataset.paths])
            app.run()
            self.assertEqual(len(calls), 2)
            app.button(key='Manifest:generate_report').click().run()
            self.assertFalse(app.error)
            self.assertEqual(len(calls), 3)
            self.assertEqual(app.metric[0].value, '8')
            extra = self.folder / 'extra.parquet'
            self.write(extra, [7])
            app.run()
            self.assertEqual(app.metric[0].value, '15')
            extra.unlink()
            app.run()
            self.assertEqual(app.metric[0].value, '8')
            replacement = self.folder / 'pending'
            self.write(replacement, [12])
            replacement.replace(self.first)
            app.run()
            self.assertEqual(app.metric[0].value, '12')
            registrations = []
            read_parquet = duckdb.DuckDBPyConnection.read_parquet

            def register(connection, paths, **kwargs):
                registrations.append(paths)
                return read_parquet(connection, paths, **kwargs)

            with patch.object(duckdb.DuckDBPyConnection, 'read_parquet', register):
                app.button(key='Manifest:refresh').click().run()
                self.assertFalse(app.exception)
            self.assertEqual(registrations, [[str(self.first.resolve())]])
            self.assertEqual(len(calls), 7)
            self.assertFalse(app.get('download_button'))

    def test_manifest_stats_each_file_once_and_keeps_version_shape(self):
        second = self.folder / 'second.parquet'
        self.write(second, [2])
        paths = [self.first.resolve(), second.resolve()]
        actual_stat = Path.stat
        with patch.object(Path, 'stat', autospec=True, side_effect=actual_stat) as stats:
            version = self.dataset.version()
        self.assertEqual([call.args[0] for call in stats.call_args_list], paths)
        self.assertEqual(version, tuple((str(p), actual_stat(p).st_size, actual_stat(p).st_mtime_ns)
                                        for p in paths))

    def test_manifest_scope_cleans_up_on_exception_and_frame_uses_no_files(self):
        with d.DuckDBEngine(self.dataset, (METRIC,)) as engine:
            with self.assertRaisesRegex(RuntimeError, 'abort'), _dataset_render(self.dataset):
                self.assertEqual(engine.query(SPEC)['volume'].to_list(), [3, 5])
                self.write(self.folder / 'second.parquet', [10])
                self.assertEqual(engine.query(SPEC)['volume'].to_list(), [3, 5])
                raise RuntimeError('abort')
            self.assertEqual(engine.query(SPEC)['volume'].to_list(), [13, 5])
        with patch.object(d.Dataset, 'files', side_effect=AssertionError('unexpected manifest')):
            with d.DuckDBEngine.from_frame(pl.read_parquet(self.first), (METRIC,)) as engine:
                self.assertEqual(engine.query(SPEC)['volume'].to_list(), [3, 5])

    def test_refresh_replaces_an_already_resolved_render_manifest(self):
        with d.DuckDBEngine(self.dataset, (METRIC,)) as engine:
            with _dataset_render(self.dataset), patch.object(
                    d.Dataset, 'files', autospec=True, side_effect=d.Dataset.files) as manifests:
                self.assertEqual(engine.query(SPEC)['volume'].to_list(), [3, 5])
                self.write(self.folder / 'second.parquet', [7])
                self.assertEqual(engine.query(SPEC)['volume'].to_list(), [3, 5])
                self.assertEqual(manifests.call_count, 1)
                engine.refresh()
                self.assertEqual(engine.query(SPEC)['volume'].to_list(), [10, 5])
                self.assertEqual(manifests.call_count, 2)

    def test_benchmark_counts_exact_superset_and_augmented_query_paths(self):
        from scripts.benchmark_dashboard import track_cache

        totals = replace(SPEC, metrics=('volume', 'rows'))
        derived = replace(SPEC, metrics=('double',))
        metrics = (METRIC, d.Metric('rows', 'COUNT(*)'), d.DerivedMetric('double', 'volume * 2'))
        counts = Counter()
        with d.DuckDBEngine(self.dataset, metrics) as engine, ExitStack() as stack:
            track_cache(stack, counts)
            engine.query(totals)
            engine.query(totals)
            engine.query(SPEC)
            with patch.object(engine, '_compile', side_effect=AssertionError('compiled source query')):
                self.assertEqual(engine.query(derived)['double'].to_list(), [6, 10])
            engine.filter_options('value')
            engine.filter_options('value')
        self.assertEqual(counts, dict(query_source=1, query_exact_hit=1, query_superset_hit=1,
                                      query_augmented=1, other_cache_hits=1, other_cache_misses=1))

    def test_bounded_references_skip_scalar_bounds_but_open_bounds_scan(self):
        calls = []
        original = duckdb.DuckDBPyConnection.sql

        def record(connection, sql, *args, **kwargs):
            if sql.startswith('SELECT min(epoch_ns'):
                calls.append(sql)
            return original(connection, sql, *args, **kwargs)

        start, end = date(2026, 1, 1), date(2026, 1, 2)
        bounded = replace(SPEC, start=start, end=end)
        totals = replace(bounded, metrics=('doubled',))
        empty = replace(bounded, filters=(d.Predicate('value', 'eq', -1),))
        with d.DuckDBEngine(self.dataset, (METRIC, d.DerivedMetric('doubled', '2 * volume'))) as engine, patch.object(
                duckdb.DuckDBPyConnection, 'sql', record):
            expected = (time_bound_ns(start), time_bound_ns(end, upper=True))
            self.assertEqual(engine.time_series_bounds(bounded), expected)
            self.assertEqual(engine.time_series_bounds(
                replace(SPEC, filters=(d.Predicate('day', 'range', (start, end)),))), expected)
            self.assertEqual(engine.time_series_bounds(empty), expected)
            self.assertEqual(engine.time_series_averages(bounded)['volume'].to_list(), [4])
            self.assertEqual(engine.time_series_averages(totals)['doubled'].to_list(), [16])
            self.assertEqual(engine.time_series_averages(empty)['volume'].to_list(), [None])
            self.assertEqual(calls, [])
            self.assertEqual(engine.time_series_bounds(replace(bounded, end=None)), expected)
            self.assertEqual(engine.time_series_bounds(replace(empty, end=None)), (expected[0], None))
            self.assertEqual(len(calls), 2)

    def test_runtime_explain_profiles_source_even_after_query_cache_hit(self):
        spec = replace(SPEC, filters=(d.Predicate('value', 'range', (3, None)),))
        with d.DuckDBEngine(self.dataset, (METRIC,)) as engine:
            engine.query(spec)
            previous = engine.explain(spec)
            runtime = engine.explain(spec, analyze=True)
            self.assertIsInstance(previous['plan'], str)
            self.assertEqual(runtime['sql'], previous['sql'])
            self.assertEqual(runtime['parameters'], [3])
            root = runtime['plan']['operator'][0]
            pending = [root]
            scanned = []
            while pending:
                operator = pending.pop()
                if operator['type'] == 'TABLE_SCAN':
                    scanned.append(operator['intermediate_rows'])
                pending.extend(operator.get('children', ()))
            self.assertIn(2, scanned)
            self.assertEqual(runtime['plan']['query']['total_rows_scanned'], 2)

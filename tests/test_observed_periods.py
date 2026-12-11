"""Observed results and reference parity without source scans."""
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import duckdb
import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.reports import snapshot


METRICS = (d.Metric('quotes', 'SUM(quoted)'),
           d.Metric('sales', 'SUM(sold)', null_value=0, scope='sales'),
           d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
           d.RollingMetric('conversion', name='moving'))
SPEC = d.QuerySpec(('quotes', 'sales', 'conversion'), x='ts', grain='daily', group_by=('channel',))


def scans(seen):
    execute = duckdb.DuckDBPyRelation.pl

    def record(relation, *args, **kwargs):
        plan = relation.explain()
        seen.append((plan.count('PARQUET_SCAN'), plan.count('ARROW_SCAN')))
        return execute(relation, *args, **kwargs)

    return patch.object(duckdb.DuckDBPyRelation, 'pl', record)


class ObservedPeriodsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'sparse.parquet'
        self.frame = pl.DataFrame({
            'ts': [datetime(2026, 1, day, hour) for day, hour in ((5, 9), (5, 15), (6, 10), (8, 10), (18, 10))],
            'channel': ['A', 'A', 'B', 'A', 'A'],
            'quoted': [100, 10, None, 20, 10], 'sold': [60, 0, None, None, 5],
        })
        self.frame.write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path))

    def test_sparse_rows_and_gap_markers_are_separate_from_table_and_export(self):
        spec = replace(SPEC, start=datetime(2026, 1, 5, 12), end=datetime(2026, 1, 6, 12))
        # Neither the sales scope nor all-null outputs define row membership.
        spec = replace(spec, filters=(d.Predicate('channel', 'eq', 'B', scope='sales'),))
        view = d.DataView('Observed', spec)
        plot = d.TimeSeriesPlot.from_view('T', view, y=('quotes', 'sales'),
                                          start=date(2026, 1, 5), end=date(2026, 1, 6))
        implicit = d.TimeSeriesPlot('I', 'ts', 'quotes', group_by='channel')
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            explicit = engine.query(spec)
            self.assertEqual(explicit.rows(), [(datetime(2026, 1, 5), 'A', 10, 0, None),
                                                (datetime(2026, 1, 6), 'B', None, 0, None)])
            table = d.DataTable.from_plot('Table', plot)
            assert_frame_equal(table.data(engine), explicit.drop('conversion'))
            assert_frame_equal(d.DataTable.from_view('Direct view', view).data(engine), explicit)
            self.assertEqual(len(snapshot('Export', (plot, table), ('T', 'Table'), engine).sections[1].content[1]), 2)
            self.assertEqual(implicit.data(engine).height, 4)
            chart = implicit.figure(engine)
            a = next(trace for trace in chart.data if trace.meta['group']['channel'] == 'A')
            self.assertEqual(list(a.y), [110, None, 20, None, 10])
            empty = engine.query(replace(spec, filters=(d.Predicate('channel', 'eq', 'absent'),)))
            self.assertTrue(empty.is_empty())

    def test_warm_means_match_source_definitions_for_fills_scopes_and_grains(self):
        weekly = d.RollingMetric('quotes', d.CalendarWindow('weeks', 4), name='long')
        adjusted = d.DerivedMetric('adjusted', 'moving + quotes', null_value=7, fill='all')
        no_sales = d.Metric('no_sales', 'SUM(sold) FILTER (WHERE FALSE)')
        metrics = (*METRICS, weekly, adjusted, no_sales)
        effective = replace(SPEC, start=datetime(2026, 1, 5, 12), end=datetime(2026, 1, 20, 10),
                            filters=(d.Predicate('channel', 'eq', 'A', scope='sales'),))
        with (d.DuckDBEngine(self.dataset, metrics) as warm, d.DuckDBEngine(self.dataset, metrics) as cold):
            requested = replace(effective, metrics=('quotes', 'sales', 'conversion', 'moving'))
            expected = cold.time_series_averages(requested, modes='mean')
            warm.query(effective)
            seen = []
            with scans(seen):
                assert_frame_equal(warm.time_series_averages(requested, modes='mean'), expected)
                self.assertEqual(seen, [(0, 1)])
                seen.clear()
                fallback = replace(requested, metrics=('long', 'adjusted'))
                assert_frame_equal(warm.time_series_averages(fallback, modes='mean'),
                                   cold.time_series_averages(fallback, modes='mean'))
                self.assertGreaterEqual(sum(source for source, _ in seen), 2)
                mixed = {'quotes': 'mean', 'conversion': 'overall'}
                assert_frame_equal(warm.time_series_averages(requested, modes=mixed),
                                   cold.time_series_averages(requested, modes=mixed))
            nulls = warm.query(replace(effective, metrics=('no_sales',)))
            self.assertTrue(all(value is None for value in nulls['no_sales']))
            self.assertEqual(nulls.height, 4)

    def test_cached_mean_uses_typed_null_for_missing_periods(self):
        self.frame.select('ts', 'sold').head(2).with_columns(
            pl.Series('ts', [datetime(2026, 1, 5), datetime(2026, 1, 7)]),
            pl.Series('sold', [5, 7]),
        ).write_parquet(self.path)
        for formula, replacement, expected in (('AVG(sold)', None, 2.5), ('SUM(sold)', 0.25, 2.0)):
            with self.subTest(formula=formula):
                avg_sales = d.Metric('avg_sales', formula, null_value=replacement)
                adjusted = d.DerivedMetric('adjusted', 'COALESCE(avg_sales, 3) // 2')
                spec = d.QuerySpec(('adjusted',), x='ts', grain='daily')
                with (d.DuckDBEngine(self.dataset, (avg_sales, adjusted)) as warm,
                      d.DuckDBEngine(self.dataset, (avg_sales, adjusted)) as cold):
                    self.assertEqual(cold.time_series_averages(spec, modes='mean')['adjusted'][0], expected)
                    # The dependency may have been loaded in a separate query.
                    warm.query(replace(spec, metrics=('avg_sales',)))
                    observed = warm.query(spec)
                    self.assertEqual(observed['ts'].dt.day().to_list(), [5, 7])
                    seen = []
                    with scans(seen):
                        self.assertEqual(warm.time_series_averages(spec, modes='mean')['adjusted'][0], expected)
                    self.assertEqual(seen, [(0, 1)])
                    table = d.DataTable('Observed', spec)
                    report = snapshot('Export', (table,), ('Observed',), warm)
                    rows = report.sections[0].content[1]
                    self.assertEqual([row[0][:10] for row in rows], ['2026-01-05', '2026-01-07'])

    def test_derived_only_chart_uses_cache_without_checking_types_for_complete_periods(self):
        pl.DataFrame({'ts': [datetime(2026, 1, 5), datetime(2026, 1, 6)],
                      'sold': [5, 7]}).write_parquet(self.path)
        base = d.Metric('avg_sales', 'AVG(sold)')
        adjusted = d.DerivedMetric('adjusted', 'COALESCE(avg_sales, 3) // 2')
        plot = d.TimeSeriesPlot('Daily', 'ts', 'adjusted')
        with d.DuckDBEngine(self.dataset, (base, adjusted)) as engine:
            plot.data(engine)  # Load the primary series without its operands.
            plot.average_lines = 'mean'
            seen = []
            with (scans(seen),
                  patch.object(engine, '_reference_aggregate_types',
                               side_effect=AssertionError('Complete periods looked up types'))):
                reference = plot.figure(engine).data[-1]
            self.assertEqual(list(reference.y), [3.0, 3.0])
            self.assertEqual(seen, [(0, 1)])

    def test_complete_activity_can_share_with_a_full_span_reference_that_needs_types(self):
        pl.DataFrame({'ts': [datetime(2026, 1, 5), datetime(2026, 1, 6)],
                      'sold': [5, 7]}).write_parquet(self.path)
        formula = 'COALESCE(avg_sales, 3) // 2'
        metrics = (d.Metric('avg_sales', 'AVG(sold)'),
                   d.DerivedMetric('activity', formula), d.DerivedMetric('full', formula, fill='all'))
        spec = d.QuerySpec(('activity', 'full'), x='ts', grain='daily', end=date(2026, 1, 7))
        with d.DuckDBEngine(self.dataset, metrics) as engine:
            engine.query(spec)
            seen = []
            with scans(seen):
                references = engine.time_series_averages(spec, modes='mean')
            self.assertEqual(references.row(0), (3.0, 2.5))
            # The trailing slot changes only the full-calendar reference.
            self.assertEqual(seen, [(0, 1), (1, 0)])

    def test_missing_dependency_type_falls_back_for_only_affected_reference(self):
        metrics = (d.Metric('avg_sales', 'AVG(sold)'), d.Metric('rows', 'COUNT(*)'),
                   d.DerivedMetric('adjusted', 'COALESCE(avg_sales, 3) // 2'))
        spec = d.QuerySpec(('adjusted', 'rows'), x='ts', grain='daily')
        with (d.DuckDBEngine(self.dataset, metrics) as warm, d.DuckDBEngine(self.dataset, metrics) as cold):
            expected = cold.time_series_averages(spec, modes='mean')
            warm.query(spec)  # No cached type for avg_sales.
            seen = []
            with scans(seen):
                assert_frame_equal(warm.time_series_averages(spec, modes='mean'), expected)
            self.assertEqual(seen, [(0, 1), (1, 0)])

    def test_means_with_group_exclusions_keep_retained_population_in_gaps(self):
        market = d.Metric('market', 'SUM(quoted)', exclude_group_by=('channel',), fill='all')
        spec = replace(SPEC, metrics=('market',))
        with (d.DuckDBEngine(self.dataset, (market,)) as warm,
              d.DuckDBEngine(self.dataset, (market,)) as cold):
            expected = cold.time_series_averages(spec, modes='mean')
            warm.query(spec)
            seen = []
            with scans(seen):
                assert_frame_equal(warm.time_series_averages(spec, modes='mean'), expected)
            self.assertEqual(seen, [(1, 0)])

    def test_three_mean_references_on_first_toggle_cold_render_and_export(self):
        code = f"""
import duckndash as d
import streamlit as st
from {__name__} import METRICS
mean = st.checkbox('Mean', key='mean')
d.Dashboard('Mean', d.Dataset({str(self.path)!r}), METRICS, plots=tuple(
    d.TimeSeriesPlot(m, 'ts', m, group_by='channel', average_lines='mean' if mean else False)
    for m in ('quotes','sales','conversion'))).render()
"""
        seen = []
        with scans(seen):
            app = AppTest.from_string(code).run()
            self.assertFalse(app.exception)
            self.assertEqual(seen, [(1, 0)])
            seen.clear()
            app.checkbox(key='mean').set_value(True).run()
            self.assertFalse(app.exception)
            self.assertEqual(seen, [(0, 1)])
            seen.clear()
            app.button(key='Mean:generate_report').click().run()
            self.assertFalse(app.error)
            self.assertEqual(seen, [])
            engine = app.session_state['dashboard:Mean:engine'][1]
            engine.refresh()
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual(seen, [(1, 0), (0, 1)])
            engine.close()

    def test_seven_day_window_uses_calendar_distance_on_sparse_cached_buckets(self):
        derived = replace(SPEC, metrics=('moving',))
        with (d.DuckDBEngine(self.dataset, METRICS) as warm, d.DuckDBEngine(self.dataset, METRICS) as cold):
            expected = cold.query(derived)
            warm.query(SPEC)
            seen = []
            with scans(seen):
                assert_frame_equal(warm.query(derived), expected)
                self.assertEqual(seen, [(0, 1)])
            self.assertAlmostEqual(expected.filter(pl.col('ts').dt.day() == 18)['moving'][0], (5 / 7) / 10)

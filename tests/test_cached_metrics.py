"""Cached augmentation and cold-query equivalence through engine and dashboard."""
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import duckdb
import numpy as np
import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d


METRICS = (
    d.Metric('quotes', 'SUM(quoted)'),
    d.Metric('sales', 'SUM(sold)', null_value=0),
    d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
    d.RollingMetric('conversion', name='moving'),
    d.Metric('filled', 'SUM(sold)', null_value=0, fill='all'),
    d.RollingMetric('filled', name='padded'),
)


def facts():
    rows = [
        (1, 'A', 10, 2), (1, 'A', 0, 9), (3, 'A', 2, 0), (4, 'A', 0, None),
        (6, 'A', 1, None), (8, 'A', 3, 2), (10, 'A', 5, 3),
        (3, 'B', 1, 1), (5, 'B', 6, None), (8, 'B', 0, 0),
        (2, None, 4, 0), (4, None, 6, None), (10, None, 2, 1),
    ]
    days, groups, quotes, sales = zip(*rows)
    return pl.DataFrame({
        'day': [date(2026, 1, day) for day in days],
        'moment': [datetime(2026, 1, day, 14 if index == 1 else 10) for index, day in enumerate(days)],
        'cohort': groups, 'quoted': quotes, 'sold': sales,
    })


DAILY = d.QuerySpec(('sales', 'quotes'), x='day', grain='daily', group_by=('cohort',))


class CachedMetricTests(unittest.TestCase):
    def test_first_dashboard_toggle_reads_only_cached_buckets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'facts.parquet'
            facts().write_parquet(path)
            script = f"""
import streamlit as st
from datetime import date
import duckndash as d
from {__name__} import METRICS
names = ('sales', 'quotes', 'moving') if st.checkbox('7-day moving conversion', key='moving') else ('sales', 'quotes')
start = date(2026, 1, 4) if st.checkbox('Zoom', key='zoom') else None
if 'moving' in names:
    view = d.DataView('Daily queries', d.QuerySpec(names, x='day', grain='daily', group_by=('cohort',)))
    trend = d.TimeSeriesPlot.from_view('Daily', view, y=names, start=start)
else:
    trend = d.TimeSeriesPlot('Daily', 'day', names, group_by='cohort', start=start)
d.Dashboard('Toggle', d.Dataset({str(path)!r}), METRICS,
            plots=(trend, d.DataTable.from_plot('Daily values', trend))).render()
"""
            scans = []
            execute = duckdb.DuckDBPyRelation.pl

            def materialize(relation, *args, **kwargs):
                plan = relation.explain()
                if 'PARQUET_SCAN' in plan:
                    scans.append('source')
                elif 'ARROW_SCAN' in plan:
                    scans.append('cached')
                return execute(relation, *args, **kwargs)

            with patch.object(duckdb.DuckDBPyRelation, 'pl', materialize):
                app = AppTest.from_string(script).run()
                self.assertFalse(app.exception)
                self.assertEqual(scans, ['source'])
                app.checkbox(key='moving').set_value(True).run()
                self.assertFalse(app.exception)
                self.assertEqual(scans, ['source', 'cached'])
                actual = app.dataframe[0].value
                app.checkbox(key='zoom').set_value(True).run()
                self.assertTrue(app.dataframe[0].value.equals(actual))
                app.checkbox(key='moving').set_value(False).run()
                app.checkbox(key='moving').set_value(True).run()
                app.button(key='Toggle:generate_report').click().run()
                self.assertFalse(app.error)
                self.assertEqual(scans, ['source', 'cached'])
                app.session_state['dashboard:Toggle:engine'][1].close()

            with d.DuckDBEngine(d.Dataset(str(path)), METRICS) as cold:
                expected = cold.query(replace(DAILY, metrics=('sales', 'quotes', 'moving')))
            self.assertEqual(actual['cohort'].fillna('missing').tolist(),
                             expected['cohort'].fill_null('missing').to_list())
            self.assertEqual(actual['day'].tolist(), expected['day'].to_list())
            np.testing.assert_allclose(actual['moving'], expected['moving'].to_numpy(), equal_nan=True)
            # The ratio of daily averages is not an average of daily ratios.
            fourth = expected.filter((pl.col('day') == date(2026, 1, 4)) & (pl.col('cohort') == 'A'))
            self.assertAlmostEqual(fourth['moving'][0], 11 / 16)

    def test_constant_only_definitions_are_rejected_before_cold_or_warm_queries(self):
        base = d.Metric('sales', 'SUM(sold)')
        target = d.DerivedMetric('conversion_target', '0.25')
        chained = d.DerivedMetric('scaled_target', '100 * conversion_target')
        for invalid, path in (((target,), 'conversion_target'),
                              ((chained, target), 'scaled_target -> conversion_target')):
            with self.subTest(path=path):
                error = rf"must depend on an aggregate or rolling metric.*{path}"
                with self.assertRaisesRegex(ValueError, error):
                    d.DuckDBEngine.from_frame(facts(), (base, *invalid))

                valid = d.DerivedMetric(invalid[0].name, '100 * sales / NULLIF(sales, 0)')
                query = replace(DAILY, metrics=('sales', valid.name))
                with d.DuckDBEngine.from_frame(facts(), (base, valid)) as engine:
                    expected = engine.query(query)
                    with self.assertRaisesRegex(ValueError, error):
                        engine.set_metrics((base, *invalid))
                    assert_frame_equal(engine.query(query), expected)

                    # Direct registry edits must also be rejected before warm
                    # reuse or a cold query can reach data execution.
                    engine.metrics.update((metric.name, metric) for metric in invalid)
                    with (patch.object(engine, '_compile', side_effect=AssertionError('Compiled source')),
                          patch.object(engine, '_cached', side_effect=AssertionError('Reached cache'))):
                        for spec in (query, replace(query, group_by=())):
                            with self.assertRaisesRegex(ValueError, error):
                                engine.query(spec)

    def test_plain_nonaggregates_do_not_qualify_as_derived_dependencies(self):
        frame = pl.DataFrame({'sold': [1, 2, 3]})
        sales = d.Metric('sales', 'SUM(sold)')
        derived = d.DerivedMetric('target_pct', '100 * target')
        for formula in ('0.25', 'SUM(sold) OVER ()', '(SELECT SUM(sold) FROM prepared)'):
            with self.subTest(formula=formula):
                target = d.Metric('target', formula)
                error = r"DerivedMetric 'target_pct' must depend on an aggregate or rolling metric"
                with self.assertRaisesRegex(ValueError, error):
                    d.DuckDBEngine.from_frame(frame, (sales, target, derived))

        target = d.Metric('target', '0.25')
        with d.DuckDBEngine.from_frame(frame, (sales, target)) as warm:
            self.assertEqual(warm.query(d.QuerySpec(('target',))).height, 3)
            self.assertEqual(warm.query(d.QuerySpec(('sales', 'target'))).height, 1)
            warm.metrics[derived.name] = derived
            with patch.object(warm, '_compile', side_effect=AssertionError('Read source')):
                with self.assertRaisesRegex(ValueError, error):
                    warm.query(d.QuerySpec(('target_pct',)))

        # A literal operand can still accompany a genuine aggregate.
        mixed = d.DerivedMetric('target_gap', 'sales - target')
        with d.DuckDBEngine.from_frame(frame, (sales, target, mixed)) as engine:
            engine.query(d.QuerySpec(('sales', 'target')))
            self.assertEqual(engine.query(d.QuerySpec(('target_gap',))).rows(), [(5.75,)])

        product = d.Metric('product', 'PRODUCT(sold)')
        doubled = d.DerivedMetric('doubled', '2 * product')
        with d.DuckDBEngine.from_frame(frame, (product, doubled)) as engine:
            self.assertEqual(engine.query(d.QuerySpec(('doubled',))).rows(), [(12.0,)])

    def test_cached_derivation_and_rolling_use_raw_inputs_and_partition_activity(self):
        scope_metrics = (replace(METRICS[0], scope='exposure'), *METRICS[1:])
        shared = d.Predicate('moment', 'range', (datetime(2026, 1, 1, 12), datetime(2026, 1, 8, 11)))
        scoped = d.Predicate('quoted', 'range', (0, 6), scope='exposure')
        spec = replace(DAILY, x='moment', metrics=('sales', 'quotes', 'filled'), filters=(shared, scoped))
        with (d.DuckDBEngine.from_frame(facts(), scope_metrics) as warm,
              d.DuckDBEngine.from_frame(facts(), scope_metrics) as cold):
            # The operands can be in different frames with the same bucket identities.
            warm.query(replace(spec, metrics=('sales',)))
            warm.query(replace(spec, metrics=('quotes', 'filled')))
            with patch.object(warm, '_compile', side_effect=AssertionError('Read source')):
                for names in (('conversion',), ('sales', 'quotes', 'moving', 'padded', 'conversion')):
                    query = replace(spec, metrics=names)
                    assert_frame_equal(warm.query(query), cold.query(query))
            # The source's pre-replacement NULL is visible to plain derivation.
            derived = warm.query(replace(spec, metrics=('conversion',)))
            absent = derived.filter((pl.col('moment').dt.day() == 5) & (pl.col('cohort') == 'B'))
            self.assertIsNone(absent['conversion'][0])

    def test_explicit_reporting_bounds_allow_derivation_but_require_source_history_for_rolling(self):
        bounded = replace(DAILY, x='moment', start=datetime(2026, 1, 3, 11), end=datetime(2026, 1, 8, 11))
        with (d.DuckDBEngine.from_frame(facts(), METRICS) as warm,
              d.DuckDBEngine.from_frame(facts(), METRICS) as cold):
            warm.query(bounded)
            with patch.object(warm, '_compile', wraps=warm._compile) as compiled:
                derived = replace(bounded, metrics=('conversion',))
                assert_frame_equal(warm.query(derived), cold.query(derived))
                self.assertEqual(compiled.call_count, 0)
                rolling = replace(bounded, metrics=('moving',))
                assert_frame_equal(warm.query(rolling), cold.query(rolling))
                self.assertEqual(compiled.call_count, 1)

    def test_incompatible_inputs_query_source(self):
        roll = replace(DAILY, metrics=('moving',))
        cases = (
            (replace(DAILY, metrics=('sales',)), roll),
            (replace(DAILY, metrics=('conversion',)), roll),
            (DAILY, replace(roll, grain='weekly')),
            (DAILY, replace(roll, filters=(d.Predicate('cohort', 'eq', 'A'),))),
            (DAILY, replace(roll, x='moment')),
        )
        for initial, requested in cases:
            with self.subTest(initial=initial, requested=requested):
                with (d.DuckDBEngine.from_frame(facts(), METRICS) as warm,
                      d.DuckDBEngine.from_frame(facts(), METRICS) as cold):
                    warm.query(initial)
                    with patch.object(warm, '_compile', wraps=warm._compile) as compiled:
                        assert_frame_equal(warm.query(requested), cold.query(requested))
                        self.assertEqual(compiled.call_count, 1)

    def test_registry_change_and_source_refresh(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'facts.parquet'
            frame = facts()
            frame.write_parquet(path)
            with d.DuckDBEngine(d.Dataset(str(path)), METRICS[:2]) as engine:
                engine.query(DAILY)
                engine.set_metrics(METRICS)
                added = replace(DAILY, metrics=('moving',))
                with patch.object(engine, '_compile', wraps=engine._compile) as compiled:
                    first = engine.query(added)
                    self.assertEqual(compiled.call_count, 0)
                    changed = (replace(METRICS[0], formula='2 * SUM(quoted)'), *METRICS[1:])
                    engine.set_metrics(changed)
                    second = engine.query(added)
                    self.assertEqual(compiled.call_count, 1)
                    self.assertFalse(first.equals(second))
                    engine.query(DAILY)
                    frame.with_columns(pl.col('sold') * 2).write_parquet(path)
                    engine.refresh()
                    third = engine.query(added)
                    self.assertEqual(compiled.call_count, 3)
                    self.assertFalse(second.equals(third))

    def test_only_unmasked_derived_operands_can_feed_another_formula(self):
        initial = replace(DAILY, metrics=('conversion',))
        requested = replace(initial, metrics=('percentage',))
        for masked in (False, True):
            with self.subTest(masked=masked):
                conversion = replace(METRICS[2], fill='all', null_value=1 if masked else None)
                metrics = (*METRICS[:2], conversion,
                           d.DerivedMetric('percentage', 'conversion * 100', fill='all'))
                with (d.DuckDBEngine.from_frame(facts(), metrics) as warm,
                      d.DuckDBEngine.from_frame(facts(), metrics) as cold):
                    warm.query(initial)
                    with patch.object(warm, '_compile', wraps=warm._compile) as compiled:
                        assert_frame_equal(warm.query(requested), cold.query(requested))
                        self.assertEqual(compiled.call_count, int(masked))

    def test_overall_derivation_preserves_duckdb_arithmetic(self):
        metrics = (d.Metric('total', 'SUM(quoted)'), d.Metric('count', 'COUNT(*)'),
                   d.Metric('missing', 'SUM(sold) FILTER (WHERE FALSE)', null_value=9),
                   d.DerivedMetric('nested', 'total // NULLIF(count, 0)'),
                   d.DerivedMetric('adjusted', 'nested * 10 + 1'),
                   d.DerivedMetric('raw_missing', 'missing + 1'))
        initial = d.QuerySpec(('total', 'count', 'missing'))
        requested = replace(initial, metrics=('adjusted', 'nested', 'total', 'missing', 'raw_missing'))
        with (d.DuckDBEngine.from_frame(facts(), metrics) as warm,
              d.DuckDBEngine.from_frame(facts(), metrics) as cold):
            warm.query(initial)
            with patch.object(warm, '_compile', side_effect=AssertionError('Read source')):
                assert_frame_equal(warm.query(requested), cold.query(requested))

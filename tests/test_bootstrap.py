"""Statistical oracles and integration checks for joint Bayesian draws."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import polars as pl
from polars.testing import assert_frame_equal

import duckndash as dnd
from duckndash.bootstrap import _prepare, _evaluate


METRICS = (
    dnd.Metric('quotes', 'COUNT(*)'),
    dnd.Metric('sales', 'SUM(sold)'),
    dnd.Metric('premium', 'SUM(premium)'),
    dnd.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
    dnd.DerivedMetric('average_premium', 'premium / NULLIF(sales, 0)', null_value=0),
    dnd.DerivedMetric('premium_per_quote', 'premium / NULLIF(quotes, 0)'),
)
JOINT = ('conversion', 'average_premium', 'premium_per_quote')


def quotes():
    return pl.DataFrame({'customer': ['a', 'a', 'b', 'c', 'd', 'e'],
                         'group': ['A', 'A', 'A', 'A', 'B', 'B'],
                         'sold': [0, 1, 0, 0, 1, 0],
                         'premium': [0., 200., 0., 0., 300., 0.]})


class BootstrapTests(unittest.TestCase):
    def test_joint_metrics_and_observed_values(self):
        with dnd.DuckDBEngine.from_frame(quotes(), METRICS) as engine:
            result = engine.bayesian_bootstrap(dnd.BootstrapSpec(JOINT, group_by='group', draws=100))
            error = result.draws.select((pl.col('conversion') * pl.col('average_premium')
                                         - pl.col('premium_per_quote')).abs().max()).item()
            self.assertLess(error, 1e-10)
            expected = engine.query(dnd.QuerySpec(JOINT, group_by=('group',)))
            assert_frame_equal(result.observed, expected, check_dtypes=False)
            self.assertEqual(result.draws.height, 200)
            self.assertEqual(result.diagnostics['sampling_units'], 6)

    def test_joint_evaluator_is_invariant_to_normalizing_each_draw(self):
        frame = quotes()
        frame = pl.concat([frame, frame.with_columns(pl.lit('B').alias('group'))])
        names = ('quotes', 'sales', 'premium', *JOINT)
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            spec = dnd.BootstrapSpec(names, group_by='group', unit='customer', draws=32)
            prepared = _prepare(engine, spec, ())
            counts, matrices = prepared[2:4]
            self.assertGreater(counts.max(), 1)
            self.assertTrue(set(matrices[0][0]).intersection(matrices[1][0]))
            weights = np.random.default_rng(42).gamma(counts, size=(spec.draws, len(counts)))
            unnormalized = _evaluate(engine, *prepared, weights, 0)
            normalized = _evaluate(engine, *prepared, weights / weights.sum(axis=1, keepdims=True), 0)
            assert_frame_equal(unnormalized, normalized, rel_tol=1e-12, abs_tol=1e-12)

    def test_customer_contributions_and_distinct_denominator(self):
        metrics = METRICS + (dnd.metrics.CountDistinct('customers', 'customer'),
                            dnd.DerivedMetric('customer_conversion', 'sales / customers'),)
        with dnd.DuckDBEngine.from_frame(quotes(), metrics) as engine:
            spec = dnd.BootstrapSpec(('customer_conversion', 'quotes', 'customers'), unit='customer', draws=50)
            compiler, groups, counts, matrices, sizes = _prepare(engine, spec, ())
            self.assertEqual(counts.sum(), 5)
            # One customer has two quotes; other contributions identify sale status.
            weights = np.arange(1, len(counts)+1, dtype=float)[None, :]
            actual = _evaluate(engine, compiler, groups, counts, matrices, sizes, weights, 0)
            terms = matrices[0][1]
            if not matrices[0][2]:
                weights = weights[:, matrices[0][0]]
            weighted = weights @ terms
            sales_index = next(i for i, sql in enumerate(compiler.terms) if sql.startswith('COALESCE(SUM(sold)'))
            customers_index = next(i for i, sql in enumerate(compiler.terms) if sql.startswith('MAX(CASE'))
            expected = weighted[0, sales_index] / weighted[0, customers_index]
            self.assertAlmostEqual(actual['customer_conversion'][0], expected)
            result = engine.bayesian_bootstrap(spec)
            self.assertAlmostEqual(result.observed['customer_conversion'][0], 2/5)
            np.testing.assert_allclose(result.draws['customers'].to_numpy(), 5)
            self.assertGreater(result.draws['quotes'].std(), 0)

    def test_compression_exact_for_explicit_aggregated_weights(self):
        with dnd.DuckDBEngine.from_frame(quotes(), METRICS) as engine:
            spec = dnd.BootstrapSpec(JOINT, group_by='group', draws=2)
            compressed = _prepare(engine, spec, ())
            raw = _prepare(engine, replace(spec, compression='none'), ())
            self.assertEqual(compressed[2].sum(), len(quotes()))
            self.assertLess(len(compressed[2]), len(raw[2]))

            def signatures(prepared):
                _, _, counts, matrices, _ = prepared
                signatures = [[] for _ in counts]
                for g, (indices, values, dense) in enumerate(matrices):
                    for j, index in enumerate(indices):
                        signatures[index].append((g, tuple(values[index if dense else j])))
                return [tuple(s) for s in signatures]

            lookup = {s: i for i, s in enumerate(signatures(compressed))}
            raw_weights = np.arange(1, len(raw[2])+1, dtype=float)[None, :]
            combined = np.zeros((1, len(compressed[2])))
            for i, signature in enumerate(signatures(raw)):
                combined[0, lookup[signature]] += raw_weights[0, i]
            a = _evaluate(engine, *compressed, combined, 0)
            b = _evaluate(engine, *raw, raw_weights, 0)
            assert_frame_equal(a, b)

    def test_hand_calculated_customer_weights(self):
        frame = pl.DataFrame({'customer': ['a', 'a', 'b', 'c', 'c'],
                              'sold': [0, 1, 0, 0, 1],
                              'premium': [0., 200., 0., 0., 300.]})
        metrics = METRICS + (dnd.metrics.CountDistinct('customers', 'customer'),
                            dnd.DerivedMetric('customer_conversion', 'sales/customers'))
        names = ('customers', 'sales', 'quotes', 'premium', 'customer_conversion', 'average_premium')
        with dnd.DuckDBEngine.from_frame(frame, metrics) as engine:
            prepared = _prepare(engine, dnd.BootstrapSpec(names, unit='customer', compression='none'), ())
            # Canonical contribution order is b (no sale), a (£200), c (£300).
            # Gamma weights 2,3,5 normalize to customer weights .6,.9,1.5.
            result = _evaluate(engine, *prepared, np.array([[2., 3., 5.]]), 0)
            np.testing.assert_allclose(result.select(names).row(0),
                                       [3., 2.4, 5.4, 630., .8, 262.5])

    def test_beta_moments_and_binary_compression(self):
        frame = pl.DataFrame({'sold': [1]*3 + [0]*7, 'premium': [100.]*3 + [0.]*7})
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            result = engine.bayesian_bootstrap(dnd.BootstrapSpec('conversion', draws=20_000))
            self.assertEqual(result.diagnostics['unique_contribution_vectors'], 2)
            self.assertAlmostEqual(result.draws['conversion'].mean(), .3, delta=.004)
            self.assertAlmostEqual(result.draws['conversion'].var(), 3*7/(100*11), delta=.001)

    def test_shared_units_identical_paired_scenarios(self):
        frame = quotes().drop('group')
        frame = pl.concat([frame.with_columns(pl.lit(g).alias('group')) for g in ('A', 'B', 'C')])
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            result = engine.bayesian_bootstrap(dnd.BootstrapSpec(JOINT, unit='customer', group_by='group', draws=100))
            self.assertEqual(result.diagnostics['sampling_units'], 5)
            difference = result.compare(baseline={'group': 'A'}, comparison={'group': 'C'})
            self.assertEqual(difference.draws.select(pl.all().exclude('draw').abs().max()).row(0), (0., 0., 0.))
            self.assertEqual(difference.summary()['probability_positive'].to_list(), [0., 0., 0.])

    def test_scopes_filters_nulls_and_scalar_formulas(self):
        frame = quotes().with_columns(pl.Series('value', [None, 10., None, None, 20., 40.]))
        metrics = METRICS + (
            dnd.Metric('mean', 'AVG(value)'),
            dnd.Metric('count_known', 'COUNT(value)'),
            dnd.Metric('scoped', 'SUM(premium)', scope='sale'),
            dnd.metrics.CountDistinct('eligible_customers', 'customer', scope='sale'),
            dnd.Metric('filtered', 'SUM(value) FILTER (WHERE sold=1)'),
            dnd.Metric('case', 'CASE WHEN COUNT(*) > 0 THEN COALESCE(SUM(value), 0) / COUNT(*) ELSE 0 END'),
        )
        names = ('mean', 'count_known', 'scoped', 'eligible_customers', 'filtered', 'case')
        filters = (dnd.Predicate('sold', 'eq', 1, scope='sale'),)
        with dnd.DuckDBEngine.from_frame(frame, metrics) as engine:
            spec = dnd.BootstrapSpec(names, unit='customer', group_by='group', draws=20)
            result = engine.bayesian_bootstrap(spec, filters)
            expected = engine.query(dnd.QuerySpec(names, group_by=('group',), filters=filters))
            assert_frame_equal(result.observed, expected, check_dtypes=False)
            # Compile another scope and revisit cached contributions with a new draw count.
            engine.bayesian_bootstrap(spec, (dnd.Predicate('sold', 'eq', 0, scope='sale'),))
            again = engine.bayesian_bootstrap(replace(spec, draws=30), filters)
            assert_frame_equal(again.observed, result.observed)
            filtered = engine.bayesian_bootstrap(spec, filters + (dnd.Predicate('group', 'eq', 'A'),))
            self.assertEqual(filtered.observed['group'].to_list(), ['A'])

    def test_empty_no_sales_and_all_sales(self):
        with dnd.DuckDBEngine.from_frame(quotes(), METRICS) as engine:
            no_sales = engine.bayesian_bootstrap(dnd.BootstrapSpec(JOINT, draws=10),
                                                 (dnd.Predicate('sold', 'eq', 0),))
            self.assertEqual(no_sales.draws['conversion'].to_list(), [0.]*10)
            self.assertEqual(no_sales.draws['average_premium'].null_count(), 10)
            summary = no_sales.summary().filter(pl.col('metric') == 'average_premium')
            self.assertEqual(summary['valid_draws'][0], 0)
            self.assertIsNone(summary['median'][0])
            all_sales = engine.bayesian_bootstrap(dnd.BootstrapSpec('conversion', draws=10),
                                                  (dnd.Predicate('sold', 'eq', 1),))
            np.testing.assert_allclose(all_sales.draws['conversion'].to_numpy(), 1)
            empty = engine.bayesian_bootstrap(dnd.BootstrapSpec(('quotes', 'sales', 'conversion'), draws=2),
                                             (dnd.Predicate('group', 'eq', 'missing'),))
            self.assertEqual(empty.observed.row(0), (0., None, None))
            self.assertEqual(empty.draws.rows(), [(0, 0., None, None), (1, 0., None, None)])
            grouped_empty = engine.bayesian_bootstrap(dnd.BootstrapSpec(JOINT, group_by='group', draws=2),
                                                     (dnd.Predicate('group', 'eq', 'missing'),))
            self.assertTrue(grouped_empty.draws.is_empty())
            self.assertTrue(grouped_empty.summary().is_empty())

    def test_composite_unit_multicolumn_and_null_groups(self):
        frame = quotes().with_columns(pl.Series('segment', [None, None, 'x', 'x', 'x', 'x']))
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            spec = dnd.BootstrapSpec('conversion', group_by=('group', 'segment'), unit=('customer', 'group'), draws=5)
            result = engine.bayesian_bootstrap(spec)
            self.assertEqual(result.observed.height, 3)
            self.assertEqual(result.summary().height, 3)
            comparison = result.compare(baseline={'group': 'A', 'segment': None},
                                        comparison={'group': 'B', 'segment': 'x'})
            self.assertEqual(comparison.draws.height, 5)

    def test_comparison_direction_relative_zero_and_validation(self):
        frame = pl.DataFrame({'group': ['A', 'B'], 'sold': [0, 1], 'premium': [0., 100.]})
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            result = engine.bayesian_bootstrap(dnd.BootstrapSpec('conversion', group_by='group', draws=10))
            diff = result.compare(baseline={'group': 'A'}, comparison={'group': 'B'})
            self.assertEqual(diff.draws['conversion'].to_list(), [1.]*10)
            self.assertEqual(diff.summary()['probability_positive'][0], 1.)
            relative = result.compare(baseline={'group': 'A'}, comparison={'group': 'B'}, relative=True)
            self.assertEqual(relative.draws['conversion'].null_count(), 10)
            self.assertIsNone(relative.summary()['probability_positive'][0])
            for baseline in ({}, {'group': 'missing'}):
                with self.assertRaises(ValueError):
                    result.compare(baseline=baseline, comparison={'group': 'B'})
            with self.assertRaises(ValueError):
                result.summary(1)

    def test_reproducibility_cache_protection_and_memory_batches(self):
        with dnd.DuckDBEngine.from_frame(quotes(), METRICS) as engine:
            spec = dnd.BootstrapSpec(JOINT, draws=100, working_memory_mb=.001)
            first = engine.bayesian_bootstrap(spec)
            self.assertLess(first.diagnostics['batch_size'], 100)
            with patch('duckndash.bootstrap._prepare', side_effect=AssertionError('Cache miss')):
                second = engine.bayesian_bootstrap(spec)
                engine.bayesian_bootstrap(replace(spec, seed=12))
            assert_frame_equal(first.draws, second.draws, check_exact=True)
            with dnd.DuckDBEngine.from_frame(quotes(), METRICS) as fresh:
                assert_frame_equal(first.draws, fresh.bayesian_bootstrap(spec).draws, check_exact=True)
            first.diagnostics['invalid_draws']['conversion'] = 999
            first.draws = first.draws.clear()
            self.assertEqual(engine.bayesian_bootstrap(spec).diagnostics['invalid_draws']['conversion'], 0)
            with self.assertRaisesRegex(ValueError, 'cannot fit'):
                engine.bayesian_bootstrap(replace(spec, working_memory_mb=1e-9))

    def test_seed_reproducibility_across_engines_and_independent_groups(self):
        frame = pl.DataFrame({'group': ['A']*10 + ['B']*10,
                              'sold': [1]*3 + [0]*7 + [1]*3 + [0]*7})
        spec = dnd.BootstrapSpec('conversion', group_by='group', draws=10_000)
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            result = engine.bayesian_bootstrap(spec)
            a = result.draws.filter(pl.col('group') == 'A')['conversion'].to_numpy()
            b = result.draws.filter(pl.col('group') == 'B')['conversion'].to_numpy()
            self.assertAlmostEqual(np.corrcoef(a, b)[0, 1], 0., delta=.04)
        with dnd.DuckDBEngine.from_frame(frame.reverse(), METRICS) as engine:
            assert_frame_equal(result.draws, engine.bayesian_bootstrap(spec).draws)

    def test_errors_and_unsupported_metrics(self):
        bad = ('COUNT(DISTINCT group)', 'MEDIAN(premium)', 'SUM(premium) OVER ()',
               '(SELECT SUM(premium) FROM source)', 'premium + COUNT(*)', '__bb_t0 + COUNT(*)')
        for formula in bad:
            with self.subTest(formula=formula), dnd.DuckDBEngine.from_frame(quotes(), (dnd.Metric('bad', formula),)) as engine:
                with self.assertRaisesRegex(ValueError, 'bad'):
                    engine.bayesian_bootstrap(dnd.BootstrapSpec('bad', unit='customer', draws=2))
        with dnd.DuckDBEngine.from_frame(quotes().with_columns(pl.lit(None).cast(pl.String).alias('customer')), METRICS) as engine:
            with self.assertRaisesRegex(ValueError, 'cannot be null'):
                engine.bayesian_bootstrap(dnd.BootstrapSpec('conversion', unit='customer', draws=2))
        for kwargs in ({'draws': 0}, {'seed': -1}, {'compression': 'approximate'}, {'working_memory_mb': 0}, {'unit': ()}):
            with self.assertRaises(ValueError):
                dnd.BootstrapSpec('conversion', **kwargs)

    def test_nonfinite_inputs_rolling_and_missing_dependencies(self):
        with dnd.DuckDBEngine.from_frame(quotes().with_columns(pl.lit(float('inf')).alias('premium')), METRICS) as engine:
            with self.assertRaisesRegex(ValueError, 'finite'):
                engine.bayesian_bootstrap(dnd.BootstrapSpec('premium', draws=2))
        rolling = dnd.RollingMetric('conversion', dnd.CalendarWindow(periods=2), name='rolling')
        with dnd.DuckDBEngine.from_frame(quotes(), (*METRICS, rolling)) as engine:
            with self.assertRaisesRegex(ValueError, 'rolling'):
                engine.bayesian_bootstrap(dnd.BootstrapSpec('rolling', draws=2))
        missing = dnd.DerivedMetric('missing', 'nonexistent + 1')
        with self.assertRaisesRegex(ValueError, 'Unknown metric: nonexistent'):
            dnd.DuckDBEngine.from_frame(quotes(), (*METRICS, missing))

    def test_post_filter_columns_and_file_invalidation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'quotes.parquet'
            quotes().write_parquet(path)
            dataset = dnd.Dataset(str(path), post_filter_columns=(dnd.Column('total', 'SUM(premium) OVER ()'),))
            with dnd.DuckDBEngine(dataset, METRICS + (dnd.Metric('total_mean', 'AVG(total)'),)) as engine:
                spec = dnd.BootstrapSpec('total_mean', draws=5)
                a = engine.bayesian_bootstrap(spec)
                b = engine.bayesian_bootstrap(spec, (dnd.Predicate('group', 'eq', 'A'),))
                self.assertEqual(a.observed['total_mean'][0], 500)
                self.assertEqual(b.observed['total_mean'][0], 200)
                quotes().with_columns((pl.col('premium')*2).alias('premium')).write_parquet(path)
                self.assertEqual(engine.bayesian_bootstrap(spec).observed['total_mean'][0], 1000)
                engine.set_metrics((dnd.Metric('total_mean', 'AVG(total)*2'),))
                self.assertEqual(engine.bayesian_bootstrap(spec).observed['total_mean'][0], 2000)


class BootstrapDisplayTests(unittest.TestCase):
    def test_existing_plot_types_and_source_vs_output_filters(self):
        spec = dnd.BootstrapSpec(JOINT, group_by='group', draws=20)
        displays = (
            dnd.HistogramPlot('hist', x='conversion', group_by='group', marginal='box'),
            dnd.BoxPlot('box', x='conversion', group_by='group'),
            dnd.ScatterPlot('scatter', x='conversion', y='average_premium', group_by='group'),
            dnd.DataTable('table', query=dnd.QuerySpec(('conversion',), group_by=('group',))),
        )
        with dnd.DuckDBEngine.from_frame(quotes(), METRICS) as engine:
            for nested in displays:
                adapter = dnd.BootstrapDisplay('boot', spec, nested)
                with patch('streamlit.plotly_chart') as chart, patch('streamlit.dataframe') as table:
                    adapter.render(engine)
                    self.assertTrue(chart.called or table.called)
            adapter = dnd.BootstrapDisplay('boot', spec, displays[0])
            self.assertEqual(adapter.data(engine, (dnd.Predicate('group', 'eq', 'A'),))['group'].unique().to_list(), ['A'])
            nested = dnd.ScatterPlot('filtered', x='conversion', y='average_premium',
                                    filters=(dnd.Predicate('draw', 'range', (0, 1)),))
            with patch('streamlit.plotly_chart') as chart:
                dnd.BootstrapDisplay('boot', spec, nested).render(engine)
                self.assertEqual(len(chart.call_args.args[0].data[0].x), 4)
            with patch('duckndash.bootstrap._prepare', side_effect=AssertionError('Cache miss')):
                comparison = dnd.BootstrapDisplay('delta', spec, displays[2],
                    baseline={'group': 'A'}, comparison={'group': 'B'})
                self.assertEqual(comparison.data(engine).height, 20)
            with patch('streamlit.dataframe') as table:
                dnd.DataTable.from_plot('summary', dnd.BootstrapDisplay('boot', spec, displays[0], view='summary')).render(engine)
                self.assertEqual(table.call_args.args[0].num_rows, 6)
            nested_summary = dnd.DataTable('summary', query=dnd.QuerySpec(
                ('median', 'lower', 'upper'), group_by=('metric', 'group')))
            with patch('streamlit.dataframe') as table:
                dnd.BootstrapDisplay('summary', spec, nested_summary, view='summary').render(engine)
                self.assertEqual(table.call_args.args[0].num_rows, 6)

    def test_frame_engine_owns_snapshot_and_closes(self):
        frame = quotes()
        with dnd.DuckDBEngine.from_frame(frame, METRICS) as engine:
            frame.replace_column(2, pl.Series('sold', [0]*len(frame)))
            self.assertEqual(engine.query(dnd.QuerySpec(('sales',)))['sales'][0], 2)
            connection = engine._connection
        with self.assertRaises(Exception):
            connection.sql('SELECT 1')


if __name__ == '__main__':
    unittest.main()

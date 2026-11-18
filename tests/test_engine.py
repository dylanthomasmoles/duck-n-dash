from datetime import date
from pathlib import Path
import tempfile
import unittest

import polars as pl

from duckndash import (RollingMetric, CalendarWindow, BinSpec, Dataset, DuckDBEngine, Metric, OneWayPlot,
                              Predicate, QuerySpec, XYPlot, TimeSeriesPlot)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'facts.parquet'
        self.rows = [
            dict(day=date(2026, 1, 1), species='A', quotes=10, income=100., age=10.),
            dict(day=date(2026, 1, 3), species='A', quotes=2, income=60., age=20.),
            dict(day=date(2026, 1, 3), species='B', quotes=4, income=20., age=30.),
            dict(day=date(2026, 1, 4), species='C', quotes=1, income=2., age=40.),
            dict(day=date(2026, 1, 4), species=None, quotes=1, income=3., age=None),
        ]
        self.write()
        self.metrics = (Metric('quotes', 'SUM(quotes)', null_value=0),
                        Metric('nipq', 'SUM(income)/NULLIF(SUM(quotes),0)'),
                        Metric('filled', 'SUM(income)/NULLIF(SUM(quotes),0)', null_value=0))
        self.engine = DuckDBEngine(Dataset(str(self.path)), self.metrics)

    def write(self):
        pl.DataFrame(self.rows).write_parquet(self.path)

    def tearDown(self):
        self.engine.close()
        self.tmp.cleanup()



    def test_metric_missing_values_and_replacements(self):
        frame = self.engine.query(QuerySpec(('quotes', 'nipq', 'filled'), grain='daily', x='day'))
        missing = frame.filter(pl.col('day') == date(2026, 1, 2)).row(0, named=True)
        self.assertEqual(missing['quotes'], 0)
        self.assertIsNone(missing['nipq'])
        self.assertEqual(missing['filled'], 0)
        with DuckDBEngine(Dataset(str(self.path)), self.metrics + (RollingMetric('quotes', CalendarWindow(periods=3)),)) as engine:
            unknown = engine.query(QuerySpec(('quotes_3d',), grain='daily', x='day'))
            self.assertAlmostEqual(unknown['quotes_3d'][2],16/3)

    def test_grains_and_overall(self):
        for grain in ('weekly', 'monthly', 'annually'):
            frame = self.engine.query(QuerySpec(('quotes', 'nipq'), grain=grain, x='day'))
            self.assertEqual(float(frame['quotes'][0]), 18)
            self.assertAlmostEqual(frame['nipq'][0], 185/18)
        self.assertEqual(self.engine.query(QuerySpec(('quotes',)))['quotes'][0], 18)

    def test_partial_bucket_respects_reporting_start(self):
        frame = self.engine.query(QuerySpec(('quotes',), grain='monthly',
                                 start=date(2026, 1, 3), end=date(2026, 1, 4), x='day'))
        self.assertEqual(frame['quotes'][0], 8)


    def test_category_rank_uses_filtered_bar_not_row_count(self):
        self.rows += [dict(day=date(2026, 1, 4), species='B', quotes=0, income=0., age=1.)] * 20
        self.write()
        frame = self.engine.one_way('species', 'quotes', max_categories=1)
        self.assertEqual(frame['category'][0], 'A')
        frame = self.engine.one_way('species', 'quotes', max_categories=1,
                                    filters=(Predicate('day', 'range', (date(2026, 1, 3), date(2026, 1, 3))),))
        self.assertEqual(frame['category'][0], 'B')

    def test_filters_and_empty_selection(self):
        f = (Predicate('species', 'eq', "A' OR TRUE --"),)
        self.assertEqual(self.engine.query(QuerySpec(('quotes',), filters=f)).height, 1)
        self.assertEqual(self.engine.query(QuerySpec(('quotes',), filters=f))['quotes'][0],0)
        self.assertEqual(self.engine.query(QuerySpec(('quotes',), grain='daily', filters=(Predicate('species', 'in', ()),), x='day')).height, 0)
        self.assertEqual(self.engine.filter_options('species'), ('A', 'B', 'C'))

    def test_other_reaggregates_and_toggle(self):
        frame = self.engine.one_way('species', 'quotes', ('nipq',), max_categories=1)
        self.assertEqual(frame['category'].to_list(), ['A', 'Other'])
        self.assertAlmostEqual(frame['nipq'][1], 25/6)
        self.assertEqual(self.engine.one_way('species', 'quotes', max_categories=1, show_other=False).height, 1)
        frame = self.engine.one_way('species', 'quotes', levels=('C', 'A'))
        self.assertEqual(frame['category'].to_list(), ['C', 'A', 'Other'])

    def test_null_category_and_real_other_are_distinct(self):
        self.rows.append(dict(day=date(2026, 1, 4), species='Other', quotes=2, income=5., age=50.))
        self.write()
        frame = self.engine.one_way('species', 'quotes', max_categories=20)
        self.assertEqual(frame.height, 5)
        self.assertEqual(sum(frame['is_other']), 0)
        frame = self.engine.one_way('species', 'quotes', levels=('Other',))
        self.assertEqual(frame['is_other'].to_list(), [False, True])

    def test_bin_modes_boundaries_and_cache(self):
        explicit = BinSpec('explicit', edges=(0, 20, 40), labels=('young', 'old'))
        frame = self.engine.one_way('age', 'quotes', bins=explicit)
        self.assertEqual(frame['category'].to_list(), ['young', 'old', None])
        self.assertEqual([float(v) for v in frame['quotes']], [10, 7, 1])
        edges = self.engine.bin_edges('age', BinSpec(n=2))
        self.assertEqual(len(edges), 3)
        self.assertEqual(self.engine.one_way('age', 'quotes', bins=BinSpec(n=2))['quotes'].sum(), 18)
        self.assertEqual(self.engine.bin_edges('age', BinSpec('quantile', n=2, lower_quantile=0, upper_quantile=1)), (10., 25., 40.))
        self.rows = [dict(day=date(2026, 1, 1), species='A', quotes=2, income=1., age=5.)] * 3
        self.write()
        self.assertEqual(self.engine.bin_edges('age', BinSpec('quantile', n=10)), (5.,))
        self.assertEqual(self.engine.one_way('age', 'quotes', bins=BinSpec(n=2)).height, 1)

    def test_cache_invalidates_and_clones(self):
        spec = QuerySpec(('quotes',))
        self.assertEqual(self.engine.query(spec)['quotes'][0], 18)
        self.rows[0]['quotes'] = 20
        self.write()
        self.assertEqual(self.engine.query(spec)['quotes'][0], 28)
        self.engine.refresh()
        self.assertIn('SELECT', self.engine.explain(spec)['sql'])

    def test_preparation_and_identifier_quoting(self):
        dataset = Dataset(str(self.path), preparation_sql='SELECT quotes AS "quote count" FROM source')
        with DuckDBEngine(dataset, (Metric('total', 'SUM("quote count")'),)) as engine:
            self.assertIn('quote count', engine.schema())
            frame = engine.query(QuerySpec(('total',), filters=(Predicate('quote count', 'range', (2, 4)),)))
            self.assertEqual(frame['total'][0], 6)


    def test_superset_query_is_reused(self):
        from unittest.mock import patch
        self.engine.query(QuerySpec(('quotes', 'nipq'), grain='weekly', x='day'))
        with patch.object(self.engine, '_compile', side_effect=AssertionError('Duplicate query')):
            result = self.engine.query(QuerySpec(('nipq',), grain='weekly', x='day'))
        self.assertEqual(result.columns, ['day', 'nipq'])


    def test_integer_bin_labels_and_precomputed_figure(self):
        self.assertEqual(self.engine._bin_label('quotes', 21, 26.4, False), '21-26')
        self.assertEqual(self.engine._bin_label('quotes', 26.4, 31.8, False), '27-31')
        self.assertEqual(self.engine._bin_label('quotes', 75, float('inf'), True), '75+')
        query = QuerySpec(('quotes',), x='species')
        frame = self.engine.query(query)
        plot = XYPlot('Prepared', x=query.x, y=query.metrics, group_by=query.group_by)
        fig = plot.figure_from_data(frame, self.engine.metrics)
        self.assertEqual(len(fig.data), 1)
        self.assertLess(fig.layout.legend.y, -.2)

    def test_direct_xy_configuration_and_unique_plot_names(self):
        from duckndash import Dashboard
        plot = TimeSeriesPlot('Direct', x='day', y='nipq', grain='weekly', group_by=('species',))
        self.assertEqual(plot.query.metrics, ('nipq',))
        self.assertEqual(len(plot.figure(self.engine).data), 4)
        with self.assertRaisesRegex(ValueError, 'Duplicate plot names: Direct'):
            Dashboard('Duplicates', self.engine.dataset, self.metrics,
                      plots=(plot, OneWayPlot('Direct', 'species', 'quotes')))
        dashboard = Dashboard('Mutated', self.engine.dataset, self.metrics,
                              plots=(plot, OneWayPlot('Other', 'species', 'quotes')))
        dashboard.plots[1].name = 'Direct'
        with self.assertRaisesRegex(ValueError, 'Duplicate plot names: Direct'):
            dashboard.render()
        with self.assertRaisesRegex(ValueError, 'nonempty name'):
            Dashboard('Blank', self.engine.dataset, self.metrics,
                      plots=(OneWayPlot(' ', 'species', 'quotes'),))
        with self.assertRaisesRegex(ValueError, 'unique metric'):
            TimeSeriesPlot('Empty', x='day')

    def test_aligned_plot_api_and_precomputed_one_way(self):
        from unittest.mock import patch
        from duckndash import Filter
        from dataclasses import fields
        plot = OneWayPlot('Aligned', x='species', bar='quotes', y='nipq',
                          customise=lambda fig: fig.update_layout(height=610))
        self.assertEqual(plot.y, ('nipq',))
        frame = self.engine.one_way('species', 'quotes', ('nipq',))
        with patch.object(self.engine, 'one_way', side_effect=AssertionError('Unexpected query')):
            figure = plot.figure_from_data(frame, self.engine.metrics)
        self.assertEqual(len(figure.data), 2)
        self.assertEqual(figure.data[0].yaxis, 'y')
        self.assertEqual(figure.data[1].yaxis, 'y2')
        self.assertEqual(figure.layout.height, 610)
        self.assertEqual(figure.layout.xaxis.title.text, 'species')
        self.assertEqual(len(OneWayPlot('Bars', x='species', bar='quotes').figure(self.engine).data), 1)
        with self.assertRaisesRegex(ValueError, 'unique metric'):
            OneWayPlot('Duplicates', x='species', bar='quotes', y=('nipq', 'nipq'))
        self.assertNotIn('alias', {f.name for f in fields(Filter)})
        self.assertEqual(Filter('species', label='Species').label, 'Species')

    def test_figures_and_validation(self):
        self.assertEqual(len(TimeSeriesPlot('x', y=('nipq',), grain='daily', group_by=('species',), x='day').figure(self.engine).data), 4)
        fig = OneWayPlot('one', 'species', 'quotes', ('nipq',)).figure(self.engine)
        self.assertEqual(fig.data[1].yaxis, 'y2')
        with self.assertRaises(ValueError):
            self.engine.query(QuerySpec(('quotes',), x='unknown'))
        with self.assertRaises(ValueError):
            BinSpec('explicit', edges=(1, 1))


if __name__ == '__main__':
    unittest.main()

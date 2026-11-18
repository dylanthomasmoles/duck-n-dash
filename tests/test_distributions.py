from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

from duckndash import (
    BarPlot, BinSpec, BoxPlot, Dataset, DerivedMetric, DuckDBEngine, HistogramPlot,
    Metric, PlotGroup, Predicate, Dashboard,
)


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'facts.parquet'
        pl.DataFrame({
            'value': [0., 1., 2., 4., 8., 100., -1., 2., 4., None, float('nan'), float('inf'), float('-inf'), 3.],
            'group': ['A'] * 6 + ['B'] * 7 + [None],
            'channel': ['Direct', 'Broker'] * 7,
            'factor': ['Other', 'Missing', None, 'X', 'X', 'Y', 'Other', 'X', 'Y', None, 'Y', 'Z', 'Z', 'Y'],
            'quotes': [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14],
            'sales': [1, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 0, 1],
        }).write_parquet(self.path)
        self.dataset = Dataset(str(self.path))
        self.metrics = (Metric('quotes', 'SUM(quotes)', alias='Quotes', format=',.0f'),
                        Metric('sales', 'SUM(sales)', scope='sold'),
                        DerivedMetric('conversion', 'sales/NULLIF(quotes,0)', format='.1%'),
                        Metric('balance', 'SUM(quotes) - 20'))
        self.engine = DuckDBEngine(self.dataset, self.metrics)

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def test_histogram_endpoints_empty_cells_and_density(self):
        bins = BinSpec('explicit', show_tails=False, edges=(0, 2, 4, 10))
        frame = self.engine.histogram('value', bins=bins, group_by='group')
        self.assertEqual(frame.filter(pl.col('group') == 'A')['count'].to_list(), [2, 1, 2])
        self.assertEqual(frame.filter(pl.col('group') == 'B')['count'].to_list(), [0, 1, 1])
        self.assertEqual(frame.filter(pl.col('group').is_null())['count'].to_list(), [0, 1, 0])
        self.assertEqual(frame['count'].sum(), 8)  # excludes -1, 100 and nonfinite/null
        self.assertEqual(frame.height, 9)
        for stacked in (False, True):
            figure = HistogramPlot('Density', 'value', bins=bins, group_by='group',
                                   normalization='probability_density', stacked=stacked).figure(self.engine)
            self.assertEqual(len(figure.data), 3)
            for trace in figure.data:
                self.assertAlmostEqual(sum(v * width for v, width in zip(trace.y, trace.width)), 1)
                self.assertEqual(list(trace.x), [1, 3, 7])
                self.assertEqual(list(trace.width), [2, 2, 6])
                self.assertEqual(trace.opacity, 1 if stacked else .5)
                self.assertEqual(trace.type, 'bar')
                self.assertIn('Density:', trace.hovertemplate)
            self.assertEqual(figure.layout.barmode, 'stack' if stacked else 'overlay')
        final = self.engine.histogram('value', bins=BinSpec('explicit', show_tails=False, edges=(0, 2, 4)), group_by='group')
        self.assertEqual(final.filter(pl.col('group') == 'A')['count'].to_list(), [2, 2])

    def test_source_edges_are_stable_finite_shared_and_quantiles(self):
        for spec in (BinSpec(n=3), BinSpec('quantile', n=4)):
            whole = self.engine.histogram('value', bins=spec, group_by='group')
            selected = self.engine.histogram('value', bins=spec, group_by='group', filters=(Predicate('group', 'eq', 'B'),))
            a = whole.filter(pl.col('group') == 'A')
            b = whole.filter(pl.col('group') == 'B')
            assert_frame_equal(a.select('bin_left', 'bin_right'), b.select('bin_left', 'bin_right'))
            assert_frame_equal(b, selected)
            self.assertEqual(whole['count'].sum(), 10)
            self.assertEqual(whole['bin_left'].min(), -1)
            self.assertEqual(whole['bin_right'].max(), 100)
        multi = self.engine.histogram('value', group_by=('group', 'channel'))
        self.assertEqual(multi['count'].sum(), 10)
        self.assertIn('channel', multi.columns)

    def test_static_and_dashboard_filters_intersect_for_distributions(self):
        static = (Predicate('value', 'range', (2, 8)),)
        shared = (Predicate('group', 'eq', 'A'),)
        hist = HistogramPlot('Filtered', 'value', filters=static, marginal='box').figure(self.engine, shared)
        bar = next(t for t in hist.data if t.type == 'bar')
        box = next(t for t in hist.data if t.type == 'box')
        self.assertEqual(sum(bar.y), 3)
        self.assertEqual(box.customdata[0][0], 3)
        standalone = BoxPlot('Filtered boxes', 'value', filters=static).figure(self.engine, shared)
        self.assertEqual(standalone.data[0].median, box.median)
        self.assertEqual(standalone.data[0].lowerfence, box.lowerfence)
        self.assertEqual(standalone.data[0].upperfence, box.upperfence)

    def test_constant_and_singleton_populations(self):
        path = Path(self.temp.name) / 'constant.parquet'
        pl.DataFrame({'value': [5., 5., 9.], 'group': ['constant', 'constant', 'single']}).write_parquet(path)
        with DuckDBEngine(Dataset(str(path))) as engine:
            for group, count, value in [('constant', 2, 5.), ('single', 1, 9.)]:
                frame = engine.box_summary('value', group_by='group', filters=(Predicate('group', 'eq', group),))
                summary = frame.row(0, named=True)
                self.assertEqual(summary['count'], count)
                self.assertTrue(all(summary[c] == value for c in ('q1', 'median', 'q3', 'lower_fence', 'upper_fence')))
        # Automatic boundaries use the unfiltered source, so use a constant source here.
        pl.DataFrame({'value': [5., 5.]}).write_parquet(path)
        with DuckDBEngine(Dataset(str(path))) as engine:
            for spec in (BinSpec(), BinSpec('quantile')):
                frame = engine.histogram('value', bins=spec)
                self.assertEqual(frame.select('bin_left', 'bin_right', 'count').row(0), (4.5, 5.5, 2))
                self.assertEqual(HistogramPlot('Constant', 'value', bins=spec).figure(engine).data[0].width[0], 1)
            self.assertTrue(engine.histogram('value', bins=BinSpec('explicit', show_tails=False, edges=(0, 1))).is_empty())

    def test_collapsed_central_edges_retain_rare_tails(self):
        path = Path(self.temp.name) / 'skewed.parquet'
        pl.DataFrame({'value': [0.] + [5.] * 998 + [10.]}).write_parquet(path)
        with DuckDBEngine(Dataset(str(path))) as engine:
            self.assertEqual(engine.bin_edges('value', BinSpec()), (5.,))
            frame = engine.histogram('value')
            self.assertEqual(frame['count'].sum(), 1000)
            self.assertEqual(frame['bin_left'].min(), 0)
            self.assertEqual(frame['bin_right'].max(), 10)

    def test_box_quartiles_observed_whiskers_and_no_samples(self):
        frame = self.engine.box_summary('value', group_by='group')
        summary = frame.filter(pl.col('group') == 'A').row(0, named=True)
        self.assertEqual([summary[c] for c in ('count', 'q1', 'median', 'q3', 'lower_fence', 'upper_fence')],
                         [6, 1.25, 3, 7, 0, 8])
        null = frame.filter(pl.col('group').is_null()).row(0, named=True)
        self.assertEqual(null['median'], 3)
        figure = BoxPlot('Boxes', 'value', group_by='group').figure_from_data(frame)
        self.assertEqual(len(figure.data), 3)
        self.assertEqual(list(figure.data[0].upperfence), [8])  # outlier 100 excluded
        for trace in figure.data:
            self.assertEqual(trace.orientation, 'h')
            self.assertIs(trace.boxpoints, False)
            self.assertIsNone(trace.x)
            self.assertEqual(len(trace.q1), 1)
            self.assertEqual(len(trace.y), 1)
        self.assertEqual(figure.layout.xaxis.type, 'linear')

    def test_margins_match_boxes_and_include_outside_groups(self):
        bins = BinSpec('explicit', show_tails=False, edges=(0, 2))
        histogram = self.engine.histogram('value', bins=bins, group_by='group')
        boxes = self.engine.box_summary('value', group_by='group')
        plot = HistogramPlot('Margin', 'value', bins=bins, group_by='group', marginal='box')
        figure = plot.figure_from_data(histogram, box_frame=boxes)
        standalone = BoxPlot('Boxes', 'value', group_by='group').figure_from_data(boxes)
        marginal_traces = [t for t in figure.data if t.type == 'box']
        for actual, expected in zip(marginal_traces, standalone.data):
            for attr in ('q1', 'median', 'q3', 'lowerfence', 'upperfence', 'customdata'):
                self.assertEqual(getattr(actual, attr), getattr(expected, attr))
            self.assertEqual(actual.marker.color, expected.marker.color)
        self.assertEqual(sum(bool(t.showlegend is not False) for t in figure.data), 3)
        for trace in figure.data:
            peers = [t for t in figure.data if t.legendgroup == trace.legendgroup]
            self.assertTrue(all(t.marker.color == trace.marker.color for t in peers))
        self.assertEqual(figure.layout.legend.groupclick, 'togglegroup')
        self.assertEqual(figure.layout.xaxis.matches, 'x2')
        self.assertLessEqual(figure.layout.xaxis.range[0], -1)
        self.assertGreaterEqual(figure.layout.xaxis.range[1], 8)
        self.assertEqual(figure.layout.xaxis.range, figure.layout.xaxis2.range)
        self.assertEqual(boxes['count'].sum(), 10)
        self.assertEqual(histogram['count'].sum(), 4)
        with self.assertRaisesRegex(ValueError, 'box_frame'):
            plot.figure_from_data(histogram)

    def test_empty_filters_scopes_types_and_cache_invalidation(self):
        empty = (Predicate('group', 'in', ()),)
        for group_by in ((), ('group',)):
            self.assertTrue(self.engine.histogram('value', filters=empty, group_by=group_by).is_empty())
            self.assertTrue(self.engine.box_summary('value', filters=empty, group_by=group_by).is_empty())
        for plot in (HistogramPlot('H', 'value', marginal='box'), BoxPlot('B', 'value'), BarPlot('Bar', 'factor', 'quotes')):
            self.assertEqual(len(plot.figure(self.engine, empty).data), 0)
        for method in (self.engine.histogram, self.engine.box_summary):
            for group_by in ('group', ('group', 'channel')):
                with self.assertRaisesRegex(ValueError, 'scoped'):
                    method('value', filters=(Predicate('group', 'eq', 'A', scope='sold'),), group_by=group_by)
            with self.assertRaisesRegex(ValueError, 'numeric'):
                method('factor')
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                method('value', group_by=('group', 'group'))
        self.assertGreater(self.engine.histogram('value', bins=BinSpec('explicit', show_tails=False, edges=(0, float('inf'))))['count'].sum(), 0)
        first_hist = self.engine.histogram('value')
        first_box = self.engine.box_summary('value')
        self.engine.set_metrics((Metric('changed', 'COUNT(*)'),))
        with patch.object(self.engine, '_distribution_source', side_effect=AssertionError('Cache missed')):
            assert_frame_equal(first_hist, self.engine.histogram('value'))
            assert_frame_equal(first_box, self.engine.box_summary('value'))
        self.engine.refresh()
        with patch.object(self.engine, '_distribution_source', wraps=self.engine._distribution_source) as compute:
            self.engine.histogram('value')
            self.engine.box_summary('value')
            self.assertEqual(compute.call_count, 2)
        # Automatic file-version invalidation, not just explicit Refresh.
        pl.DataFrame({'value': [42., 43.]}).write_parquet(self.path)
        self.assertEqual(self.engine.box_summary('value')['count'][0], 2)
        self.assertEqual(self.engine.histogram('value')['count'].sum(), 2)

    def test_null_only_source_and_prepared_no_query_paths(self):
        path = Path(self.temp.name) / 'null.parquet'
        pl.DataFrame({'value': [None, float('nan'), float('inf')]}, schema={'value': pl.Float64}).write_parquet(path)
        with DuckDBEngine(Dataset(str(path))) as engine:
            self.assertTrue(engine.histogram('value').is_empty())
            self.assertTrue(engine.box_summary('value').is_empty())
            self.assertFalse(HistogramPlot('Empty', 'value', marginal='box').figure(engine).data)
        hist = self.engine.histogram('value')
        boxes = self.engine.box_summary('value')
        bars = self.engine.one_way('factor', 'quotes')
        with patch.object(self.engine, 'histogram', side_effect=AssertionError('Query')), \
             patch.object(self.engine, 'box_summary', side_effect=AssertionError('Query')), \
             patch.object(self.engine, 'one_way', side_effect=AssertionError('Query')):
            for plot, frame in ((HistogramPlot('H', 'value'), hist), (BoxPlot('B', 'value'), boxes), (BarPlot('Bar', 'factor', 'quotes'), bars)):
                plot.customise = lambda figure: figure.update_layout(height=611)
                self.assertEqual(plot.figure_from_data(frame, self.engine.metrics).layout.height, 611)

    def test_bars_reuse_scope_derived_other_and_sparse_aggregates(self):
        filters = (Predicate('channel', 'eq', 'Direct'), Predicate('group', 'eq', 'A', scope='sold'))
        plot = BarPlot('Conversions', 'factor', 'conversion', group_by='group', filters=filters,
                       max_categories=2, stacked=True)
        expected = self.engine.one_way('factor', 'conversion', filters=filters, group_by='group', max_categories=2)
        figure = plot.figure(self.engine)
        prepared = plot.figure_from_data(expected, self.engine.metrics)
        self.assertEqual(figure.to_json(), prepared.to_json())
        self.assertEqual(figure.layout.barmode, 'relative')
        self.assertNotIn('yaxis2', figure.layout)
        self.assertEqual(figure.layout.yaxis.tickformat, '.1%')
        # Real Other/Missing, null and synthetic Other have separate category identities.
        identities = BarPlot('Identity', 'factor', 'quotes', levels=('Other', 'Missing', None)).figure(self.engine)
        self.assertEqual(len(identities.data[0].x), 4)
        self.assertEqual(list(identities.layout.xaxis.ticktext), ['Other', 'Missing', 'Missing', 'Other'])
        negative = BarPlot('Balance', 'factor', 'balance', group_by='group', stacked=True).figure(self.engine)
        self.assertTrue(any(value < 0 for trace in negative.data for value in trace.y if value is not None))
        self.assertTrue(all(trace.offsetgroup == 'stack' for trace in negative.data))
        bins = BinSpec('explicit', show_tails=False, edges=(0, 4, 10), labels=('Low', 'High'))
        binned = BarPlot('Binned', 'value', 'quotes', bins=bins, group_by=('group', 'channel'), show_other=False).figure(self.engine)
        self.assertTrue(all(trace.x == binned.data[0].x for trace in binned.data))
        grouped = BarPlot('Grouped', 'factor', 'quotes', group_by='group').figure(self.engine)
        self.assertEqual(grouped.layout.barmode, 'group')
        self.assertEqual(len(set(t.offsetgroup for t in grouped.data)), len(grouped.data))

    def test_dashboard_groups_visibility_and_name_validation(self):
        script = f'''
from duckndash import *
Dashboard('Distributions', Dataset({str(self.path)!r}), (Metric('quotes','SUM(quotes)'),),
 plots=(PlotGroup('Shapes', (
    BarPlot('Bars', 'factor', 'quotes'),
    HistogramPlot('Histogram', 'value', marginal='box'),
    BoxPlot('Boxes', 'value'),
 ), max_columns=2),)).render()
'''
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.get('plotly_chart')), 3)
        app.multiselect(key='Distributions:plots').set_value(['Boxes']).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.get('plotly_chart')), 1)
        with patch.object(DuckDBEngine, 'histogram', side_effect=AssertionError('Hidden histogram')), \
             patch.object(DuckDBEngine, 'box_summary', side_effect=AssertionError('Hidden box')), \
             patch.object(DuckDBEngine, 'one_way', side_effect=AssertionError('Hidden bar')):
            app.multiselect(key='Distributions:plots').set_value([]).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.get('plotly_chart'))
        with self.assertRaisesRegex(ValueError, 'Duplicate plot names'):
            Dashboard('Dup', self.dataset, self.metrics,
                      plots=(PlotGroup('group', BoxPlot('Same', 'value')), HistogramPlot('Same', 'value')))
        for kwargs in ({'normalization': 'percent'}, {'marginal': 'violin'}):
            with self.assertRaises(ValueError):
                HistogramPlot('Invalid', 'value', **kwargs)
        with self.assertRaises(ValueError):
            BarPlot('Invalid', 'factor', ('quotes', 'sales'))


if __name__ == '__main__':
    unittest.main()

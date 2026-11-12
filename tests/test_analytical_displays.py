from datetime import date, timedelta
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

from dashboard_engine import (
    BarPlot, BinSpec, BoxPlot, CalendarWindow, DataTable, Dataset, DerivedMetric,
    DoubleLiftPlot, DuckDBEngine, HeatmapPlot, HistogramPlot, KPICard, Metric,
    OneWayPlot, PlotGroup, Predicate, QuerySpec, RollingMetric, ScenarioTable,
    TimeSeriesPlot, XYPlot, Dashboard,
)


class AnalyticalDisplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'facts.parquet'
        pl.DataFrame({
            'date': [date(2026, 1, 1) + timedelta(days=i) for i in range(8)],
            'x': ['A', 'A', 'B', 'B', 'Other', 'Missing', None, 'C'],
            'y': ['U', 'U', 'V', 'U', 'V', None, 'U', 'V'],
            'age': [10, 15, 20, 30, 40, 50, 60, None],
            'premium': [100., 200., 300., 400., 500., 600., 700., 800.],
            'quotes': [10, 30, 5, 10, 2, 3, 4, 6],
            'sales': [1, 9, 1, 8, 1, 0, 2, 3],
            'income': [20., 60., 5., 10., 2., 3., 4., 6.],
        }).write_parquet(self.path)
        self.dataset = Dataset(str(self.path), time_column='date', missing_dates='no_activity')
        self.metrics = (Metric('quotes', 'SUM(quotes)', 'Quotes', ',.0f', additive=True),
                        Metric('income', 'SUM(income)', 'Income', '.2f'),
                        Metric('sales', 'COALESCE(SUM(sales),0)', scope='sold'),
                        DerivedMetric('conversion', 'sales/NULLIF(quotes,0)', 'Conversion', '.1%'))
        self.engine = DuckDBEngine(self.dataset, self.metrics)

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def test_heatmap_maps_original_rows_and_recalculates_ratios(self):
        frame = self.engine.heatmap('x', 'y', 'conversion', hover_metrics=('quotes',),
                                    x_levels=('A',), y_levels=('U',))
        cells = {(r['x_is_other'], r['y_is_other']): r for r in frame.to_dicts()}
        self.assertEqual(cells[(False, False)]['conversion'], .25)
        self.assertAlmostEqual(cells[(True, False)]['conversion'], 10/14)
        self.assertAlmostEqual(cells[(True, True)]['conversion'], 5/16)
        self.assertEqual(frame['quotes'].sum(), 70)
        scoped = self.engine.heatmap('x', 'y', 'conversion', x_levels=('A',), y_levels=('U',),
                                    filters=(Predicate('x', 'eq', 'B', scope='sold'),))
        cell = scoped.filter(pl.col('x_is_other') & ~pl.col('y_is_other'))
        self.assertAlmostEqual(cell['conversion'][0], 8/14)
        plot = HeatmapPlot('Cells', 'x', 'y', 'conversion', x_levels=('A',), y_levels=('U',),
                           hover_metrics=('quotes',), customise=lambda fig: fig.update_layout(height=612))
        figure = plot.figure_from_data(frame, self.engine.metrics)
        self.assertEqual(figure.layout.height, 612)
        self.assertIsNone(figure.data[0].z[1][0])
        self.assertFalse(figure.data[0].hoverongaps)
        self.assertIn('Quotes', figure.data[0].hovertemplate)
        self.assertIn('.1%', figure.data[0].hovertemplate)
        self.assertEqual(len(figure.data[0].customdata[0][0]), 3)

    def test_heatmap_ranking_levels_identities_and_empty_cells(self):
        ranked = self.engine.heatmap('x', 'y', 'quotes', rank_by='quotes', max_categories=1)
        self.assertEqual(set(ranked.filter(~pl.col('x_is_other'))['x_category']), {'A'})
        self.assertEqual(set(ranked.filter(~pl.col('y_is_other'))['y_category']), {'U'})
        kept = self.engine.heatmap('x', 'y', 'quotes', rank_by='quotes', max_categories=1, show_other=False)
        self.assertEqual(kept['quotes'].to_list(), [40])
        plot = HeatmapPlot('Names', 'x', 'y', 'quotes', x_levels=('Other', 'Missing', None), y_levels=('U', 'V', None))
        figure = plot.figure(self.engine)
        self.assertEqual(list(figure.layout.xaxis.ticktext), ['Other', 'Missing', 'Missing', 'Other'])
        self.assertEqual(len(set(figure.data[0].x)), 4)
        self.assertEqual(len(figure.data[0].y), 3)
        self.assertFalse(plot.figure(self.engine, (Predicate('x', 'in', ()),)).data)
        with self.assertRaisesRegex(ValueError, 'rank_by'):
            HeatmapPlot('No ranking', 'x', 'y', 'quotes')
        with self.assertRaisesRegex(ValueError, 'distinct'):
            self.engine.heatmap('x', 'x', 'quotes')

    def test_heatmap_numeric_bins_both_axes_and_scope_cache(self):
        frame = self.engine.heatmap('age', 'premium', 'conversion', hover_metrics=('quotes',),
            x_bins=BinSpec('explicit', edges=(0, 25, 80), labels=('Young', 'Older')),
            y_bins=BinSpec('explicit', edges=(0, 300, 900)))
        young = frame.filter((pl.col('x_order') == 0) & (pl.col('y_order') == 0))
        self.assertEqual(young['quotes'][0], 40)
        self.assertEqual(young['conversion'][0], .25)
        self.assertEqual(frame.filter(pl.col('x_category').is_null())['quotes'][0], 6)
        options = dict(x_bins=BinSpec(n=3), y_bins=BinSpec('quantile', n=3), hover_metrics=('quotes',))
        first = self.engine.heatmap('age', 'premium', 'conversion', **options)
        with patch.object(self.engine, '_factor_mapping', side_effect=AssertionError('Cache miss')):
            assert_frame_equal(self.engine.heatmap('age', 'premium', 'conversion', **options), first)
        changed = tuple(Metric('quotes', 'SUM(quotes) * 2') if m.name == 'quotes' else m for m in self.metrics)
        self.engine.set_metrics(changed)
        updated = self.engine.heatmap('age', 'premium', 'conversion', **options)
        self.assertEqual(updated['quotes'].sum(), first['quotes'].sum() * 2)
        self.engine.refresh()
        with patch.object(self.engine, '_factor_mapping', wraps=self.engine._factor_mapping) as compute:
            self.engine.heatmap('age', 'premium', 'conversion', **options)
            self.assertEqual(compute.call_count, 2)

    def test_plot_data_access_equivalence_and_primary_only(self):
        plots = (XYPlot('XY', 'age', 'quotes'), TimeSeriesPlot('Time', y='quotes'),
                 OneWayPlot('OW', 'x', 'quotes', y='conversion', group_by='y', shared_bars=True),
                 BarPlot('Bar', 'x', 'quotes'), HistogramPlot('H', 'age', marginal='box'), BoxPlot('B', 'age'),
                 HeatmapPlot('Heat', 'x', 'y', 'quotes', rank_by='quotes'))
        for plot in plots:
            with self.subTest(plot=plot.name):
                expected = plot.data(self.engine)
                with patch.object(type(plot), 'figure', side_effect=AssertionError('Source figure rendered')):
                    assert_frame_equal(DataTable.from_plot('Data', plot).data(self.engine), expected)
        self.assertNotIn('q1', DataTable.from_plot('H data', plots[4]).data(self.engine).columns)
        self.assertIn('y', DataTable.from_plot('OW data', plots[2]).data(self.engine).columns)
        filtered = DataTable('Filtered', QuerySpec(('quotes',), filters=(Predicate('x', 'eq', 'A'),)))
        self.assertIsNone(filtered.data(self.engine, (Predicate('y', 'eq', 'V'),))['quotes'][0])

    def test_scenario_alignment_null_keys_missing_zero_negative_and_ratios(self):
        path = Path(self.temp.name) / 'scenarios.parquet'
        pl.DataFrame({
            'version': ['base', 'new', 'base', 'new', 'new', 'base', 'new', 'base', 'base', 'new', None],
            'segment': [None, None, 'zero', 'zero', 'absent', 'neg', 'neg', 'mix', 'mix', 'mix', 'absent'],
            'quotes': [10, 20, 0, 3, 2, 2, 4, 10, 30, 30, 3],
            'income': [20., 60., 0., 6., 4., -10., -15., 10., 90., 90., 9.],
        }).write_parquet(path)
        metrics = (Metric('quotes', 'SUM(quotes)'), Metric('income', 'SUM(income)'),
                   DerivedMetric('ratio', 'income/NULLIF(quotes,0)'))
        with DuckDBEngine(Dataset(str(path)), metrics) as engine:
            table = ScenarioTable('Scenarios', 'version', 'base', ('income', 'ratio'), group_by='segment')
            frame = table.data(engine)
            self.assertFalse(any(frame['scenario'] == 'base'))
            rows = {(r['segment'], r['scenario'], r['metric']): r for r in frame.to_dicts()}
            self.assertEqual(rows[(None, 'new', 'ratio')]['relative_difference'], .5)
            self.assertIsNone(rows[('zero', 'new', 'income')]['relative_difference'])
            self.assertIsNone(rows[('absent', 'new', 'income')]['base_value'])
            self.assertIsNone(rows[('absent', None, 'income')]['absolute_difference'])
            self.assertEqual(rows[('neg', 'new', 'income')]['relative_difference'], .5)
            self.assertEqual(rows[('mix', 'new', 'ratio')]['base_value'], 2.5)
            self.assertAlmostEqual(rows[('mix', 'new', 'ratio')]['relative_difference'], .2)
            with patch.object(engine, 'query', side_effect=AssertionError('Scenario cache miss')):
                assert_frame_equal(table.data(engine), frame)
            engine.refresh()
            with patch.object(engine, 'query', wraps=engine.query) as query:
                table.data(engine)
                query.assert_called_once()
            null_base = ScenarioTable('Null base', 'version', None, 'income', group_by='segment').data(engine)
            self.assertEqual(null_base.filter((pl.col('segment') == 'absent') & (pl.col('scenario') == 'new'))['base_value'][0], 9)

    def test_table_kpi_batching_numeric_formatting_and_hidden_suppression(self):
        script = f'''
from dashboard_engine import *
Dashboard('Tables', Dataset({str(self.path)!r}), (
 Metric('quotes','SUM(quotes)',alias='Quote count',format=',.0f'),
 Metric('income','SUM(income)',format='.2f'),
 Metric('undefined','SUM(income)/NULLIF(0,0)',format='.2f'),
), plots=(PlotGroup('Summary', (
 DataTable('Totals', QuerySpec(('quotes','income'))), KPICard('Q','quotes'),
 KPICard('I','income',title='Net income'), KPICard('Empty','undefined'),
)),)).render()
'''
        calls = []
        original = DuckDBEngine._compile
        def compile_query(engine, spec):
            calls.append(spec)
            return original(engine, spec)
        with patch.object(DuckDBEngine, '_compile', compile_query):
            app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].metrics, ('quotes', 'income', 'undefined'))
        self.assertEqual(app.multiselect[0].label, 'Displays')
        self.assertEqual([m.value for m in app.metric], ['70', '110.00', '—'])
        self.assertEqual(app.metric[0].label, 'Quote count')
        self.assertEqual(app.metric[1].label, 'Net income')
        columns = json.loads(app.dataframe[0].proto.columns)
        self.assertEqual(columns['quotes']['label'], 'Quote count')
        self.assertEqual(columns['income']['type_config']['format'], '%.2f')
        table = DataTable('Numeric', QuerySpec(('quotes', 'income'))).data(self.engine)
        self.assertTrue(table.schema['income'].is_numeric())
        with patch.object(DuckDBEngine, 'query', side_effect=AssertionError('Hidden table/KPI queried')):
            app.multiselect(key='Tables:plots').set_value([]).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.metric)
        self.assertFalse(app.dataframe)

    def test_plot_derived_table_applied_controls_without_source_render(self):
        script = f'''
from dashboard_engine import *
p = Control('period','number',2)
g = Control('grain','selectbox','daily',options=('daily','weekly'))
q = Metric('quotes','SUM(quotes)',additive=True)
source = TimeSeriesPlot('Hidden source', y='smooth', grain=g)
Dashboard('Derived table', Dataset({str(self.path)!r},time_column='date',missing_dates='no_activity'),
 (q,RollingMetric(q,CalendarWindow(periods=p),name='smooth')),
 controls=ControlGroup('settings',(p,g)),
 plots=(DataTable.from_plot('Source data',source),)).render()
'''
        with patch.object(TimeSeriesPlot, 'render', side_effect=AssertionError('Source rendered')):
            app = AppTest.from_string(script).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.multiselect(key='Derived table:plots').options, ['Source data'])
            app.number_input[0].set_value(3)
            app.selectbox[0].set_value('weekly')
            app.button[0].click().run()
        self.assertFalse(app.exception)
        engine = app.session_state['dashboard:Derived table:engine'][1]
        self.assertEqual(engine.metrics['smooth'].window.periods, 3)
        expected = engine.query(QuerySpec(('smooth',), grain='weekly'))
        self.assertEqual(expected.height, 2)
        self.assertEqual(len(app.dataframe[0].value), expected.height)
        other = AppTest.from_string(script).run()
        self.assertEqual(other.session_state['dashboard:Derived table:engine'][1].metrics['smooth'].window.periods, 2)

    def test_kpi_scope_filters_and_unique_display_names(self):
        card = KPICard('Sales', 'sales', filters=(Predicate('x', 'eq', 'A', scope='sold'),))
        self.assertEqual(card.data(self.engine)['sales'][0], 10)
        self.assertEqual(card.data(self.engine, (Predicate('y', 'eq', 'V'),))['sales'][0], 0)
        with self.assertRaisesRegex(ValueError, 'Duplicate plot names'):
            Dashboard('Duplicate', self.dataset, self.metrics,
                      plots=(PlotGroup('Group', card), DataTable('Sales', QuerySpec(('quotes',)))))
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            DataTable('Neither')


class DoubleLiftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'paired.parquet'

    def tearDown(self):
        self.temp.cleanup()

    def engine(self, actual, base, candidate, exposure=None):
        values = {'a': actual, 'b': base, 'c': candidate}
        if exposure is not None:
            values['w'] = exposure
        pl.DataFrame(values, schema={k: pl.Float64 for k in values}).write_parquet(self.path)
        return DuckDBEngine(Dataset(str(self.path)))

    def test_weighted_means_ties_and_midpoint_buckets(self):
        with self.engine([1,3,5,7,9], [1]*5, [1,1,2,3,4], [1,3,2,2,2]) as engine:
            result = engine.double_lift('a','b','c',exposure='w',buckets=4)
            frame = result.buckets
            self.assertEqual(frame['bucket'].to_list(), [1,3,4])
            self.assertEqual(frame['row_count'].to_list(), [2,2,1])
            self.assertEqual(frame['exposure'].to_list(), [4,4,2])
            self.assertEqual(frame['actual'].to_list(), [2.5,6,9])
            self.assertEqual(frame['candidate_prediction'].to_list(), [1,2.5,4])
            self.assertEqual(frame['row_count'].sum(), result.diagnostics['eligible_rows'])
            self.assertEqual(frame['exposure'].sum(), result.diagnostics['eligible_exposure'])
            plot = DoubleLiftPlot('Paired', 'a','b','c',exposure='w',buckets=4,
                                  customise=lambda fig: fig.update_layout(height=617))
            figure = plot.figure(engine)
            self.assertEqual(len(figure.data), 4)
            self.assertEqual(figure.data[0].type, 'bar')
            self.assertEqual(list(figure.data[0].y), [4,4,2])
            self.assertEqual(figure.data[0].yaxis, 'y')
            self.assertEqual(figure.data[0].marker.color, '#808080')
            self.assertEqual(figure.data[0].opacity, .35)
            self.assertTrue(all(t.type == 'scatter' and t.yaxis == 'y2' for t in figure.data[1:]))
            self.assertEqual(list(figure.data[1].y), [2.5,6,9])
            self.assertEqual(figure.layout.yaxis.title.text, 'Exposure')
            self.assertEqual(figure.layout.yaxis2.title.text, 'Exposure-weighted mean')
            self.assertEqual(figure.layout.height, 617)
            self.assertEqual(figure.layout.meta['eligible_rows'], 5)
            self.assertEqual(len(figure.data[0].customdata), 3)
            assert_frame_equal(plot.data(engine), frame)
            filtered = DoubleLiftPlot('Filtered', 'a', 'b', 'c', exposure='w',
                                      filters=(Predicate('a', 'range', (1,7)),))
            d = filtered.diagnostics(engine, (Predicate('c', 'range', (1,2)),))
            self.assertEqual(d['eligible_rows'], 3)
            self.assertEqual(d['eligible_exposure'], 6)
            result.diagnostics['eligible_rows'] = -1
            engine.set_metrics((Metric('irrelevant','COUNT(*)'),))
            with patch.object(engine, '_where', side_effect=AssertionError('Lift cache miss')):
                self.assertEqual(plot.diagnostics(engine)['eligible_rows'], 5)
            engine.refresh()
            self.assertEqual(plot.diagnostics(engine)['eligible_rows'], 5)

    def test_difference_negative_predictions_and_unweighted_balance(self):
        with self.engine([10,20,30], [-2,0,2], [-1,-3,4]) as engine:
            result = engine.double_lift('a','b','c',ranking='difference',buckets=3)
            self.assertEqual(result.buckets['score_min'].to_list(), [-3,1,2])
            self.assertEqual(result.buckets['base_prediction'].to_list(), [0,-2,2])
            self.assertEqual(result.buckets['actual'].to_list(), [20,10,30])
            self.assertEqual(result.diagnostics['eligible_exposure'], 3)
            self.assertEqual(engine.double_lift('a','b','c').diagnostics['eligible_rows'], 1)
        with self.engine(list(range(100)), [1]*100, list(range(100))) as engine:
            frame = engine.double_lift('a','b','c',buckets=10).buckets
            self.assertEqual(frame['row_count'].to_list(), [10]*10)
            figure = DoubleLiftPlot('Rows', 'a', 'b', 'c').figure(engine)
            self.assertEqual(figure.data[0].name, 'Rows')
            self.assertEqual(list(figure.data[0].y), [10]*10)
        with self.engine([1]*4, [1]*4, [2]*4) as engine:
            frame = engine.double_lift('a', 'b', 'c', buckets=10).buckets
            self.assertEqual(frame['bucket'].to_list(), [6])
            self.assertEqual(frame['row_count'].to_list(), [4])

    def test_exclusions_unknown_exposure_filters_and_empty(self):
        a = [1, None, float('nan'), 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]
        b = [1, 1, 1, float('inf'), 1, 1, 1, 1, 0, -1, 1, 1e-308, 1]
        c = [2, 1, 1, 1, None, 1, 1, 1, 1, 1, -1, 1e308, 1]
        w = [2, 3, 4, 5, 6, None, float('inf'), -1, 2, 2, 2, 2, 0]
        with self.engine(a,b,c,w) as engine:
            result = engine.double_lift('a','b','c',exposure='w')
            d = result.diagnostics
            self.assertEqual(d['total_rows'], 13)
            self.assertEqual(d['eligible_rows'], 1)
            self.assertEqual(d['excluded_rows'], 12)
            self.assertEqual(d['eligible_exposure'], 2)
            self.assertEqual(d['unknown_exposure_rows'], 2)
            self.assertEqual(d['non_positive_exposure_rows'], 2)
            self.assertEqual(d['total_known_exposure'], 27)
            self.assertEqual(d['excluded_known_exposure'], 25)
            self.assertEqual(result.buckets['actual'][0], 1)
            with self.assertRaisesRegex(ValueError, 'scoped'):
                engine.double_lift('a','b','c',filters=(Predicate('a','eq',1,scope='sold'),))
            plot = DoubleLiftPlot('Empty','a','b','c',exposure='w')
            filters = (Predicate('a','in',()),)
            self.assertTrue(plot.data(engine,filters).is_empty())
            self.assertEqual(plot.diagnostics(engine,filters)['eligible_rows'], 0)
            self.assertTrue(all(len(trace.x)==0 for trace in plot.figure(engine,filters).data))
        with self.engine([1], [-1e308], [1e308]) as engine:
            self.assertEqual(engine.double_lift('a','b','c',ranking='difference').diagnostics['excluded_rows'], 1)

    def test_hidden_lift_heatmap_and_scenario_queries_are_suppressed(self):
        with self.engine([1,2], [1,1], [1,2], [1,1]):
            pass
        script=f'''
from dashboard_engine import *
Dashboard('Mixed',Dataset({str(self.path)!r}), (Metric('total','SUM(a)'),), plots=(
 PlotGroup('Analyses', (
 DoubleLiftPlot('Lift','a','b','c',exposure='w'),
 HeatmapPlot('Heat','b','c','total',x_bins=BinSpec(n=2),y_bins=BinSpec(n=2)),
 ScenarioTable('Scenarios','b',1,('total',)),
 )) ,)).render()
'''
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        with patch.object(DuckDBEngine,'double_lift',side_effect=AssertionError('Hidden lift')), \
             patch.object(DuckDBEngine,'heatmap',side_effect=AssertionError('Hidden heat')), \
             patch.object(DuckDBEngine,'scenario_table',side_effect=AssertionError('Hidden scenarios')):
            app.multiselect(key='Mixed:plots').set_value([]).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.get('plotly_chart'))
        self.assertFalse(app.dataframe)


if __name__ == '__main__':
    unittest.main()

import json
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from duckndash import Dashboard, Dataset, DuckDBEngine, PlotGroup, TimeSeriesPlot, XYPlot
from duckndash.reports import snapshot
from test_observed_periods import scans


class PlotGroupTests(unittest.TestCase):
    @staticmethod
    def script(count=5, max_columns=3):
        return f'''
from duckndash import *
plots = tuple(TimeSeriesPlot(f'Plot {{i}}', y='quotes', grain='monthly', x='date') for i in range({count}))
Dashboard('Grid', Dataset('data/quotes.parquet'),
          (Metric('quotes', 'SUM(quotes)'),),
          plots=(PlotGroup('group', plots, max_columns={max_columns}, title='Grouped charts'),)).render()
'''

    @staticmethod
    def titles(app):
        return [json.loads(chart.proto.spec)['layout']['title']['text'] for chart in app.get('plotly_chart')]

    def assert_layout(self, app, rows):
        # All horizontal blocks in this fixture are grid rows, not filter inputs.
        blocks = [block for block in app.get('flex_container')
                  if block.children and all(child.type == 'column' for child in block.children.values())]
        self.assertEqual([len(block.children) for block in blocks], rows)
        for block in blocks:
            widths = [column.proto.weight for column in block.children.values()]
            self.assertAlmostEqual(sum(widths), 1)
            self.assertTrue(all(abs(width - 1 / len(widths)) < 1e-6 for width in widths))

    def test_full_width_last_rows(self):
        for count, max_columns, rows in ((5, 3, [3, 2]), (4, 3, [3, 1]),
                                          (6, 3, [3, 3]), (2, 3, [2]),
                                          (3, 1, [1, 1, 1]), (0, 3, [])):
            with self.subTest(count=count, max_columns=max_columns):
                app = AppTest.from_string(self.script(count, max_columns)).run()
                self.assertFalse(app.exception)
                self.assert_layout(app, rows)
                self.assertEqual(self.titles(app), [f'Plot {i}' for i in range(count)])
                self.assertEqual(len(app.main.subheader), 1 if count else 0)

    def test_selection_repacks_and_preserves_author_order(self):
        app = AppTest.from_string(self.script()).run()
        app.multiselect(key='Grid:plots').set_value(['Plot 4', 'Plot 1', 'Plot 3', 'Plot 0']).run()
        self.assertFalse(app.exception)
        self.assert_layout(app, [3, 1])
        self.assertEqual(self.titles(app), ['Plot 0', 'Plot 1', 'Plot 3', 'Plot 4'])
        app.multiselect(key='Grid:plots').set_value(['Plot 4', 'Plot 1']).run()
        self.assert_layout(app, [2])
        self.assertEqual(self.titles(app), ['Plot 1', 'Plot 4'])
        app.multiselect(key='Grid:plots').set_value(['Plot 4']).run()
        self.assert_layout(app, [1])
        with patch.object(DuckDBEngine, 'query', side_effect=AssertionError('Hidden plot queried')):
            app.multiselect(key='Grid:plots').set_value([]).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.get('plotly_chart'))
        self.assertFalse(app.main.subheader)
        self.assert_layout(app, [])
        app.multiselect(key='Grid:plots').set_value(['Plot 3', 'Plot 0']).run()
        self.assert_layout(app, [2])
        self.assertEqual(self.titles(app), ['Plot 0', 'Plot 3'])

    def test_standalone_and_multiple_groups_keep_order_and_batch_queries(self):
        script = '''
from duckndash import *
Dashboard('Mixed', Dataset('data/quotes.parquet'),
 (Metric('quotes', 'SUM(quotes)'), Metric('income', 'SUM(net_income)')),
 plots=(TimeSeriesPlot('Before', y='quotes', x='date'),
        PlotGroup('first', (TimeSeriesPlot('Inside', y='income', x='date'),)),
        OneWayPlot('Between', x='product', bar='quotes'),
        PlotGroup('last', (XYPlot('Age', x='age', y='quotes'), TimeSeriesPlot('After', y='quotes', x='date'))))).render()
'''
        calls = []
        original = DuckDBEngine._compile
        def compile_query(engine, spec):
            calls.append(spec)
            return original(engine, spec)
        with patch.object(DuckDBEngine, '_compile', compile_query):
            app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertEqual(self.titles(app), ['Before', 'Inside', 'Between', 'Age', 'After'])
        self.assertEqual(len(calls), 2)  # time queries batch across group boundaries
        self.assertEqual(calls[0].metrics, ('quotes', 'income'))
        app.multiselect(key='Mixed:plots').set_value(['After', 'Between', 'Before']).run()
        self.assertEqual(self.titles(app), ['Before', 'Between', 'After'])
        self.assertEqual([h.value for h in app.main.subheader], ['last'])

    def test_selected_charts_export_separately_and_share_one_source_query(self):
        app = AppTest.from_string(self.script())
        app.session_state['Grid:plots'] = ['Plot 4', 'Plot 1']
        seen = []
        reports = []

        def capture(*args, **kwargs):
            report = snapshot(*args, **kwargs)
            reports.append(report)
            return report

        with scans(seen), patch('duckndash.reports.snapshot', side_effect=capture):
            app.run()
            self.assertFalse(app.exception)
            self.addCleanup(app.session_state['dashboard:Grid:engine'][1].close)
            self.assertEqual(self.titles(app), ['Plot 1', 'Plot 4'])
            self.assertEqual(seen, [(1, 0)])
            app.button(key='Grid:generate_report').click().run()
            self.assertFalse(app.exception or app.error)
            self.assertEqual(seen, [(1, 0)])
        self.assertEqual([(s.title, s.kind, s.group) for s in reports[0].sections],
                         [('Plot 1', 'chart', 'Grouped charts'), ('Plot 4', 'chart', 'Grouped charts')])

    def test_hidden_grouped_one_way_is_not_queried_and_widgets_keep_keys(self):
        script = '''
from duckndash import *
others = Control('others', 'checkbox', True)
Dashboard('Widgets', Dataset('data/quotes.parquet'), (Metric('quotes', 'SUM(quotes)'),),
 controls=ControlGroup('display', others),
 plots=(PlotGroup('oneways', (
    OneWayPlot('A', x='product', bar='quotes', display_others=others),
    OneWayPlot('B', x='channel', bar='quotes', display_others=others),
 )) ,)).render()
'''
        app = AppTest.from_string(script).run()
        app.checkbox(key='Widgets:control:display:others').set_value(False)
        app.button(key='FormSubmitter:Widgets:control:display:form-Apply settings').click().run()
        app.multiselect(key='Widgets:plots').set_value(['B']).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.checkbox(key='Widgets:control:display:others').value)
        self.assert_layout(app, [1])
        with patch.object(DuckDBEngine, 'one_way', side_effect=AssertionError('Hidden one-way queried')):
            app.multiselect(key='Widgets:plots').set_value([]).run()
        self.assertFalse(app.exception)

    def test_configuration_and_global_names(self):
        plot = XYPlot('A', x='age', y='quotes')
        for maximum in (0, -1, 2.5, True):
            with self.subTest(maximum=maximum), self.assertRaisesRegex(ValueError, 'positive integer'):
                PlotGroup('group', (plot,), max_columns=maximum)
        for collection in (plot, [plot], (plot,)):
            self.assertEqual(PlotGroup('group', collection).plots, (plot,))
        group = PlotGroup('group', (plot,))
        self.assertEqual(Dashboard('single', Dataset('data/quotes.parquet'), (), plots=group).leaf_plots, (plot,))
        dataset = Dataset('data/quotes.parquet')
        with self.assertRaisesRegex(TypeError, 'nested groups'):
            PlotGroup('outer', (group,))
        with self.assertRaisesRegex(ValueError, 'Duplicate plot names'):
            Dashboard('duplicate', dataset, (), plots=(group, XYPlot('A', x='age', y='quotes')))
        with self.assertRaisesRegex(ValueError, 'Duplicate plot names'):
            Dashboard('duplicate', dataset, (), plots=(group, PlotGroup('other', (plot,))))
        with self.assertRaisesRegex(ValueError, 'Duplicate plot group names'):
            Dashboard('duplicate', dataset, (), plots=(group, PlotGroup('group', ())))
        with self.assertRaisesRegex(ValueError, 'nonempty name'):
            Dashboard('blank', dataset, (), plots=(PlotGroup(' ', ()),))
        dashboard = Dashboard('mutated', dataset, (), plots=(group,))
        group.max_columns = 0
        with self.assertRaisesRegex(ValueError, 'positive integer'):
            dashboard.validate()


if __name__ == '__main__':
    unittest.main()

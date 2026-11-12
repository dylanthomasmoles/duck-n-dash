from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

from dashboard_engine import (
    BinSpec, CalendarWindow, Control, ControlGroup, Dashboard, Dataset, DuckDBEngine,
    Metric, NumericWindow, QuerySpec, RollingMetric, TimeSeriesPlot, XYPlot,
)
from dashboard_engine.models import resolve_controls


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'controls.parquet'
        pl.DataFrame({'day': [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)],
                      'age': [20, 30, 40], 'product': ['A', 'B', 'A'],
                      'quotes': [1, 2, 4]}).write_parquet(self.path)
        self.dataset = Dataset(str(self.path), time_column='day', missing_dates='no_activity')
        self.q = Metric('quotes', 'SUM(quotes)', additive=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_resolution_names_and_groups(self):
        period = Control('period', 'number', 2)
        grain = Control('unit', 'selectbox', 'days', options=('days', 'weeks'))
        definition = RollingMetric(self.q, CalendarWindow(grain=grain, periods=period), name='smooth')
        resolved = resolve_controls(definition, {'period': 3, 'unit': 'weeks'})
        self.assertEqual(resolved.window, CalendarWindow('weeks', 3))
        self.assertIs(definition.window.periods, period)
        self.assertEqual(resolve_controls(NumericWindow(period), {'period': 10}), NumericWindow(10))
        self.assertEqual(resolve_controls(CalendarWindow(grain=grain), {'unit': 'months'}).periods, 3)
        self.assertEqual(resolve_controls(CalendarWindow(periods=7), {}), CalendarWindow(periods=7))
        with self.assertRaisesRegex(ValueError, 'explicit name'):
            RollingMetric(self.q, CalendarWindow(periods=period))
        with self.assertRaisesRegex(ValueError, 'Unregistered control'):
            resolve_controls(definition, {})
        with self.assertRaisesRegex(ValueError, 'positive integer'):
            resolve_controls(definition, {'period': -2, 'unit': 'days'})
        for controls in (period, [period], (period,)):
            group = ControlGroup('window', controls)
            self.assertEqual(group.controls, (period,))
            for groups in (group, [group], (group,)):
                self.assertEqual(Dashboard('Demo', self.dataset, (), controls=groups).controls, (group,))
        with self.assertRaisesRegex(ValueError, 'Duplicate control names'):
            Dashboard('Demo', self.dataset, (), controls=(ControlGroup('one', period), ControlGroup('two', period)))
        with self.assertRaisesRegex(ValueError, 'Duplicate control group'):
            Dashboard('Demo', self.dataset, (), controls=(ControlGroup('one', period), ControlGroup('one', ())))
        with self.assertRaises(TypeError):
            ControlGroup('bad', ['period'])

    def test_metric_update_retains_resources_and_cached_results(self):
        period = Control('period', 'number', 1)
        definition = (self.q, RollingMetric(self.q, CalendarWindow(periods=period), name='smooth'))
        first = resolve_controls(definition, {'period': 1})
        second = resolve_controls(definition, {'period': 2})
        spec = QuerySpec(('smooth',), grain='daily')
        with DuckDBEngine(self.dataset, first) as engine:
            connection = engine._connection
            options = engine.filter_options('product')
            edges = engine.bin_edges('age', BinSpec())
            original = engine.query(spec)
            self.assertEqual(original['smooth'].to_list(), [1, 2, 4])
            engine.set_metrics(second)
            self.assertIs(engine._connection, connection)
            self.assertEqual(engine.query(spec)['smooth'].to_list(), [1, 3, 6])
            self.assertIn('2-day', engine.metrics['smooth'].label)
            with patch.object(engine, '_column', side_effect=AssertionError('Metadata cache missed')):
                self.assertEqual(engine.filter_options('product'), options)
                self.assertEqual(engine.bin_edges('age', BinSpec()), edges)
            engine.set_metrics(first)
            registry = engine.metrics
            engine.set_metrics(first)
            self.assertIs(engine.metrics, registry)
            with patch.object(engine, '_compile', side_effect=AssertionError('Cache missed')):
                self.assertTrue(engine.query(spec).equals(original))
            with self.assertRaisesRegex(ValueError, 'Unknown rolling source'):
                engine.set_metrics((RollingMetric('missing'),))
            self.assertIs(engine.metrics, registry)

    def test_one_way_cache_uses_metric_definitions(self):
        one = (Metric('total', 'SUM(quotes)'),)
        two = (Metric('total', 'SUM(quotes) * 2'),)
        with DuckDBEngine(self.dataset, one) as engine:
            first = engine.one_way('product', 'total')
            engine.set_metrics(two)
            second = engine.one_way('product', 'total')
            self.assertEqual(second['total'].to_list(), [v * 2 for v in first['total']])
            engine.set_metrics(one)
            with patch.object(engine, '_metric', side_effect=AssertionError('Cache missed')):
                self.assertTrue(engine.one_way('product', 'total').equals(first))

    def test_distinct_plots_and_numeric_window(self):
        with self.assertRaises(TypeError):
            XYPlot('Missing x', y='quotes')
        with self.assertRaises(TypeError):
            XYPlot('Calendar setting', x='age', y='quotes', grain='daily')
        with self.assertRaises(TypeError):
            TimeSeriesPlot('Old controls', y='quotes', controls=True)
        with self.assertRaisesRegex(ValueError, 'calendar grain'):
            TimeSeriesPlot('Overall', y='quotes', grain='overall')
        with DuckDBEngine(self.dataset, (self.q, RollingMetric(self.q, NumericWindow(10), name='smooth'))) as engine:
            figure = XYPlot('Numeric', x='age', y=('quotes', 'smooth')).figure(engine)
            self.assertEqual(list(figure.data[1].y), [1, 3, 6])
        self.assertEqual(TimeSeriesPlot('Daily', y='quotes').query.grain, 'daily')

    def script(self):
        return f'''
from dashboard_engine import *
period = Control('period', 'number', 1)
grain = Control('grain', 'selectbox', 'daily', options=('daily', 'weekly', 'monthly'))
q = Metric('quotes', 'SUM(quotes)', additive=True)
Dashboard('Controls', Dataset({str(self.path)!r}, time_column='day', missing_dates='no_activity'),
    (q, RollingMetric(q, CalendarWindow(periods=period), name='smooth')),
    controls=(ControlGroup('window', period), ControlGroup('display', grain)),
    filters=FilterGroup('products', Filter('product')),
    plots=(TimeSeriesPlot('Trend', y=('quotes', 'smooth'), grain=grain),)).render()
'''

    @staticmethod
    def apply(app, group):
        return app.button(key=f'FormSubmitter:Controls:control:{group}:form-Apply settings').click().run()

    @staticmethod
    def engine(app):
        return app.session_state['dashboard:Controls:engine'][1]

    def test_groups_drafts_filters_sessions_and_engine_lifetime(self):
        app = AppTest.from_string(self.script()).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.expander[0].proto.expanded)
        engine = self.engine(app)
        connection = engine._connection
        app.number_input[0].set_value(2)
        app.selectbox[0].set_value('weekly')
        # A rerun from outside the form must not apply either draft.
        with patch.object(engine, '_compile', side_effect=AssertionError('Draft executed')):
            app.run()
        self.assertFalse(app.exception)
        self.assertEqual(engine.metrics['smooth'].window.periods, 1)
        # AppTest drops unsubmitted form drafts on run; re-enter before submit.
        app.number_input[0].set_value(2)
        app.selectbox[0].set_value('weekly')
        self.apply(app, 'window')
        self.assertFalse(app.exception)
        self.assertIs(self.engine(app), engine)
        self.assertIs(engine._connection, connection)
        self.assertEqual(engine.metrics['smooth'].window.periods, 2)
        self.assertEqual(app.session_state['Controls:control:display:applied']['grain'], 'daily')
        app.selectbox[0].set_value('weekly')
        self.apply(app, 'display')
        self.assertEqual(app.session_state['Controls:control:display:applied']['grain'], 'weekly')
        self.assertEqual(engine.metrics['smooth'].window.periods, 2)
        # Filter Apply and Clear do not change analysis settings.
        app.multiselect[0].set_value(['A'])
        app.button(key='FormSubmitter:Controls:filter:products:form-Apply filters').click().run()
        app.button(key='FormSubmitter:Controls:filter:products:form-Clear filters').click().run()
        self.assertEqual(app.session_state['Controls:control:window:applied']['period'], 2)
        other = AppTest.from_string(self.script()).run()
        self.assertFalse(other.exception)
        self.assertIsNot(self.engine(other), engine)
        self.assertEqual(self.engine(other).metrics['smooth'].window.periods, 1)
        self.assertEqual(app.number_input[0].value, 2)
        self.assertFalse(app.exception)

    def test_failed_apply_can_be_corrected_without_recreating_engine(self):
        # Match the demo's error boundary while leaving the settings form visible.
        script = self.script().replace("Dashboard('Controls'", "dashboard = Dashboard('Controls'").replace(
            ")).render()", "))\ntry:\n    dashboard.render()\nexcept ValueError as error:\n    import streamlit as st\n    st.error(str(error))")
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        engine = self.engine(app)
        app.number_input[0].set_value(0)
        self.apply(app, 'window')
        self.assertFalse(app.exception)
        self.assertTrue(app.error)
        self.assertEqual(app.session_state['Controls:control:window:applied']['period'], 0)
        app.number_input[0].set_value(3)
        self.apply(app, 'window')
        self.assertFalse(app.error)
        self.assertIs(self.engine(app), engine)
        self.assertEqual(engine.metrics['smooth'].window.periods, 3)

    def test_all_widget_types(self):
        app = AppTest.from_string('''
from dashboard_engine import Control, ControlGroup
ControlGroup('inputs', (
    Control('choice', 'selectbox', 'A', options=('A', 'B')),
    Control('many', 'multiselect', ('A',), options=('A', 'B')),
    Control('number', 'number', 7),
    Control('text', 'text', 'hello'),
    Control('flag', 'checkbox', True),
)).render(key='inputs')
''').run()
        self.assertFalse(app.exception)
        app.text_input[0].set_value('changed')
        app.checkbox[0].set_value(False)
        app.multiselect[0].set_value(['B'])
        app.button[0].click().run()
        self.assertEqual(app.session_state['inputs:applied'],
                         {'choice': 'A', 'many': ['B'], 'number': 7, 'text': 'changed', 'flag': False})

    def test_engine_replaced_for_dataset_or_options_changes(self):
        script = f'''
import streamlit as st
from dashboard_engine import *
options = {{'threads': 1}} if st.session_state.get('changed_options') else {{}}
preparation = 'SELECT *, 1 AS extra FROM source' if st.session_state.get('changed_dataset') else 'SELECT * FROM source'
Dashboard('Lifetime', Dataset({str(self.path)!r}, preparation_sql=preparation), (), engine_options=options).render()
'''
        app = AppTest.from_string(script).run()
        for change in ('changed_options', 'changed_dataset'):
            previous = app.session_state['dashboard:Lifetime:engine'][1]
            app.session_state[change] = True
            with patch.object(previous, 'close', wraps=previous.close) as close:
                app.run()
                close.assert_called_once()
            self.assertFalse(app.exception)
            self.assertIsNot(app.session_state['dashboard:Lifetime:engine'][1], previous)


if __name__ == '__main__':
    unittest.main()

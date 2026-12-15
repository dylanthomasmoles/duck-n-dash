from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

from duckndash import (
    BinSpec, CalendarWindow, Dashboard, Dataset, DuckDBEngine,
    Metric, NumericWindow, QuerySpec, RollingMetric, TimeSeriesPlot, XYPlot,
)


class NativeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'controls.parquet'
        pl.DataFrame({'day': [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 3)],
                      'age': [20, 30, 40], 'product': ['A', 'B', 'A'],
                      'quotes': [1, 2, 4]}).write_parquet(self.path)
        self.dataset = Dataset(str(self.path))
        self.q = Metric('quotes', 'SUM(quotes)', null_value=0)

    def tearDown(self):
        self.temp.cleanup()

    def test_metric_update_retains_resources_and_cached_results(self):
        first, second = ((self.q, RollingMetric(self.q, CalendarWindow(periods=period), name='smooth'))
                         for period in (1, 2))
        spec = QuerySpec(('smooth',), grain='daily', x='day')
        with DuckDBEngine(self.dataset, first) as engine:
            connection = engine._connection
            options = engine.filter_options('product')
            edges = engine.bin_edges('age', BinSpec())
            original = engine.query(spec)
            self.assertEqual(original['smooth'].to_list(), [1, 2, 4])
            engine.set_metrics(second)
            self.assertIs(engine._connection, connection)
            self.assertEqual(engine.query(spec)['smooth'].to_list(), [1, 1.5, 3])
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
            TimeSeriesPlot('Old controls', y='quotes', controls=True, x='day')
        with self.assertRaisesRegex(ValueError, 'calendar grain'):
            TimeSeriesPlot('Overall', y='quotes', grain='overall', x='day')
        with DuckDBEngine(self.dataset, (self.q, RollingMetric(self.q, NumericWindow(10), name='smooth'))) as engine:
            figure = XYPlot('Numeric', x='age', y=('quotes', 'smooth')).figure(engine)
            self.assertEqual(list(figure.data[1].y), [1, 1.5, 3])
        self.assertEqual(TimeSeriesPlot('Daily', y='quotes', x='day').query.grain, 'daily')

    def script(self):
        return f'''
import streamlit as st
from duckndash import *
with st.form('window'):
    period = st.number_input('Rolling days', value=1, min_value=1)
    st.form_submit_button('Apply settings')
q = Metric('quotes', 'SUM(quotes)', null_value=0)
def trend():
    with st.form('display'):
        grain = st.selectbox('Period', ('daily', 'weekly', 'monthly'), key='grain')
        st.form_submit_button('Apply settings')
    return TimeSeriesPlot('Trend', y=('quotes', 'smooth'), grain=grain, x='day')
Dashboard('Controls', Dataset({str(self.path)!r}),
    (q, RollingMetric(q, CalendarWindow(periods=period), name='smooth')),
    filters=FilterGroup('products', Filter('product')),
    layout=(trend,),
    report_settings=lambda: {{'Rolling days': period, 'Period': st.session_state.grain}}).render()
'''

    @staticmethod
    def apply(app, group):
        return app.button(key=f'FormSubmitter:{group}-Apply settings').click().run()

    @staticmethod
    def engine(app):
        return app.session_state['dashboard:Controls:engine'][1]

    def test_groups_drafts_filters_sessions_and_engine_lifetime(self):
        app = AppTest.from_string(self.script()).run()
        self.assertFalse(app.exception)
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
        self.assertEqual(app.selectbox(key='grain').value, 'daily')
        app.selectbox[0].set_value('weekly')
        self.apply(app, 'display')
        self.assertEqual(app.selectbox(key='grain').value, 'weekly')
        self.assertEqual(engine.metrics['smooth'].window.periods, 2)
        # Filter Apply and Clear do not change analysis settings.
        app.multiselect[0].set_value(['A'])
        app.button(key='FormSubmitter:Controls:filter:products:form-Apply filters').click().run()
        app.button(key='FormSubmitter:Controls:filter:products:form-Reset filters').click().run()
        self.assertEqual(app.number_input[0].value, 2)
        other = AppTest.from_string(self.script()).run()
        self.assertFalse(other.exception)
        self.assertIsNot(self.engine(other), engine)
        self.assertEqual(self.engine(other).metrics['smooth'].window.periods, 1)
        self.assertEqual(app.number_input[0].value, 2)
        self.assertFalse(app.exception)

    def test_window_change_return_and_export_reuse(self):
        app = AppTest.from_string(self.script()).run()
        self.assertFalse(app.exception)
        engine = self.engine(app)
        self.addCleanup(engine.close)
        app.number_input[0].set_value(2)
        self.apply(app, 'window')
        self.assertFalse(app.exception)
        app.number_input[0].set_value(1)
        with patch.object(engine, '_compile', side_effect=AssertionError('Cached window recompiled')):
            self.apply(app, 'window')
            app.button(key='Controls:generate_report').click().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)
        self.assertIn(b'Rolling days: 1; Period: daily', app.session_state['dashboard:Controls:engine:report'][1])

    def test_engine_replaced_for_dataset_or_options_changes(self):
        script = f'''
import streamlit as st
from duckndash import *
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

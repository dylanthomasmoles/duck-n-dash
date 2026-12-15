import re
from contextlib import contextmanager
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from test_observed_periods import scans


class DashboardControlsFollowupTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'quotes.parquet'
        pl.DataFrame({
            'day': [date(2026, 1, 5), date(2026, 1, 6)] * 2,
            'cover': [7, 7, 10, 10], 'quotes': [1, 2, 4, 8],
        }).write_parquet(self.path)

    def script(self, widget='selectbox', *, first_grain='daily', show_first=True):
        default = 7 if widget == 'selectbox' else (7,)
        return f"""
import duckndash as d
import streamlit as st

def plot(name, grain='daily'):
    return d.TimeSeriesPlot(name, 'day', 'quotes', grain=grain)

def inline():
    st.session_state.calls = st.session_state.get('calls', 0) + 1
    with st.form('inline'):
        grain = st.selectbox('Period', ('daily', 'weekly'), key='grain')
        st.form_submit_button('Apply settings')
    return d.PlotGroup('Trends', [plot(name, grain) for name in ('Second', 'Third')])

def conditional():
    return plot('First', {first_grain!r}) if st.toggle('Show first', value={show_first!r}, key='show') else None

def excluded():
    st.session_state.exclusion_calls = st.session_state.get('exclusion_calls', 0) + 1
    return (name for name in (() if st.session_state.include else ('First',)))

dash = d.Dashboard('Controls', d.Dataset({str(self.path)!r}), (d.Metric('quotes', 'SUM(quotes)'),),
    filters=d.FilterGroup('Cover', d.Filter('cover', widget={widget!r}, default={default!r},
                          options=(7, 10), required={widget == 'selectbox'},
                          format_func=lambda amount: f'£{{amount}}k')),
    layout=(d.Row(lambda: st.toggle('Include first in report', value=True, key='include'), conditional), inline),
    report_exclude=excluded,
    report_settings={{'Inline / Period': lambda: st.session_state.grain, 'Central / Period': lambda: st.session_state.get('report_period', 'daily')}})
dash.render()
"""

    def run_dashboard(self, script):
        return AppTest.from_string(script).run()

    def chart(self, app):
        self.assertFalse(app.exception)
        return json.loads(app.get('plotly_chart')[0].proto.spec)

    def submit(self, app, group, label):
        return app.button(key=f'FormSubmitter:Controls:{group}:form-{label}').click().run()

    def test_formatted_selectbox_and_multiselect_query_raw_values_and_reuse_cache(self):
        for widget in ('selectbox', 'multiselect'):
            with self.subTest(widget=widget):
                seen = []
                with scans(seen):
                    app = self.run_dashboard(self.script(widget))
                    self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
                    choices = getattr(app, widget)(key='Controls:filter:Cover:0')
                    self.assertEqual(choices.options, ['£7k', '£10k'])
                    self.assertEqual(self.chart(app)['data'][0]['y'], [1.0, 2.0])
                    self.assertEqual(seen, [(1, 0)])
                    choices.set_value(10 if widget == 'selectbox' else [10])
                    self.submit(app, 'filter:Cover', 'Apply filters')
                    self.assertEqual(self.chart(app)['data'][0]['y'], [4.0, 8.0])
                    applied = app.session_state['Controls:filter:Cover:applied'][0]
                    self.assertEqual(applied.value, 10 if widget == 'selectbox' else (10,))
                    self.assertEqual(seen, [(1, 0), (1, 0)])
                    self.submit(app, 'filter:Cover', 'Reset filters')
                    self.assertEqual(self.chart(app)['data'][0]['y'], [1.0, 2.0])
                    choices = getattr(app, widget)(key='Controls:filter:Cover:0')
                    self.assertEqual(choices.value, 7 if widget == 'selectbox' else [7])
                    self.assertEqual(seen, [(1, 0), (1, 0)])

    def test_duplicate_formatted_labels_are_rejected_for_both_widgets(self):
        for widget in ('selectbox', 'multiselect'):
            for source_options in (False, True):
                with self.subTest(widget=widget, source_options=source_options):
                    script = self.script(widget).replace("f'£{amount}k'", "'Cover band'")
                    if source_options:
                        script = script.replace('options=(7, 10), ', '')
                    app = self.run_dashboard(script)
                    self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
                    self.assertEqual(len(app.exception), 1)
                    self.assertRegex(app.exception[0].value,
                                     r"Filter .*cover.*duplicate formatted label 'Cover band' for values 7 and 10")
                    self.assertFalse(app.get('plotly_chart'))

    def test_layout_slots_shared_queries_and_export(self):
        seen = []
        with scans(seen):
            app = self.run_dashboard(self.script())
            self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
            self.assertEqual([element.type for element in app.main
                              if element.type in ('toggle', 'selectbox', 'plotly_chart')],
                             ['toggle', 'toggle', 'plotly_chart', 'selectbox', 'plotly_chart', 'plotly_chart'])
            self.assertEqual(app.session_state.calls, 1)
            self.assertEqual(seen, [(1, 0)])
            self.assertEqual(app.multiselect(key='Controls:plots').options, ['First', 'Second', 'Third'])

            app.selectbox(key='grain').select('weekly')
            app.button(key='FormSubmitter:inline-Apply settings').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(json.loads(app.get('plotly_chart')[1].proto.spec)['data'][0]['y'], [3.0])
            self.assertEqual(seen, [(1, 0), (1, 0)])

            app.selectbox(key='grain').select('daily')
            app.button(key='FormSubmitter:inline-Apply settings').click().run()
            self.assertEqual(seen, [(1, 0), (1, 0)])
            before = app.session_state.calls
            app.button(key='Controls:generate_report').click().run()
            self.assertEqual(app.session_state.calls, before + 1)
            self.assertEqual(app.session_state.exclusion_calls, before + 1)
            self.assertFalse(app.error)
            _, html = app.session_state['dashboard:Controls:engine:report']
            self.assertIn(b'Inline / Period: daily; Central / Period: daily', html)
            self.assertTrue(b'<h3>First</h3>' in html)
            specs = re.findall(rb'<script type="application/json" id="data-\d+">(.*?)</script>', html)
            for spec, chart in zip(specs, app.get('plotly_chart'), strict=True):
                exported, dashboard = json.loads(spec), json.loads(chart.proto.spec)
                # Offline HTML embeds real theme colors, while Streamlit sends color tokens.
                for figure in (exported, dashboard):
                    figure['layout'].pop('template')
                    for trace in figure['data']:
                        trace['line'].pop('color')
                self.assertEqual(exported, dashboard)
            self.assertEqual(seen, [(1, 0), (1, 0)])

            app.session_state.report_period = 'weekly'
            app.run()
            self.assertFalse(app.get('download_button'))
            app.button(key='Controls:generate_report').click().run()
            self.assertIn(b'Central / Period: weekly', app.session_state['dashboard:Controls:engine:report'][1])

            app.toggle(key='include').set_value(False).run()
            self.assertFalse(app.get('download_button'))
            self.assertEqual(len(app.get('plotly_chart')), 3)
            app.button(key='Controls:generate_report').click().run()
            _, html = app.session_state['dashboard:Controls:engine:report']
            self.assertTrue(b'<h3>First</h3>' not in html)
            self.assertEqual(seen, [(1, 0), (1, 0)])

    def test_static_report_exclusion_generator_survives_reruns(self):
        script = self.script().replace(
            "excluded,",
            "(name for name in ('First',)),",
        ).replace("dash.render()", """
if 'saved_dashboard' not in st.session_state:
    st.session_state.saved_dashboard = dash
st.session_state.saved_dashboard.render()
""")
        app = self.run_dashboard(script)
        self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
        app.run()
        app.button(key='Controls:generate_report').click().run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)
        self.assertEqual(len(app.get('plotly_chart')), 3)
        html = app.session_state['dashboard:Controls:engine:report'][1]
        self.assertTrue(b'<h3>First</h3>' not in html)
        self.assertTrue(b'<h3>Second</h3>' in html)

    def test_conditional_display_restores_previous_selector_choice(self):
        script = self.script(first_grain='weekly', show_first=False)
        seen = []
        with scans(seen):
            app = self.run_dashboard(script)
            self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
            self.assertEqual(len(app.get('plotly_chart')), 2)
            self.assertEqual(app.multiselect(key='Controls:plots').options, ['Second', 'Third'])
            self.assertEqual(seen, [(1, 0)])  # Only the daily panels requested work.
            app.toggle(key='show').set_value(True).run()
            self.assertEqual(len(app.get('plotly_chart')), 3)
            self.assertEqual(seen, [(1, 0), (1, 0)])  # First weekly request.
            app.toggle(key='show').set_value(False).run()
            app.toggle(key='show').set_value(True).run()
            self.assertEqual(len(app.get('plotly_chart')), 3)
            app.multiselect(key='Controls:plots').set_value(['Second', 'Third']).run()
            app.toggle(key='show').set_value(False).run()
            app.toggle(key='show').set_value(True).run()
            self.assertEqual(app.multiselect(key='Controls:plots').value, ['Second', 'Third'])
            self.assertEqual(len(app.get('plotly_chart')), 2)
            self.assertEqual(seen, [(1, 0), (1, 0)])
            self.assertFalse(app.exception)

    def test_invalid_formatters(self):
        with self.assertRaisesRegex(TypeError, 'must be callable'):
            d.Filter('cover', format_func='bad')
        with self.assertRaisesRegex(ValueError, 'selectbox or multiselect'):
            d.Filter('cover', widget='slider', format_func=str)

    def test_spinner_action_and_lifecycle(self):
        events = []

        @contextmanager
        def spinner(text):
            events.append(('start', text))
            try:
                yield
            finally:
                events.append(('end', text))

        with patch('streamlit.spinner', spinner):
            app = self.run_dashboard(self.script())
            self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
            def check(text):
                self.assertEqual(events, [('start', text), ('end', text)])
                events.clear()
                self.assertFalse(app.exception)

            check('Getting our ducks in a row…')
            app.button(key='Controls:refresh').click().run()
            check('Getting our ducks in a row…')
            for label in ('Apply filters', 'Reset filters'):
                self.submit(app, 'filter:Cover', label)
                check('Birds of a feather filter together…')
            app.button(key='FormSubmitter:inline-Apply settings').click().run()
            check('Counting ducks. Some keep moving…')
            app.button(key='Controls:generate_report').click().run()
            check('Generating report…')

            from streamlit import stop

            def record_stop():
                events.append(('stop', None))
                stop()

            script = self.script().replace('default=7,', 'default=None,').replace('options=(7, 10), ', '')
            with patch('streamlit.stop', record_stop):
                invalid = self.run_dashboard(script)
            self.addCleanup(invalid.session_state['dashboard:Controls:engine'][1].close)
            self.assertFalse(invalid.exception)
            self.assertIn('required filter', invalid.error[0].value)
            self.assertEqual(events, [('start', 'Getting our ducks in a row…'),
                                      ('end', 'Getting our ducks in a row…'), ('stop', None)])

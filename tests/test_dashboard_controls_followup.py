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

    def script(self, widget='selectbox'):
        default = 7 if widget == 'selectbox' else (7,)
        return f"""
import duckndash as d
grain = d.Control('grain', 'selectbox', 'daily', options=('daily', 'weekly'), label='Period')
details = d.Control('points', 'checkbox', False)
plots = [d.TimeSeriesPlot(name, 'day', 'quotes', grain=grain, point_labels=details)
         for name in ('First', 'Second', 'Third')]
dash = d.Dashboard('Controls', d.Dataset({str(self.path)!r}), (d.Metric('quotes', 'SUM(quotes)'),),
    controls=d.ControlGroup('Central', details),
    filters=d.FilterGroup('Cover', d.Filter('cover', widget={widget!r}, default={default!r},
                          options=(7, 10), required={widget == 'selectbox'},
                          format_func=lambda amount: f'£{{amount}}k')),
    layout=(plots[0], d.ControlGroup('Inline', grain), d.PlotGroup('Trends', plots[1:])))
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

    def test_inline_layout_applies_once_and_exports_applied_setting(self):
        seen = []
        with scans(seen):
            app = self.run_dashboard(self.script())
            self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
            self.assertEqual([element.type for element in app.main
                              if element.type in ('selectbox', 'plotly_chart')],
                             ['plotly_chart', 'selectbox', 'plotly_chart', 'plotly_chart'])
            self.assertEqual(app.sidebar.multiselect(key='Controls:plots').options,
                             ['First', 'Second', 'Third'])
            grain = 'Controls:control:Inline:grain'
            app.selectbox(key=grain).select('weekly').run()
            self.assertEqual(app.session_state['Controls:control:Inline:applied'], {'grain': 'daily'})
            self.assertEqual(self.chart(app)['data'][0]['y'], [1.0, 2.0])
            self.assertEqual(seen, [(1, 0)])
            app.selectbox(key=grain).select('weekly')
            app.checkbox(key='Controls:control:Central:points').set_value(True)
            self.submit(app, 'control:Inline', 'Apply settings')
            self.assertEqual(self.chart(app)['data'][0]['y'], [3.0])
            self.assertEqual(app.session_state['Controls:control:Central:applied'], {'points': False})
            self.assertEqual(seen, [(1, 0), (1, 0)])
            app.checkbox(key='Controls:control:Central:points').set_value(True)
            self.submit(app, 'control:Central', 'Apply settings')
            self.assertEqual(app.session_state['Controls:control:Inline:applied'], {'grain': 'weekly'})
            app.button(key='Controls:generate_report').click().run()
            self.assertFalse(app.error)
            _, html = app.session_state['dashboard:Controls:engine:report']
            self.assertIn(b'Period: weekly', html)
            self.assertIn(b'points: True', html)
            self.assertIn(b'Cover: eq 7', html)
            self.assertEqual(seen, [(1, 0), (1, 0)])
            app.selectbox(key=grain).select('daily')
            self.submit(app, 'control:Inline', 'Apply settings')
            self.assertEqual(self.chart(app)['data'][0]['y'], [1.0, 2.0])
            self.assertFalse(app.get('download_button'))
            self.assertEqual(seen, [(1, 0), (1, 0)])

    def test_invalid_formatters_and_duplicate_inline_controls(self):
        with self.assertRaisesRegex(TypeError, 'must be callable'):
            d.Filter('cover', format_func='bad')
        with self.assertRaisesRegex(ValueError, 'selectbox or multiselect'):
            d.Filter('cover', widget='slider', format_func=str)
        grain = d.Control('grain', 'selectbox', 'daily', options=('daily', 'weekly'))
        group = d.ControlGroup('Settings', grain)
        with self.assertRaisesRegex(ValueError, 'Duplicate control group'):
            d.Dashboard('Example', d.Dataset('unused'), (), controls=group, layout=(group,))
        with self.assertRaisesRegex(ValueError, 'Duplicate control names'):
            d.Dashboard('Example', d.Dataset('unused'), (), controls=group,
                        layout=(d.ControlGroup('Inline', grain),))

    def test_export_preserves_repeated_control_labels_across_placements(self):
        script = self.script().replace(
            "plots = [", "central_grain = d.Control('central_grain', 'selectbox', 'daily', "
            "options=('daily', 'weekly'), label='Period')\nplots = ["
        ).replace("d.ControlGroup('Central', details)", "d.ControlGroup('Central', (details, central_grain))")
        app = self.run_dashboard(script)
        self.addCleanup(app.session_state['dashboard:Controls:engine'][1].close)
        app.selectbox(key='Controls:control:Inline:grain').select('weekly')
        self.submit(app, 'control:Inline', 'Apply settings')
        self.assertEqual(self.chart(app)['data'][0]['y'], [3.0])
        app.button(key='Controls:generate_report').click().run()
        self.assertFalse(app.error)
        _, html = app.session_state['dashboard:Controls:engine:report']
        self.assertIn(b'Analysis settings: points: False; Central / Period: daily; Inline / Period: weekly', html)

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
            self.submit(app, 'control:Inline', 'Apply settings')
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

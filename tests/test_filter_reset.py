"""Reset and required filters through the Streamlit dashboard."""
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

from duckndash import DuckDBEngine, Filter


class FilterResetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'filters.parquet'
        self.facts = pl.DataFrame({
            'choice': ['A', 'B', 'A'], 'kind': ['x', 'x', 'y'], 'flag': [True, False, True],
            'value': [1, 2, 3], 'day': [date(2026, 1, d) for d in (1, 2, 3)],
            'moment': [datetime(2026, 1, d, 10) for d in (1, 2, 3)],
        })
        self.facts.write_parquet(self.path)

    def test_required_choices_apply_reset_and_keep_other_group(self):
        for immediate in (False, True):
            with self.subTest(immediate=immediate):
                script = f"""
from datetime import date, datetime
import duckndash as d
group = d.FilterGroup('default', (
    d.Filter('choice', 'selectbox', default='A', options=('A','B'), required=True, scope='picked'),
    d.Filter('kind', default=('x',)),
    d.Filter('flag', 'boolean', default=True),
    d.Filter('day', 'date_range', default=(date(2026,1,1), date(2026,1,2))),
    d.Filter('moment', 'datetime_range', default=(datetime(2026,1,1,10), None)),
    d.Filter('value', 'numeric_range', default=(None,2)),
), apply_button={not immediate})
other = d.FilterGroup('other', d.Filter('choice', 'selectbox'), apply_button=False)
d.Dashboard('Reset', d.Dataset({str(self.path)!r}),
    (d.Metric('count', 'COUNT(*)', scope='picked'),), filters=(group, other),
    plots=(d.KPICard('Count', 'count'),)).render()
"""
                app = AppTest.from_string(script).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.metric[0].value, '1')
                state = app.session_state['Reset:filter:default:applied']
                app.selectbox(key='Reset:filter:other:0').set_value('B').run()
                app.selectbox(key='Reset:filter:default:0').set_value('B')
                app.selectbox(key='Reset:filter:default:2').set_value(False)
                app.multiselect(key='Reset:filter:default:1').set_value(['y'])
                app.date_input[0].set_value((date(2026, 1, 2), date(2026, 1, 3)))
                app.text_input(key='Reset:filter:default:4:min').set_value('2026-01-02 10:00:00')
                app.text_input(key='Reset:filter:default:5:max').set_value('3')
                if immediate:
                    app.run()
                    reset = 'Reset:filter:default:reset'
                else:
                    app.button(key='FormSubmitter:Reset:filter:default:form-Apply filters').click().run()
                    reset = 'FormSubmitter:Reset:filter:default:form-Reset filters'
                self.assertFalse(app.exception)
                self.assertNotEqual(app.session_state['Reset:filter:default:applied'], state)
                app.button(key=reset).click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state['Reset:filter:default:applied'], state)
                self.assertEqual(app.selectbox(key='Reset:filter:default:0').value, 'A')
                self.assertEqual(app.multiselect(key='Reset:filter:default:1').value, ['x'])
                self.assertEqual(app.selectbox(key='Reset:filter:default:2').value, True)
                self.assertEqual(app.date_input[0].value, (date(2026, 1, 1), date(2026, 1, 2)))
                self.assertEqual([t.value for t in app.text_input], ['2026-01-01 10:00:00', '', '', '2'])
                self.assertEqual(app.selectbox(key='Reset:filter:other:0').value, 'B')
                self.assertEqual(app.metric[0].value, '0')
                app.selectbox(key='Reset:filter:other:0').set_value(None).run()
                self.assertEqual(app.metric[0].value, '1')
                app.session_state['dashboard:Reset:engine'][1].close()

    def test_single_required_choice_cannot_be_applied_as_unrestricted(self):
        code = f"""
import duckndash as d
d.Dashboard('Single choice', d.Dataset({str(self.path)!r}), (d.Metric('count','COUNT(*)'),),
    filters=d.FilterGroup('choice', d.Filter('choice','selectbox', default='A', options=('A',), required=True),
                          apply_button=False),
    plots=(d.KPICard('Count','count'),)).render()
"""
        app = AppTest.from_string(code).run()
        self.assertEqual(app.metric[0].value, '2')
        app.selectbox[0].set_value(None).run()
        self.assertEqual(app.metric[0].value, '2')
        app.button(key='Single choice:filter:choice:reset').click().run()
        self.assertEqual(app.selectbox[0].value, 'A')
        self.assertEqual(app.metric[0].value, '2')
        app.session_state['dashboard:Single choice:engine'][1].close()

    def test_required_source_choice_missing_and_recovery(self):
        for options, default in ((('A',), None), (('A',), 'B'), ((), 'A')):
            with self.assertRaisesRegex(ValueError, 'needs a default'):
                Filter('choice', 'selectbox', default=default, options=options, required=True)

        script = f"""
import duckndash as d
d.Dashboard('Required', d.Dataset({str(self.path)!r}), (d.Metric('count','COUNT(*)'),),
    filters=d.FilterGroup('choice', d.Filter('choice','selectbox', default='absent', required=True)),
    plots=(d.KPICard('Count','count'),)).render()
"""
        with patch.object(DuckDBEngine, 'query', side_effect=AssertionError('Required filter was bypassed')):
            app = AppTest.from_string(script).run()
            self.assertFalse(app.exception)
            self.assertIn('required filter', app.error[0].value)
            self.assertFalse(app.metric)
        app.selectbox[0].set_value('A')
        app.button(key='FormSubmitter:Required:filter:choice:form-Apply filters').click().run()
        self.assertEqual(app.metric[0].value, '2')
        app.selectbox[0].set_value(None)
        app.button(key='FormSubmitter:Required:filter:choice:form-Apply filters').click().run()
        self.assertEqual(app.metric[0].value, '2')
        app.button(key='FormSubmitter:Required:filter:choice:form-Reset filters').click().run()
        self.assertEqual(app.selectbox[0].value, 'A')
        self.facts.clear().write_parquet(self.path)
        with patch.object(DuckDBEngine, 'query', side_effect=AssertionError('Required filter was bypassed')):
            app.button(key='Required:refresh').click().run()
            self.assertFalse(app.exception)
            self.assertIn('no available choices', app.error[0].value)
        app.session_state['dashboard:Required:engine'][1].close()

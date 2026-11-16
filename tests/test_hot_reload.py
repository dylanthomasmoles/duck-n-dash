"""Source reloads must not mix retained engines with new model classes."""
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path


class HotReloadTests(unittest.TestCase):
    def test_module_reload_replaces_engine_and_preserves_applied_filters(self):
        # Isolate sys.modules changes from the rest of the test suite.
        result = subprocess.run(
            [sys.executable, '-c', textwrap.dedent('''
                import sys
                import tempfile
                from datetime import date
                from pathlib import Path
                import polars as pl
                from streamlit.testing.v1 import AppTest

                with tempfile.TemporaryDirectory() as directory:
                    source = Path(directory) / 'facts.parquet'
                    script = Path(directory) / 'app.py'
                    pl.DataFrame({
                        'day': [date(2026, 1, 1)] * 4,
                        'product': ['A', 'A', 'B', 'B'],
                        'sold': [1, 0, 1, 1],
                    }).write_parquet(source)
                    code = f"""
                import duckndash as d
                d.run(lambda: d.Dashboard(
                    'Reload', d.Dataset({str(source)!r}, time_column='day', missing_dates='no_activity'),
                    (d.Metric('sales', 'SUM(sold)'), d.Metric('quotes', 'COUNT(*)'),
                     d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)', format='.1%'),
                     d.RollingMetric('conversion', d.CalendarWindow(), name='smooth')),
                    filters=d.FilterGroup('products', d.Filter('product')),
                    plots=(d.KPICard('Conversion', 'conversion'),
                           d.TimeSeriesPlot('Rolling', y='smooth', average_lines='overall',
                               annotations=d.DateAnnotation('2026-01-01', 'Before edit'))),
                ))
                """
                    script.write_text(code)
                    app = AppTest.from_file(str(script)).run(timeout=30)
                    assert not app.exception and not app.error
                    app.multiselect[0].set_value(['A'])
                    app.button(key='FormSubmitter:Reload:filter:products:form-Apply filters').click().run()
                    assert not app.exception and not app.error
                    assert app.metric[0].value == '50.0%'
                    key = 'dashboard:Reload:engine'
                    original = app.session_state[key][1]
                    app.run()
                    assert app.session_state[key][1] is original

                    # Model Streamlit reimporting source modules after a save,
                    # while the websocket session and its state remain alive.
                    script.write_text(code.replace('Before edit', 'After edit'))
                    for name in list(sys.modules):
                        if name == 'duckndash' or name.startswith('duckndash.'):
                            del sys.modules[name]
                    app.run(timeout=30)
                    assert not app.exception and not app.error, str(app.error)
                    current = app.session_state[key][1]
                    assert current is not original
                    assert app.metric[0].value == '50.0%'
                    assert app.multiselect[0].value == ['A']
                    assert app.session_state['Reload:filter:products:applied'][0].value == ('A',)
                    try:
                        original._connection.execute('SELECT 1')
                    except Exception as error:
                        assert 'closed' in str(error).lower()
                    else:
                        raise AssertionError('Reloaded engine connection was not closed')
                    app.run()
                    assert not app.exception and not app.error
                    assert app.session_state[key][1] is current
                    current.close()
            ''')],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

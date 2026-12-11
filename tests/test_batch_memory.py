import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import polars as pl
from streamlit.testing.v1 import AppTest

from duckndash import DuckDBEngine


class BatchMemoryTests(unittest.TestCase):
    def test_combined_oom_falls_back_and_is_not_retried_on_rerun(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'facts.parquet'
            pl.DataFrame({'sold': [1, 0, 1]}).write_parquet(path)
            script = f'''
import duckndash as d
d.run(lambda: d.Dashboard('Memory', d.Dataset({str(path)!r}),
    (d.Metric('quotes', 'COUNT(*)'), d.Metric('sales', 'SUM(sold)')),
    plots=(d.KPICard('Quotes', 'quotes'), d.KPICard.from_view(
        'Sales', d.DataView('Sales view', d.QuerySpec(('sales',))), metric='sales'))))
'''
            original = DuckDBEngine.query
            calls = []

            def query(engine, spec):
                calls.append(spec.metrics)
                if len(spec.metrics) > 1:
                    raise duckdb.OutOfMemoryException('combined plan exceeds limit')
                return original(engine, spec)

            with patch.object(DuckDBEngine, 'query', query):
                app = AppTest.from_string(script).run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertEqual([m.value for m in app.metric], ['3', '2'])
                self.assertEqual(calls.count(('quotes', 'sales')), 1)
                app.run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertEqual(calls.count(('quotes', 'sales')), 1)
                app.session_state['dashboard:Memory:engine'][1].close()

    def test_single_display_oom_still_surfaces(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'facts.parquet'
            pl.DataFrame({'sold': [1]}).write_parquet(path)
            script = f'''
import duckndash as d
d.run(lambda: d.Dashboard('Single', d.Dataset({str(path)!r}),
    (d.Metric('quotes', 'COUNT(*)'), d.Metric('sales', 'SUM(sold)')),
    plots=(d.DataTable('Both', query=d.QuerySpec(('quotes', 'sales'))),)))
'''
            with patch.object(DuckDBEngine, 'query', side_effect=duckdb.OutOfMemoryException('original plan too large')):
                app = AppTest.from_string(script).run()
            self.assertFalse(app.exception)
            self.assertIn('original plan too large', app.error[0].value)
            app.session_state['dashboard:Single:engine'][1].close()

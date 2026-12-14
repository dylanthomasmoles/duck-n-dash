import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.views import ViewResults
from test_observed_periods import scans


class ScatterCapTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'rows.parquet'
        pl.DataFrame({
            'x': [1, 1, 2, 3, 4, None, 5],
            'y': [10, 10, 20, 30, 40, 90, 50],
            'y2': [100, 100, 200, 300, 400, 900, 500],
            'g': ['A', 'A', 'A', 'B', 'B', 'B', 'B'],
            'h': ['first', 'first', 'second', 'third', 'fourth', 'null', 'other'],
            'filtered': [True] * 6 + [False],
        }).write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path))
        self.filters = (d.Predicate('filtered', 'eq', True),)

    def test_empty_exact_below_and_above_cap(self):
        with d.DuckDBEngine(self.dataset) as engine:
            for cap, filters, count in ((2, (d.Predicate('x', 'eq', -1),), 0),
                                        (5, self.filters, 5), (6, self.filters, 5),
                                        (4, self.filters, 4)):
                with self.subTest(cap=cap, count=count):
                    figure = d.ScatterPlot('Rows', 'x', 'y', max_rows=cap).figure(engine, filters)
                    self.assertEqual(len(figure.data[0].x), count)
                    self.assertEqual('Sample of' in figure.layout.title.text, cap == 4)
                    if count == 5:
                        self.assertEqual(list(figure.data[0].x).count(1), 2)
        for invalid in (0, -1, True, 1.5):
            with self.assertRaisesRegex(ValueError, 'positive integer'):
                d.ScatterPlot('Rows', 'x', 'y', max_rows=invalid)
        with self.assertRaises(TypeError):
            d.LinePlot('Lines', 'x', 'y', max_rows=2)

    def test_membership_duplicates_hover_and_multiple_series(self):
        plot = d.ScatterPlot('Rows', 'x', ('y', 'y2'), group_by='g', hover_columns='h', max_rows=4)
        with d.DuckDBEngine(self.dataset) as engine:
            frame = ViewResults(engine).prepare(plot, self.filters)[0]
            # All five eligible rows, including both copies of the first row.
            self.assertEqual(frame.height, 5)
            self.assertEqual(frame.filter(pl.col('x') == 1).height, 2)
            self.assertEqual(set(frame['x']), {1, 2, 3, 4})
            figure = plot.figure(engine, self.filters)
            for left, right in zip(figure.data[::2], figure.data[1::2]):
                self.assertEqual(list(left.x), list(right.x))
                self.assertEqual(left.customdata, right.customdata)
                for x, y, y2, (hover,) in zip(left.x, left.y, right.y, left.customdata):
                    self.assertIn((x, y, y2, hover), frame.select('x', 'y', 'y2', 'h').rows())
            engine.refresh()
            self.assertTrue(frame.equals(ViewResults(engine).prepare(plot, self.filters)[0]))
            full = plot.data(engine, self.filters)
            self.assertEqual(full.height, 5)
            self.assertTrue(full.equals(d.DataTable.from_plot('Table', plot).data(engine, self.filters)))

    def test_dashboard_export_reuses_one_bounded_materialization(self):
        from duckndash.reports import snapshot

        for subplots in (False, True):
            with self.subTest(subplots=subplots):
                app = AppTest.from_string(f"""
import duckndash as d
plot = d.ScatterPlot('Rows', 'x', 'y', max_rows=2)
group = d.PlotGroup('Group', (plot,), as_subplots={subplots!r})
d.Dashboard('Cap', d.Dataset({str(self.path)!r}), (), plots=(group,)).render()
""")
                queries = []
                reports = []
                row_requests = []
                rows = d.DuckDBEngine.rows

                def record_rows(engine, *args, **kwargs):
                    row_requests.append(kwargs['_sample'])
                    return rows(engine, *args, **kwargs)

                def capture(*args, **kwargs):
                    result = snapshot(*args, **kwargs)
                    reports.append(result)
                    return result

                with (scans(queries), patch('duckndash.theme._in_streamlit', return_value=False),
                      patch('duckndash.theme.current_report_theme', return_value=None),
                      patch.object(d.DuckDBEngine, 'rows', record_rows),
                      patch('duckndash.reports.snapshot', side_effect=capture)):
                    app.run()
                    self.assertFalse(app.exception)
                    engine = app.session_state['dashboard:Cap:engine'][1]
                    self.addCleanup(engine.close)
                    self.assertEqual(queries, [(1, 0)])
                    raw = json.loads(app.get('plotly_chart')[0].proto.spec)
                    self.assertIn('Sample of 2', str(raw['layout']))
                    self.assertEqual([value.height for key, value in engine._cache.items()
                                      if key[0] == 'rows'], [3])
                    app.button(key='Cap:generate_report').click().run()
                    self.assertFalse(app.error)
                    self.assertEqual(queries, [(1, 0)])
                    self.assertEqual(row_requests, [(2, 42), (2, 42)])
                    self.assertEqual(json.loads(reports[0].sections[0].content), raw)

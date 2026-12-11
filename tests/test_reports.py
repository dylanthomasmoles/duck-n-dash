import json
import unittest
from dataclasses import dataclass
from datetime import datetime

import polars as pl
from streamlit.testing.v1 import AppTest

from duckndash import (BaseDisplay, DuckDBEngine, Metric, KPICard, DataTable, QuerySpec,
                       Predicate, PlotGroup, BarPlot, ScenarioTable, BootstrapDisplay,
                       BootstrapSpec, ReportSection)
from duckndash.reports import snapshot, to_html, ReportSnapshot


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.engine = DuckDBEngine.from_frame(pl.DataFrame({'g': ['A', 'A', 'B'], 'v': [1., 2., 9.]}),
                                              (Metric('total', 'SUM(v)', alias='Total', format='.2f'),))
        self.addCleanup(self.engine.close)

    def test_filtered_order_and_values(self):
        plots = (KPICard('kpi', 'total'), DataTable('table', QuerySpec(('total',), group_by=('g',))),
                 BarPlot('chart', x='g', y='total'))
        report = snapshot('Test', (PlotGroup('Group', plots),), ['chart', 'kpi', 'table'],
                          self.engine, (Predicate('g', 'eq', 'A'),), {'Grain': 'daily'})
        self.assertEqual([s.kind for s in report.sections], ['kpi', 'table', 'chart'])
        self.assertEqual(report.sections[0].content, '3.00')
        self.assertEqual(report.sections[1].content[1], (('A', '3.00'),))
        self.assertTrue(all(s.group == 'Group' for s in report.sections))
        self.assertNotIn('streamlit', report.sections[2].content)

    def test_scopes_empty_results_and_nulls(self):
        from duckndash import ScatterPlot
        self.engine.set_metrics((Metric('total', 'SUM(v)', scope='sales', format='.2f'),))
        plots = (KPICard('Total', 'total'), ScatterPlot('Rows', 'v', 'v'))
        report = snapshot('Scoped', plots, ['Total', 'Rows'], self.engine,
                          (Predicate('g', 'eq', 'A', scope='sales'),))
        self.assertEqual(report.sections[0].content, '3.00')
        self.assertIn('[sales]', report.filters[0])
        # Scoped metric filters do not restrict row-level display populations.
        self.assertEqual(report.sections[1].content, plots[1].figure(self.engine).to_json())
        empty = snapshot('Empty', (KPICard('Total', 'total'), DataTable('Table', QuerySpec(('total',), group_by=('g',)))),
                         ['Total', 'Table'], self.engine, (Predicate('g', 'eq', 'missing'),))
        self.assertEqual(empty.sections[0].content, '—')
        self.assertEqual(empty.sections[1].content[1], ())
        self.assertIn('No data.', to_html(empty))

    def test_export_theme_colors_and_customization(self):
        from duckndash.theme import ReportTheme
        theme = ReportTheme(base='dark', background='#0f172a', text='#e2e8f0',
                            secondary_background='#1e293b', categorical=('#2dd4bf', '#fbbf24'))
        plot = BarPlot('Bars', x='g', y='total',
                       customise=lambda fig: fig.update_layout(title='Custom title'))
        report = snapshot('Dark', (plot,), ['Bars'], self.engine, theme=theme)
        figure = json.loads(report.sections[0].content)
        self.assertEqual(figure['layout']['template']['layout']['paper_bgcolor'], '#0f172a')
        self.assertEqual(figure['layout']['template']['layout']['colorway'], ['#2dd4bf', '#fbbf24'])
        self.assertEqual(figure['layout']['title']['text'], 'Custom title')
        html = to_html(report)
        self.assertIn('background:#0f172a', html)
        self.assertIn('color:#e2e8f0', html)
        self.assertIn('print-color-adjust:exact', html)

    def test_theme_configuration_and_mode_precedence(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from duckndash.theme import current_report_theme
        config = {'theme.backgroundColor': '#112233', 'theme.dark.textColor': '#ddeeff',
                  'theme.textColor': '#aabbcc', 'theme.chartCategoricalColors': ['#123456']}
        with patch('duckndash.theme._in_streamlit', return_value=True), \
             patch('streamlit.context', SimpleNamespace(theme=SimpleNamespace(type='dark'))), \
             patch('streamlit.get_option', side_effect=config.get):
            theme = current_report_theme()
        self.assertEqual(theme.base, 'dark')
        self.assertEqual(theme.background, '#112233')
        self.assertEqual(theme.text, '#ddeeff')
        self.assertEqual(theme.categorical, ('#123456',))

    def test_safe_html_and_full_tables(self):
        report = ReportSnapshot('</script><img src=x>', datetime.now().astimezone(), (), (), (
            ReportSection('<b>Table</b>', 'table', (('Column',), (('<script>alert(1)</script>',),))),
            ReportSection('Chart', 'chart', json.dumps({'data': [], 'layout': {'title': {'text': '</script><script>alert(1)</script>'}}})),))
        html = to_html(report)
        self.assertIn('&lt;b&gt;Table&lt;/b&gt;', html)
        self.assertNotIn('</script><script>alert(1)', html)
        self.assertIn('\\u003c/script', html)
        self.assertIn('plotly.js', html)
        self.assertIn('@page{size:A4 landscape', html)

    def test_scenario_bootstrap_and_custom(self):
        scenario = ScenarioTable('Scenario', 'g', 'A', ('total',))
        report = snapshot('Test', (scenario,), ['Scenario'], self.engine)
        self.assertIn('Relative difference', report.sections[0].content[0])
        bootstrap = BootstrapDisplay('Uncertainty', BootstrapSpec(('total',), draws=5, seed=1),
                                     DataTable('Draws', QuerySpec(('total',))))
        self.assertTrue(snapshot('Test', (bootstrap,), ['Uncertainty'], self.engine).sections)
        @dataclass
        class Note(BaseDisplay):
            name: str = 'Note'
            def render_from_results(self, frame, results, metrics, *, key=None):
                pass
        with self.assertRaisesRegex(TypeError, 'Note'):
            snapshot('Test', (Note(),), ['Note'], self.engine)
        with self.assertRaises(ValueError):
            snapshot('Test', (), [], self.engine)

    def test_sidebar_generation_and_invalidation(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'data.parquet'
        pl.DataFrame({'v': [1., 2.], 'g': ['A', 'B']}).write_parquet(path)
        app = AppTest.from_string(f"""
from duckndash import *
Dashboard('Export', Dataset({str(path)!r}),
          (Metric('total','SUM(v)'),),
          plots=(KPICard('Total','total'), BarPlot('Bars', x='g', y='total',
                 customise=lambda fig: fig.update_layout(title='Custom title'))),
          filters=FilterGroup('Group', Filter('g'))).render()
""").run()
        self.assertFalse(app.exception)
        app.button(key='Export:generate_report').click().run()
        self.assertFalse(app.error)
        self.assertEqual(len(app.get('download_button')), 1)
        app.run()
        self.assertEqual(len(app.get('download_button')), 1)
        app.multiselect(key='Export:filter:Group:0').set_value(['A']).run()
        self.assertEqual(len(app.get('download_button')), 1)  # unsubmitted draft
        app.multiselect(key='Export:filter:Group:0').set_value(['A'])
        app.button(key='FormSubmitter:Export:filter:Group:form-Apply filters').click().run()
        self.assertEqual(len(app.get('download_button')), 0)
        app.button(key='Export:generate_report').click().run()
        self.assertEqual(len(app.get('download_button')), 1)
        app.button(key='Export:refresh').click().run()
        self.assertEqual(len(app.get('download_button')), 0)
        app.multiselect(key='Export:plots').set_value([]).run()
        self.assertEqual(len(app.get('download_button')), 0)
        self.assertTrue(app.button(key='Export:generate_report').disabled)

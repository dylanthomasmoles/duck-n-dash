from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.reports import snapshot
from test_observed_periods import scans


def references(figure):
    return {(trace['meta']['metric'], trace['meta']['group'].get('channel'),
             trace['meta']['reference_period']): (trace['y'][0], trace['hovertemplate'])
            for trace in figure['data'] if trace['meta']['role'] == 'reference'}


class AverageLineModesTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'policies.parquet'
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in range(1, 7)] * 2,
            'channel': ['A'] * 6 + ['B'] * 6,
            'count': [0, 3, 6] * 4,
            'income': [0, 600, 3000, 0, 600, 3000, 0, 300, 1500, 0, 300, 1500],
        }).write_parquet(self.path)
        self.setup = f"""
from datetime import date
import duckndash as d
dataset = d.Dataset({str(self.path)!r})
metrics = (d.Metric('policies','SUM(count)'), d.Metric('premium','SUM(income)'),
           d.DerivedMetric('per_policy','premium / NULLIF(policies, 0)'))
"""

    def test_grouped_segments_match_dashboard_standalone_and_export(self):
        code = self.setup + """
metrics += (d.RollingMetric('per_policy', d.CalendarWindow('days', 2), name='rolling_per_policy'),)
plots = (d.TimeSeriesPlot('Mean', 'day', ('policies','per_policy','rolling_per_policy'), group_by='channel',
                         average_lines='mean', reference_periods={'Later': date(2026, 1, 4)}),
         d.TimeSeriesPlot('Period', 'day', ('policies','per_policy','rolling_per_policy'), group_by='channel',
                          average_lines=True, reference_periods={'Later': date(2026, 1, 4)}))
d.Dashboard('References',dataset,metrics,plots=plots).render()
"""
        reports = []

        def capture(*args, **kwargs):
            value = snapshot(*args, **kwargs)
            reports.append(value)
            return value

        with patch('duckndash.reports.snapshot', side_effect=capture):
            app = AppTest.from_string(code).run()
            self.assertFalse(app.exception)
            dashboard = [references(json.loads(chart.proto.spec)) for chart in app.get('plotly_chart')]
            app.button(key='References:generate_report').click().run()
            self.assertFalse(app.exception or app.error)
        self.addCleanup(app.session_state['dashboard:References:engine'][1].close)
        exported = [references(json.loads(section.content)) for section in reports[0].sections]
        self.assertEqual(exported, dashboard)
        definitions = {}
        exec(code.rsplit('d.Dashboard', 1)[0], definitions)
        with d.DuckDBEngine(definitions['dataset'], definitions['metrics']) as engine:
            standalone = [references(json.loads(plot.figure(engine).to_json())) for plot in definitions['plots']]
        self.assertEqual(standalone, dashboard)
        for mode, expected in zip(dashboard, (350, 400)):
            self.assertEqual(len(mode), 12)
            for segment in (None, 'Later'):
                for channel, ratio in (('A', expected), ('B', expected / 2)):
                    self.assertEqual(mode['policies', channel, segment][0], 3)
                    self.assertTrue(mode['policies', channel, segment][1].startswith('Mean daily policies'))
                    self.assertEqual(mode['per_policy', channel, segment][0], ratio)
                    self.assertEqual(mode['rolling_per_policy', channel, segment],
                                     mode['per_policy', channel, segment])
        self.assertTrue(dashboard[1]['per_policy', 'A', None][1].startswith('Total premium ÷ total policies'))

    def test_base_mode_switch_and_filter_cache_share_the_mean(self):
        code = self.setup + """
mode = d.Control('mode','selectbox','period',options=('period','mean'))
plots = (d.TimeSeriesPlot('Switchable','day','policies',group_by='channel',average_lines=mode),
         d.TimeSeriesPlot('Fixed','day','policies',group_by='channel',average_lines='mean'))
d.Dashboard('References',dataset,metrics,plots=plots,
    filters=d.FilterGroup('Channels',d.Filter('channel',options=('A','B'))),
    controls=d.ControlGroup('Modes',mode)).render()
"""
        seen = []
        app = AppTest.from_string(code)
        with scans(seen):
            app.run()
            self.assertFalse(app.exception)
            self.addCleanup(app.session_state['dashboard:References:engine'][1].close)
            self.assertEqual(seen, [(1, 0), (0, 1)])
            seen.clear()
            app.multiselect(key='References:filter:Channels:0').set_value(['A'])
            app.button(key='FormSubmitter:References:filter:Channels:form-Apply filters').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(seen, [(1, 0), (0, 1)])
            seen.clear()
            app.selectbox(key='References:control:Modes:mode').set_value('mean')
            app.button(key='FormSubmitter:References:control:Modes:form-Apply settings').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(seen, [])
            app.multiselect(key='References:filter:Channels:0').set_value([])
            app.button(key='FormSubmitter:References:filter:Channels:form-Apply filters').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(seen, [])

    def test_old_spelling_points_authors_to_the_new_modes(self):
        for setting in ('overall', {'policies': 'overall'}):
            with self.subTest(setting=setting), self.assertRaisesRegex(ValueError, "Use 'period'.*'mean'"):
                d.TimeSeriesPlot('Old', 'day', 'policies', average_lines=setting)

    def test_period_follows_the_declaration_and_additive_means_use_daily_values(self):
        metrics = (
            d.Metric('policies', 'SUM(count)'), d.Metric('premium', 'SUM(income)'),
            d.Metric('plain_ratio', 'SUM(income) / NULLIF(SUM(count), 0)'),
            d.DerivedMetric('net', 'premium - policies'),
        )
        spec = d.QuerySpec(('plain_ratio', 'net'), x='day', grain='daily', group_by=('channel',))
        with d.DuckDBEngine(d.Dataset(str(self.path)), metrics) as engine:
            mean = engine.time_series_averages(spec, modes={'plain_ratio': 'period', 'net': 'mean'})
            self.assertEqual(mean.filter(pl.col('channel') == 'A').select('plain_ratio', 'net').row(0), (350, 1197))

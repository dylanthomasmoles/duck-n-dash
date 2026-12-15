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
                         average_lines='mean', reference_periods={date(2026, 1, 4): 'Later'}),
         d.TimeSeriesPlot('Period', 'day', ('policies','per_policy','rolling_per_policy'), group_by='channel',
                          average_lines=True, reference_periods={date(2026, 1, 4): 'Later'}))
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

    def test_timestamp_mapping_and_tuples_share_values_and_query_counts(self):
        from datetime import datetime
        from duckndash.views import ViewResults

        starts = (date(2026, 1, 4), datetime(2026, 1, 2))
        events = dict(zip(starts, ('Update', 'Update')))
        defaults = (d.DateAnnotation(starts[0], 'Update'), d.DatetimeAnnotation(starts[1], 'Update'))
        styled = (d.DateAnnotation(starts[0], 'Update', position='bottom', vertical=True), defaults[1])
        figures = []
        measured = []
        for annotations in (events, defaults, styled):
            plot = d.TimeSeriesPlot('Trend', 'day', 'sales', average_lines='mean',
                                    annotations=annotations, reference_periods=annotations)
            scans_seen = []
            with d.DuckDBEngine(d.Dataset(str(self.path)), (d.Metric('sales', 'SUM(income)'),)) as engine:
                resolver = ViewResults(engine)
                with scans(scans_seen):
                    figures.append(plot.figure_from_results(*resolver.prepare(plot)))
                    scanned = scans_seen.copy()
                    report = snapshot('Events', (plot,), (plot.name,), engine, view_results=resolver)
                    self.assertEqual(scans_seen, scanned)
                self.assertEqual(references(json.loads(report.sections[0].content)),
                                 references(json.loads(figures[-1].to_json())))
            measured.append(scans_seen)
        self.assertEqual(json.loads(figures[0].to_json()), json.loads(figures[1].to_json()))
        self.assertEqual(measured[0], measured[1])
        self.assertEqual(measured[1], measured[2])
        self.assertEqual(measured[0], [(1, 0), (0, 1), (0, 1), (0, 1)])
        self.assertEqual(figures[2].layout.annotations[0].textangle, -90)
        for figure in figures:
            refs = [trace for trace in figure.data if trace.meta['role'] == 'reference']
            self.assertEqual([trace.meta['reference_period'] for trace in refs], [None, 'Update', 'Update'])
            self.assertEqual([trace.y[0] for trace in refs], [0, 2700, 1800])

    def test_intraday_boundaries_preserve_the_nanosecond_before_the_split(self):
        from datetime import datetime, timedelta
        from duckndash.models import time_bound_ns

        boundary = datetime(2026, 1, 1, 14, 30)
        ns = time_bound_ns(boundary)
        source = self.path.with_name('intraday.parquet')
        pl.DataFrame({'ts': pl.Series([ns - 1, ns, ns + 60_000_000_000], dtype=pl.Datetime('ns')),
                      'amount': [2, 8, 12]}).write_parquet(source)
        metrics = (d.Metric('volume', 'SUM(amount)'), d.Metric('n', 'COUNT(*)'),
                   d.DerivedMetric('ratio', 'volume / n'),
                   d.RollingMetric('volume', d.DurationWindow(minutes=1), name='rolling'))
        spec = d.QuerySpec(('volume', 'ratio', 'rolling'), x='ts', grain='second')
        boundaries = ((boundary, 'Switch'),)
        dataset = d.Dataset(str(source))
        for modes, expected in (('mean', [[(2, 2, 2)], [(10, 10, 10)]]),
                                ({'ratio': 'period'}, [[(2,)], [(10,)]])):
            with self.subTest(modes=modes), d.DuckDBEngine(dataset, metrics) as engine:
                cold_scans = []
                with scans(cold_scans):
                    cold = engine.time_series_reference_periods(spec, modes=modes, boundaries=boundaries)
                self.assertGreater(sum(source for source, _ in cold_scans), 0)
                self.assertEqual([part[-1].rows() for part in cold], expected)
            with d.DuckDBEngine(dataset, metrics) as engine:
                engine.query(d.QuerySpec(('volume', 'ratio', 'n'), x='ts', grain='second'))
                engine.query(d.QuerySpec(('volume',), x='ts', grain='minute'))
                warm_scans = []
                with scans(warm_scans):
                    warm = engine.time_series_reference_periods(spec, modes=modes, boundaries=boundaries)
                self.assertEqual([part[-1].rows() for part in warm], expected)
                if modes == 'mean':
                    self.assertEqual(sum(source for source, _ in warm_scans), 0)
        with self.assertRaisesRegex(ValueError, 'align to hourly'):
            d.TimeSeriesPlot('Hourly', 'ts', 'volume', grain='hourly', reference_periods={boundary: 'Switch'})
        bad = datetime(2026, 1, 1, 14, 30, 1)
        with d.DuckDBEngine(dataset, metrics) as engine:
            plot = d.TimeSeriesPlot('Rolling', 'ts', 'rolling', grain='second', average_lines='mean',
                                    reference_periods={bad: 'Switch'})
            with self.assertRaisesRegex(ValueError, 'align to minute'):
                plot.figure(engine)
            minute = d.TimeSeriesPlot('Minute', 'ts', 'volume', grain='minute',
                                      annotations={bad: 'Between buckets'})
            self.assertEqual(minute.figure(engine).layout.annotations[0].text, 'Between buckets')

            view = d.DataView('Observed', d.QuerySpec(('volume',), x='ts', grain='second'))
            full = d.TimeSeriesPlot.from_view('Full', view, y='volume', average_lines='mean',
                                             reference_periods={boundary: 'Switch'})
            zoom = d.TimeSeriesPlot.from_view('Zoom', view, y='volume', average_lines='mean',
                                             reference_periods={boundary: 'Switch'},
                                             start=boundary + timedelta(seconds=20))
            engine.query(view.query)
            group = d.PlotGroup('Panels', (full, zoom))
            seen = []
            with scans(seen):
                report = snapshot('Zoom', (group,), ('Full', 'Zoom'), engine)
            full_refs, zoom_refs = [references(json.loads(section.content)) for section in report.sections]
            self.assertEqual(full_refs['volume', None, None][0], 2)
            self.assertEqual(full_refs['volume', None, 'Switch'][0], 10)
            self.assertEqual(zoom_refs, {('volume', None, 'Switch'): full_refs['volume', None, 'Switch']})
            zoom_chart = json.loads(report.sections[1].content)
            reference = next(t for t in zoom_chart['data'] if t['meta']['role'] == 'reference')
            self.assertTrue(reference['x'][0].startswith('2026-01-01T14:30:20'))
            self.assertEqual(sum(source for source, _ in seen), 0)

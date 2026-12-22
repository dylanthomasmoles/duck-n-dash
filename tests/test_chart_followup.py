from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

import polars as pl

import duckndash as d
from duckndash.reports import snapshot, to_html
from duckndash.theme import ReportTheme, report_theme
from test_observed_periods import scans


METRICS = (d.Metric('quotes', 'SUM(q)'), d.Metric('sales', 'SUM(s)', scope='selected'),
           d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'))
PERIODS = {date(2026, 1, 10): 'Later', date(2026, 1, 3): 'Launch'}


class ChartFollowupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'data.parquet'
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in (1, 2, 3, 4, 10, 11)],
            'channel': ['B', 'A', 'B', 'B', 'A', 'B'],
            'q': [5, 10, 2, 8, 10, 10],
            's': [1, 3, 2, 0, 2, 4],
        }).write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path))

    def test_badge_is_native_figure_state_with_shared_legend_visibility(self):
        view = d.TimeSeriesPlot('Trend', 'day', 'conversion', average_lines='mean',
                                start=date(2026, 1, 11), end=date(2026, 1, 12))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for theme in (ReportTheme(), ReportTheme(base='dark', background='#101318', text='#fff')):
                with self.subTest(theme=theme.base), report_theme(theme):
                    figure = view.figure(engine)
                    reference = figure.data[-1]
                    badge = figure.layout.shapes[-1]
                    self.assertEqual(figure.layout.legend.groupclick, 'togglegroup')
                    self.assertEqual(badge.legendgroup, reference.legendgroup)
                    self.assertEqual(badge.legendgroup, figure.data[0].legendgroup)
                    self.assertEqual((badge.label.xanchor, badge.label.yanchor), ('left', 'bottom'))
                    self.assertEqual(badge.line.width, 0)
                    self.assertTrue(badge.label.text)
                    self.assertIn('Q', badge.path)
                    self.assertEqual(badge.xanchor, reference.x[0])
                    self.assertEqual((badge.xsizemode, badge.ysizemode), ('pixel', 'pixel'))
                    self.assertEqual(badge.layer, 'above')
                    self.assertFalse(badge.showlegend)
                    self.assertIsNone(badge.label.font.color)
                    self.assertEqual(badge.fillcolor, 'rgba(255,255,255,0.5)')
            report = snapshot('Offline', (view,), ('Trend',), engine)
            payload = json.loads(report.sections[0].content)
            self.assertEqual(payload['layout']['shapes'][-1]['type'], 'path')
            self.assertIn("format:'svg'", to_html(report))

    def test_reference_traces_do_not_change_primary_legend_visibility(self):
        cases = (({}, False),
                 ({'group_by': 'channel'}, None),
                 ({'style': d.PlotStyle(legend=d.LegendStyle('top'))}, True),
                 ({'group_by': 'channel', 'style': d.PlotStyle(legend=d.LegendStyle(False))}, False))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for options, expected in cases:
                with self.subTest(options=options):
                    plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', **options)
                    plain = plot.figure(engine)
                    plot.average_lines = 'mean'
                    labelled = plot.figure(engine)
                    self.assertIs(plain.layout.showlegend, expected)
                    self.assertIs(labelled.layout.showlegend, expected)
                    self.assertEqual([t.showlegend for t in plain.data],
                                     [t.showlegend for t in labelled.data if t.meta['role'] != 'reference'])
                    self.assertTrue(all(t.showlegend is False for t in labelled.data
                                        if t.meta['role'] == 'reference'))

    def test_reference_labels_and_cards_follow_left_endpoints(self):
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for options, starts in (
                ({}, ('2026-01-01',)),
                ({'reference_periods': PERIODS}, ('2026-01-01', '2026-01-03', '2026-01-10')),
                ({'start': date(2026, 1, 2), 'end': date(2026, 1, 4)}, ('2026-01-02',)),
            ):
                with self.subTest(options=options):
                    plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', average_lines=True, **options)
                    figure = plot.figure(engine)
                    refs = [trace for trace in figure.data if trace.meta['role'] == 'reference']
                    self.assertEqual(tuple(str(trace.x[0])[:10] for trace in refs), starts)
                    for reference, badge in zip(refs, figure.layout.shapes, strict=True):
                        self.assertTrue(badge.label.text)
                        self.assertEqual((badge.label.xanchor, badge.label.yanchor), ('left', 'bottom'))
                        self.assertEqual((badge.xanchor, badge.yanchor), (reference.x[0], reference.y[0]))

    def test_event_gutters_keep_anchors_and_viewport(self):
        end = datetime(2026, 1, 11)
        plot = d.TimeSeriesPlot(
            'Events', 'day', 'quotes', end=end,
            annotations=(d.DateAnnotation(end.date(), '<b>Pricing launch</b><br>New model live'),
                         d.DateAnnotation('2026-01-10', '<i>Vertical &amp; very long event text</i>', position='bottom', vertical=True)),
        )
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            chart = plot.figure(engine)
            right, bottom = chart.layout.annotations
            self.assertEqual(right.x, chart.layout.xaxis.range[1])
            self.assertEqual((right.xanchor, right.yanchor), ('left', 'bottom'))
            self.assertEqual(right.bgcolor, 'rgba(255,255,255,0.5)')
            self.assertIsNone(right.font.color)
            self.assertEqual(right.text, '<b>Pricing<br>launch…</b>')
            self.assertEqual(right.hovertext, '<b>Pricing launch</b><br>New model live')
            self.assertIn('&amp;', bottom.text)
            self.assertIsNone(bottom.hovertext)
            self.assertGreater(chart.layout.margin.r, 36)
            self.assertEqual((bottom.yanchor, bottom.textangle), ('top', -90))
            self.assertGreater(chart.layout.margin.b, 96)

    def test_inside_annotations_use_visible_range_and_zero_extra_margin(self):
        start, end = datetime(2026, 1, 2), datetime(2026, 1, 11)
        events = tuple(
            d.DatetimeAnnotation(at, 'Sales <target but expected > current', position=position, vertical=vertical)
            for at, position in ((start, 'inside top'), (end, 'inside bottom'))
            for vertical in (False, True)
        )
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', start=start, end=end, average_lines='mean')
            baseline = plot.figure(engine)
            plot.annotations = events
            chart = plot.figure(engine)
        self.assertEqual(chart.layout.margin, baseline.layout.margin)
        self.assertEqual(chart.layout.xaxis.range, baseline.layout.xaxis.range)
        self.assertEqual(chart.data, baseline.data)
        self.assertEqual(len(chart.layout.shapes), len(baseline.layout.shapes) + 2)
        for index, annotation in enumerate(chart.layout.annotations):
            right = index >= 2
            self.assertEqual(annotation.x, chart.layout.xaxis.range[int(right)])
            self.assertEqual((annotation.y, annotation.yshift), (0, 3) if right else (1, -3))
            self.assertEqual((annotation.xanchor, annotation.yanchor),
                             ('right', 'bottom') if right else ('left', 'top'))
            self.assertEqual(annotation.textangle, -90 if index % 2 else 0)
            text = annotation.hovertext or annotation.text
            self.assertIn('&lt;target', text.replace('<br>', ' '))
            self.assertIn('&gt;', text)

    def test_outside_annotation_budgets_scale_with_height(self):
        long_note = '<b>Pricing notes</b><br>' + 'Sales &amp; quotes ' * 50
        events = (d.DateAnnotation('2026-01-02', 'Launch'),
                  d.DateAnnotation('2026-01-03', long_note, position='bottom'),
                  d.DateAnnotation('2026-01-11', 'Last period', position='bottom'))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for height in (240, 320, 500):
                with self.subTest(height=height):
                    plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=height)
                    base = plot.figure(engine).layout.margin
                    plot.annotations = events
                    chart = plot.figure(engine)
                    margin = chart.layout.margin
                    self.assertEqual(chart.layout.height, height)
                    self.assertLessEqual(margin.t - base.t, min(48, .15 * (height - base.t - base.b)))
                    self.assertLessEqual(margin.b - base.b, min(96, .28 * (height - base.t - base.b)))
                    self.assertLessEqual(margin.r - base.r, 64)
                    for event, marker, label in zip(events, chart.layout.shapes, chart.layout.annotations, strict=True):
                        self.assertEqual(label.x, marker.x0)
                        self.assertTrue(label.x.startswith(event.at.isoformat()))
                        full_text = label.hovertext or label.text
                        self.assertEqual(full_text.replace('<br>', ' ').split(),
                                         event.text.replace('<br>', ' ').split())
                    top, bottom, right = chart.layout.annotations
                    if height <= 320:
                        self.assertEqual((top.text, top.yanchor, top.yshift), ('…', 'top', -3))
                        self.assertEqual(margin.t, base.t)
                    if height == 240:
                        self.assertEqual((bottom.text, bottom.yanchor, bottom.yshift), ('…', 'bottom', 3))
                        self.assertEqual((right.text, right.xanchor), ('…', 'right'))
                        self.assertEqual(margin.b, base.b)

    def test_reference_period_mapping_validates_legacy_and_duplicate_dates(self):
        with self.assertRaisesRegex(TypeError, r'date\(2026, 4, 1\): "Pricing launch"'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods={'Launch': date(2026, 1, 3)})
        with self.assertRaisesRegex(ValueError, 'duplicate start dates'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods={
                date(2026, 1, 3): 'Launch', datetime(2026, 1, 3): 'Duplicate'})
        events = (d.DateAnnotation(date(2026, 1, 3), 'Launch'),
                  d.DatetimeAnnotation(datetime(2026, 1, 3), 'Second event', position='bottom'))
        with self.assertRaisesRegex(ValueError, 'duplicate start dates'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods=events)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', annotations=list(events))
            figure = plot.figure(engine)
            self.assertEqual(len(figure.layout.shapes), 1)
            self.assertEqual([label.text for label in figure.layout.annotations], ['Launch', 'Second event'])

    def test_annotations_accept_one_shot_iterables(self):
        events = (d.DateAnnotation(date(2026, 1, 3), 'Launch'),
                  d.DatetimeAnnotation(datetime(2026, 1, 4), 'Next', vertical=True))
        plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', annotations=(event for event in events))
        self.assertEqual(plot.annotations, events)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            self.assertEqual([label.text for label in plot.figure(engine).layout.annotations], ['Launch', 'Next'])
        with self.assertRaisesRegex(TypeError, 'annotations must contain'):
            d.TimeSeriesPlot('Bad', 'day', 'quotes', annotations=(event for event in (*events, 'invalid')))

    def test_segmented_means_keep_absent_groups_with_cached_periods(self):
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in (1, 2, 3, 4)],
            'channel': ['A', 'A', 'B', 'B'],
            'q': [3, 5, 7, 11],
        }).write_parquet(self.path)
        metrics = (d.Metric('quotes', 'SUM(q)', fill='all', null_value=0),
                   d.Metric('activity', 'SUM(q)', fill='activity', null_value=0))
        spec = d.QuerySpec(('quotes', 'activity'), x='day', grain='daily', group_by=('channel',))
        options = dict(modes='mean', boundaries=((date(2026, 1, 3), 'Later'),))
        cold_scans = []
        with d.DuckDBEngine(self.dataset, metrics) as engine, scans(cold_scans):
            cold = engine.time_series_reference_periods(spec, **options)
        warm_scans = []
        with d.DuckDBEngine(self.dataset, metrics) as engine:
            engine.query(spec)
            with scans(warm_scans):
                warm = engine.time_series_reference_periods(spec, **options)
        self.assertEqual(cold_scans, [(1, 0), (1, 0)])
        self.assertEqual(warm_scans, [(0, 1), (0, 1)])
        self.assertEqual((len(cold), len(warm)), (2, 2))
        self.assertEqual([segment[-1].rows() for segment in cold],
                         [[('A', 4.0, 4.0), ('B', 0.0, None)],
                          [('A', 0.0, None), ('B', 9.0, 9.0)]])
        for cold_segment, warm_segment in zip(cold, warm):
            self.assertEqual(cold_segment[:3], warm_segment[:3])
            self.assertTrue(cold_segment[-1].equals(warm_segment[-1]))

    def test_period_mean_and_overall_distinct_with_no_mean_source_scans(self):
        intervals = lambda chart: [t for t in chart.data if t.meta.get('role') == 'reference']
        mean = d.TimeSeriesPlot('Mean', 'day', 'conversion', average_lines='mean', reference_periods=PERIODS)
        overall = d.TimeSeriesPlot('Overall', 'day', 'conversion', average_lines='period',
                                   reference_periods=PERIODS)
        with_empty = d.TimeSeriesPlot('Empty interval', 'day', 'conversion', average_lines='mean',
                                    reference_periods={**PERIODS, date(2026, 1, 6): 'Quiet'})
        warm = d.QuerySpec(('quotes', 'sales', 'conversion'), x='day', grain='daily')
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            expected_data = mean.data(engine)
            engine.query(warm)
            seen = []
            with scans(seen):
                means = intervals(mean.figure(engine))
                self.assertEqual(sum(source for source, _ in seen), 0)
                self.assertNotIn('Quiet', [r.meta['reference_period'] for r in intervals(with_empty.figure(engine))])
                self.assertEqual(sum(source for source, _ in seen), 0)
            self.assertEqual([r.meta['reference_period'] for r in means], [None, 'Launch', 'Later'])
            self.assertEqual([round(r.y[0], 6) for r in means], [.25, .5, .3])
            seen.clear()
            with scans(seen):
                totals = intervals(overall.figure(engine))
            self.assertEqual([round(r.y[0], 6) for r in totals], [round(4/15, 6), .2, .3])
            self.assertEqual(seen, [(1, 0)] * 3)
            mean.start = date(2026, 1, 3)
            mean.end = date(2026, 1, 9)
            self.assertEqual([r.meta['reference_period'] for r in intervals(mean.figure(engine))], ['Launch'])
            self.assertTrue(expected_data.equals(mean.data(engine)))

    def test_boundary_validation_scopes_and_empty_period(self):
        with self.assertRaisesRegex(ValueError, 'align to weekly'):
            d.TimeSeriesPlot('Bad', 'day', 'quotes', grain='weekly', reference_periods=PERIODS)
        weekly = d.RollingMetric('quotes', d.CalendarWindow('weeks'), name='moving')
        plot = d.TimeSeriesPlot('Daily', 'day', 'moving', average_lines='mean', reference_periods=PERIODS)
        with d.DuckDBEngine(self.dataset, (*METRICS, weekly)) as engine:
            with self.assertRaisesRegex(ValueError, 'align to weekly'):
                plot.figure(engine)
        period = d.TimeSeriesPlot('Scoped', 'day', 'sales', group_by='channel',
            filters=(d.Predicate('channel', 'eq', 'B', scope='selected'),
                     d.Predicate('day', 'range', (date(2026, 1, 2), date(2026, 1, 11)))),
            average_lines='period', reference_periods={date(2026, 1, 3): 'Live', date(2026, 1, 5): 'Quiet',
                                                         date(2026, 1, 10): 'Late'})
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            traces = [t for t in period.figure(engine).data if t.meta['role'] == 'reference']
        self.assertEqual([(t.meta['group']['channel'], t.meta['reference_period'], t.y[0]) for t in traces],
                         [('B', 'Live', 1), ('B', 'Late', 4)])

    def test_fixed_bar_angles_apply_to_every_value_label_in_export(self):
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for orientation, expected in (('auto', None), ('horizontal', 0), ('vertical', -90)):
                with self.subTest(orientation=orientation):
                    plot = d.BarPlot('Bar', 'day', 'sales', group_by='channel', stacked=True,
                                     bar_labels='inside_top', bar_label_orientation=orientation)
                    figure = plot.figure(engine)
                    self.assertTrue(all(t.textangle == expected for t in figure.data))
                    self.assertEqual(figure.layout.uniformtext.minsize, 12)
                    payload = snapshot('Bars', (plot,), ('Bar',), engine).sections[0].content
                    self.assertTrue(all(t.get('textangle') == expected for t in json.loads(payload)['data']))

"""Chart metadata, legend defaults, and themed labels for dashboard/report."""
from datetime import date, datetime
import json
import unittest

import polars as pl

import duckndash as d
from duckndash.reports import snapshot
from duckndash.theme import ReportTheme, report_theme


class ReleasePresentationTests(unittest.TestCase):
    def setUp(self):
        self.frame = pl.DataFrame({
            'ts': [datetime(2026, 1, day) for day in (1, 2, 3, 3)],
            'channel': ['A', 'A', 'A', 'B'], 'value': [10, 1, -7, 10],
        })
        self.metrics = (d.Metric('total', 'SUM(value)', format='.1f'), d.Metric('population', 'COUNT(*)'))

    def test_grouped_legend_defaults_match_export_and_allow_plot_override(self):
        x_axis = d.AxisStyle(label='Quote date', show_tick_labels=False)
        first = d.TimeSeriesPlot('First', 'ts', 'total', group_by='channel', x_axis=x_axis)
        second = d.XYPlot('Second', 'ts', 'total', group_by=('channel',),
                          style=d.PlotStyle(legend=d.LegendStyle('right', max_height=73)))
        group = d.PlotGroup('Legend', (first, second), max_columns=1, legend=d.LegendStyle('bottom', 49))
        with d.DuckDBEngine.from_frame(self.frame, self.metrics) as engine:
            report = snapshot('Legend', (group,), ('First', 'Second'), engine)
        default, explicit = [json.loads(section.content) for section in report.sections]
        self.assertEqual(default['layout']['legend']['maxheight'], 49)
        self.assertEqual(default['layout']['legend']['orientation'], 'h')
        self.assertEqual(explicit['layout']['legend']['maxheight'], 73)
        self.assertEqual(explicit['layout']['legend']['orientation'], 'v')
        self.assertEqual([trace['name'] for trace in default['data']], ['A', 'B'])
        self.assertEqual([trace['name'] for trace in explicit['data']], ['A', 'B'])
        self.assertIn('total', default['data'][0]['hovertemplate'])
        self.assertEqual(default['layout']['xaxis']['title']['text'], 'Quote date')
        self.assertFalse(default['layout']['xaxis']['showticklabels'])

    def test_theme_aware_labels_clip_to_viewport_and_keep_legend_links(self):
        plot = d.TimeSeriesPlot('Events', 'ts', ('total', 'population'),
                                start=date(2026, 1, 2), end=date(2026, 1, 3),
                                average_lines={'total': 'mean', 'population': 'period'},
                                annotations=(d.DateAnnotation('2026-01-01', 'Outside'),
                                             d.DateAnnotation('2026-01-02', 'Top'),
                                             d.DatetimeAnnotation('2026-01-03T00:00:00', 'Bottom',
                                                                  vertical=True, position='bottom')))
        with d.DuckDBEngine.from_frame(self.frame, self.metrics) as engine:
            for theme in (ReportTheme(), ReportTheme(base='dark', background='#0e1117', text='#fafafa')):
                with self.subTest(theme=theme.base), report_theme(theme):
                    chart = plot.figure(engine)
                    self.assertEqual([a.text for a in chart.layout.annotations], ['Top', 'Bottom'])
                    bottom = chart.layout.annotations[1]
                    self.assertEqual((bottom.textangle, bottom.y, bottom.yanchor), (-90, 0, 'top'))
                    self.assertIsNone(bottom.font.color)
                    self.assertEqual(bottom.bgcolor, 'rgba(255,255,255,0.5)')
                    badges = [shape for shape in chart.layout.shapes if shape.label.text]
                    for series, reference, badge in zip(chart.data[:2], chart.data[2:], badges, strict=True):
                        self.assertEqual(series.legendgroup, reference.legendgroup)
                        self.assertEqual(reference.line.dash, 'solid')
                        self.assertEqual(reference.opacity, .5)
                        self.assertIsNone(badge.label.font.color)
                        self.assertTrue(badge.label.text)
                    self.assertEqual(chart.layout.legend.groupclick, 'togglegroup')

    def test_inside_bar_labels_leave_angle_to_plotly_and_preserve_readability(self):
        for grouped in (False, True):
            bars = d.BarPlot('Bars', 'channel', 'total', bar_labels='inside_center',
                             group_by='ts' if grouped else (), stacked=grouped)
            with d.DuckDBEngine.from_frame(self.frame, self.metrics) as engine:
                figure = bars.figure(engine)
            self.assertEqual(figure.layout.uniformtext.minsize, 12)
            self.assertEqual(figure.layout.uniformtext.mode, 'hide')
            if grouped:
                self.assertTrue(any(value < 0 for trace in figure.data for value in trace.y if value is not None))
            for trace in figure.data:
                self.assertEqual(trace.textposition, 'inside')
                self.assertEqual(trace.texttemplate, '%{text:.1f}')
                self.assertIsNone(trace.textangle)

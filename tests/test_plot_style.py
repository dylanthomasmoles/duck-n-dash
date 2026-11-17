"""Presentation options operate on prepared figures without querying."""
import unittest
from types import SimpleNamespace

import plotly.graph_objects as go
import polars as pl
import duckndash as d
from duckndash.plots.style import finish


class PlotStyleTests(unittest.TestCase):
    metrics = {'value': SimpleNamespace(label='Value', format='.1f')}

    def bars(self, **kwargs):
        return d.BarPlot('bars', 'category', 'value', group_by='group', **kwargs)

    def frame(self):
        return pl.DataFrame(dict(category=['A', 'B', 'A', 'B'], is_other=[False]*4,
                                 group=['first', 'first', 'second', 'second'], value=[2., -3., 4., -5.]))

    def test_defaults_and_callback_once(self):
        calls = []
        plot = self.bars(customise=lambda fig: calls.append(fig))
        figure = plot.figure_from_data(self.frame(), self.metrics)
        self.assertEqual(calls, [figure])
        self.assertIsNone(figure.data[0].texttemplate)
        self.assertEqual(figure.layout.height, 550)

    def test_series_identity_survives_filtering_and_callback_wins(self):
        style = d.PlotStyle(series=(d.SeriesStyle(d.SeriesSelector(group={'group': 'second'}), colour='red', label='Second'),))
        plot = self.bars(style=style)
        for frame in (self.frame(), self.frame().filter(pl.col('group') == 'second')):
            trace = next(t for t in plot.figure_from_data(frame, self.metrics).data if t.meta['group']['group'] == 'second')
            self.assertEqual(trace.marker.color, 'red')
            self.assertEqual(trace.name, 'Second')
        plot.customise = lambda fig: fig.update_traces(marker_color='blue')
        self.assertTrue(all(t.marker.color == 'blue' for t in plot.figure_from_data(self.frame(), self.metrics).data))

    def test_bar_positions_and_stacked_totals(self):
        for position, anchor in [('inside_top', 'end'), ('inside_bottom', 'start'), ('inside_center', 'middle'), ('outside', 'end')]:
            fig = self.bars(bar_labels=d.BarLabels(position)).figure_from_data(self.frame(), self.metrics)
            self.assertEqual(fig.data[0].insidetextanchor, anchor)
            self.assertEqual(fig.data[0].texttemplate, '%{text:.1f}')
            self.assertEqual(fig.layout.uniformtext.mode, 'hide')
        fig = self.bars(stacked=True, bar_labels=d.BarLabels(), stack_totals=d.StackTotals()).figure_from_data(self.frame(), self.metrics)
        totals = [t for t in fig.data if t.meta['role'] == 'stack_total']
        self.assertEqual([list(t.y) for t in totals], [[6.], [-8.]])
        self.assertEqual(totals[0].texttemplate, '%{text:.1f}')
        with self.assertRaisesRegex(ValueError, 'stack_totals'):
            self.bars(stacked=True, bar_labels=d.BarLabels('outside')).figure_from_data(self.frame(), self.metrics)
        with self.assertRaisesRegex(ValueError, 'stacked=True'):
            self.bars(stack_totals=d.StackTotals()).figure_from_data(self.frame(), self.metrics)

    def test_point_labels_keep_lines_and_skip_nulls(self):
        plot = d.LinePlot('line', 'x', 'y', point_labels=d.PointLabels(), style=d.PlotStyle(marker=d.MarkerStyle(show=False)))
        fig = plot.figure_from_data(pl.DataFrame({'x': [1, 2, 3], 'y': [1., None, float('nan')]}))
        self.assertEqual(fig.data[0].mode, 'lines+text')
        self.assertEqual(list(fig.data[0].text), ['1.0', '', ''])
        self.assertEqual(fig.data[0].textposition, 'top center')

    def test_auxiliary_labels_and_colour_links(self):
        primary = go.Scatter(y=[1], line_color='blue', legendgroup='a', meta=dict(role='metric', metric='value', group={}))
        reference = go.Scatter(y=[2], line_color='blue', legendgroup='a', meta=dict(role='reference', metric='value', group={}))
        chance = go.Scatter(y=[0], line_color='grey', meta=dict(role='chance'))
        plot = SimpleNamespace(style=d.PlotStyle(series=(d.SeriesStyle(d.SeriesSelector(role='metric'), colour='red'),)),
                               point_labels=d.PointLabels(), customise=None)
        fig = finish(plot, go.Figure([primary, reference, chance]), self.metrics)
        self.assertEqual(fig.data[1].line.color, 'red')
        self.assertIsNone(fig.data[1].texttemplate)
        self.assertIsNone(fig.data[2].texttemplate)
        self.assertEqual(fig.data[2].line.color, 'grey')

    def test_heatmap_fixed_bounds_midpoint_and_missing(self):
        plot = SimpleNamespace(heatmap_style=d.HeatmapStyle(show_scale=False, palette='RdBu', bounds=(-2, 8), midpoint=0, show_values=True), customise=None)
        fig = finish(plot, go.Figure(go.Heatmap(z=[[1, None]], meta=dict(metric='value'))), self.metrics)
        trace = fig.data[0]
        self.assertFalse(trace.showscale)
        self.assertEqual((trace.zmin, trace.zmax), (-2, 8))
        self.assertTrue(any(abs(p-.2) < 1e-9 for p, _ in trace.colorscale))
        self.assertEqual(trace.text[0][1], '')
        self.assertEqual(trace.texttemplate, '%{text:.1f}')

    def test_axes_and_independent_defaults(self):
        a, b = d.PlotStyle(), d.PlotStyle()
        a.line.width = 4
        self.assertIsNone(b.line.width)
        plot = SimpleNamespace(style=d.PlotStyle(y_axis=d.AxisStyle(label='', bounds=(1, 100), log=True), legend=d.LegendStyle(show=False), height=400), customise=None)
        fig = finish(plot, go.Figure())
        self.assertEqual(tuple(fig.layout.yaxis.range), (0, 2))
        self.assertEqual(fig.layout.yaxis.title.text, '')
        self.assertFalse(fig.layout.showlegend)
        with self.assertRaises(ValueError):
            d.LineStyle(width=-1)
        with self.assertRaises(ValueError):
            d.PlotStyle(palette=())
        with self.assertRaises(ValueError):
            d.HeatmapStyle(bounds=(0, 1), midpoint=2)
        with self.assertRaises(TypeError):
            finish(SimpleNamespace(style={}, customise=None), go.Figure())


class BuiltinStyleTests(unittest.TestCase):
    def test_all_builders_and_render_apply_options_once(self):
        from datetime import date
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'facts.parquet'
            pl.DataFrame(dict(day=[date(2026, 1, 1)]*4, g=['A', 'A', 'B', 'B'],
                              x=[1., 2., 3., 4.], y=[0., 1., 0., 1.], p=[.1, .8, .2, .9])).write_parquet(path)
            engine = d.DuckDBEngine(d.Dataset(str(path)), (d.metrics.Count('rows'), d.metrics.Mean('mean', 'x')))
            self.addCleanup(engine.close)
            style = d.PlotStyle(palette=('red', 'blue'), height=420)
            plots = [d.XYPlot('xy', 'x', 'mean'), d.TimeSeriesPlot('time', 'day', 'mean', average_lines=True),
                     d.OneWayPlot('one', 'x', 'rows', y='mean', group_by='g', bins=d.BinSpec(n=2)), d.BarPlot('bar', 'g', 'rows'),
                     d.HistogramPlot('hist', 'x', group_by='g', marginal='box'), d.BoxPlot('box', 'x'),
                     d.HeatmapPlot('heat', 'g', 'x', 'mean', x_levels=('A', 'B'), y_bins=d.BinSpec(n=2)),
                     d.DoubleLiftPlot('lift', 'y', 'p', 'x', ranking='difference'),
                     d.ScatterPlot('scatter', 'x', 'y'), d.LinePlot('line', 'x', 'y'), d.ROCPlot('roc', 'y', 'p')]
            for plot in plots:
                with self.subTest(plot=plot.name):
                    plot.style = style
                    calls = []
                    plot.customise = lambda fig: (calls.append(fig), fig.update_layout(height=430))
                    if hasattr(plot, 'bar_labels'):
                        plot.bar_labels = d.BarLabels()
                    if hasattr(plot, 'point_labels'):
                        plot.point_labels = d.PointLabels()
                    figure = plot.figure(engine)
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(figure.layout.height, 430)
                    if isinstance(plot, d.OneWayPlot):
                        for trace in figure.data:
                            peers = [t for t in figure.data if t.legendgroup == trace.legendgroup and t.type != trace.type]
                            self.assertTrue(all((trace.marker.color if trace.type == 'bar' else trace.line.color) ==
                                                (t.marker.color if t.type == 'bar' else t.line.color) for t in peers))
                    calls.clear()
                    with patch('streamlit.plotly_chart') as chart, patch('streamlit.caption'):
                        plot.render(engine)
                    self.assertEqual(len(calls), 1)
                    chart.assert_called_once()
                    if isinstance(plot, (d.ScatterPlot, d.LinePlot, d.BarPlot, d.BoxPlot, d.HeatmapPlot, d.XYPlot, d.OneWayPlot)):
                        calls.clear()
                        plot.figure_from_data(plot.data(engine), engine.metrics)
                        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()

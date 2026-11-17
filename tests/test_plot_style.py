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
        style = d.PlotStyle(series=(d.SeriesStyle(group={'group': 'second'}, colour='red', label='Second'),))
        plot = self.bars(style=style)
        for frame in (self.frame(), self.frame().filter(pl.col('group') == 'second')):
            trace = next(t for t in plot.figure_from_data(frame, self.metrics).data if t.meta['group']['group'] == 'second')
            self.assertEqual(trace.marker.color, 'red')
            self.assertEqual(trace.name, 'Second')
        plot.customise = lambda fig: fig.update_traces(marker_color='blue')
        self.assertTrue(all(t.marker.color == 'blue' for t in plot.figure_from_data(self.frame(), self.metrics).data))

    def test_bar_positions_and_stacked_totals(self):
        for position, anchor in [('inside_top', 'end'), ('inside_bottom', 'start'), ('inside_center', 'middle'), ('outside', 'end')]:
            fig = self.bars(bar_labels=position).figure_from_data(self.frame(), self.metrics)
            self.assertEqual(fig.data[0].insidetextanchor, anchor)
            self.assertEqual(fig.data[0].texttemplate, '%{text:.1f}')
            self.assertEqual(fig.layout.uniformtext.mode, 'hide')
        fig = self.bars(stacked=True, bar_labels='inside_top', stack_totals=True).figure_from_data(self.frame(), self.metrics)
        totals = [t for t in fig.data if t.meta['role'] == 'stack_total']
        self.assertEqual([list(t.y) for t in totals], [[6.], [-8.]])
        self.assertEqual(totals[0].texttemplate, '%{text:.1f}')
        with self.assertRaisesRegex(ValueError, 'stack_totals'):
            self.bars(stacked=True, bar_labels='outside').figure_from_data(self.frame(), self.metrics)
        with self.assertRaisesRegex(ValueError, 'stacked=True'):
            self.bars(stack_totals=True).figure_from_data(self.frame(), self.metrics)

    def test_point_labels_keep_lines_and_skip_nulls(self):
        plot = d.LinePlot('line', 'x', 'y', point_labels=True, style=d.PlotStyle(marker=d.MarkerStyle(show=False)))
        fig = plot.figure_from_data(pl.DataFrame({'x': [1, 2, 3], 'y': [1., None, float('nan')]}))
        self.assertEqual(fig.data[0].mode, 'lines+text')
        self.assertEqual(list(fig.data[0].text), ['1.0', '', ''])
        self.assertEqual(fig.data[0].textposition, 'top center')

    def test_auxiliary_labels_and_colour_links(self):
        primary = go.Scatter(y=[1], line_color='blue', legendgroup='a', meta=dict(role='metric', metric='value', group={}))
        reference = go.Scatter(y=[2], line_color='blue', legendgroup='a', meta=dict(role='reference', metric='value', group={}))
        chance = go.Scatter(y=[0], line_color='grey', meta=dict(role='chance'))
        plot = SimpleNamespace(style=d.PlotStyle(series=(d.SeriesStyle(role='metric', colour='red'),)),
                               point_labels=True, customise=None)
        fig = finish(plot, go.Figure([primary, reference, chance]), self.metrics)
        self.assertEqual(fig.data[1].line.color, 'red')
        self.assertIsNone(fig.data[1].texttemplate)
        self.assertIsNone(fig.data[2].texttemplate)
        self.assertEqual(fig.data[2].line.color, 'grey')

    def test_heatmap_fixed_bounds_midpoint_and_missing(self):
        plot = SimpleNamespace(heatmap_style=d.HeatmapStyle(show_scale=False, palette='RdBu', bounds=(-2, 8), midpoint=0), show_values=True, customise=None)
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
        plot = SimpleNamespace(style=d.PlotStyle(legend=False), y_axis=d.AxisStyle(label='', bounds=(1, 100), log=True), height=400, customise=None)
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

    def test_reuse_style_with_independent_axes_and_height(self):
        style = d.PlotStyle(line=d.LineStyle(shape='spline'), legend='top')
        first = self.bars(style=style, y_axis=d.AxisStyle(bounds=(0, 10)), height=400)
        second = self.bars(style=style, y_axis=d.AxisStyle(bounds=(0, 100)), height=600)
        a = first.figure_from_data(self.frame(), self.metrics)
        b = second.figure_from_data(self.frame(), self.metrics)
        self.assertEqual(tuple(a.layout.yaxis.range), (0, 10))
        self.assertEqual(tuple(b.layout.yaxis.range), (0, 100))
        self.assertEqual((a.layout.height, b.layout.height), (400, 600))
        self.assertEqual(style, d.PlotStyle(line=d.LineStyle(shape='spline'), legend='top'))

    def test_shapes_selectors_and_reference_stays_straight(self):
        for shape in ('linear', 'spline', 'hv', 'vh', 'hvh', 'vhv'):
            with self.subTest(shape=shape):
                primary = go.Scatter(y=[1], mode='lines+markers', legendgroup='a', meta=dict(role='metric', metric='value', group={'g': 'A'}))
                reference = go.Scatter(y=[2], mode='lines', legendgroup='a', meta=dict(role='reference', metric='value', group={'g': 'A'}))
                style = d.PlotStyle(line=d.LineStyle(shape=shape), series=(
                    d.SeriesStyle(metric='value', role='metric', group={'g': 'A'}, marker=d.MarkerStyle(show=False)),))
                fig = finish(SimpleNamespace(style=style, customise=None), go.Figure([primary, reference]))
                self.assertEqual(fig.data[0].line.shape, shape)
                self.assertEqual(fig.data[0].mode, 'lines')
                self.assertIsNone(fig.data[1].line.shape)
        with self.assertRaises(ValueError):
            d.LineStyle(shape='invalid')
        style = d.PlotStyle(series=(d.SeriesStyle(role='reference', line=d.LineStyle(shape='spline')),))
        fig = finish(SimpleNamespace(style=style, customise=None), go.Figure([reference]))
        self.assertEqual(fig.data[0].line.shape, 'spline')

    def test_switches_legends_and_rejected_old_forms(self):
        for setting in (None, False, 'top', 'bottom', 'left', 'right'):
            fig = finish(SimpleNamespace(style=d.PlotStyle(legend=setting), customise=None), go.Figure())
            self.assertEqual(fig.layout.showlegend, None if setting is None else setting is not False)
        for value in (True, 0, 'invalid'):
            with self.assertRaises((TypeError, ValueError)):
                d.PlotStyle(legend=value)
        for name in ('point_labels', 'stack_totals', 'show_values'):
            with self.assertRaises(TypeError):
                finish(SimpleNamespace(**{name: 1}, customise=None), go.Figure())
        for name in ('SeriesSelector', 'LegendStyle', 'BarLabels', 'StackTotals', 'PointLabels'):
            self.assertFalse(hasattr(d, name))
        with self.assertRaises(TypeError):
            d.PlotStyle(height=400)
        with self.assertRaises(TypeError):
            d.HeatmapStyle(show_values=True)
        with self.assertRaises(ValueError):
            self.bars(bar_labels=True).figure_from_data(self.frame(), self.metrics)
        for enabled in (False, True):
            fig = finish(SimpleNamespace(show_values=enabled, customise=None), go.Figure(go.Heatmap(z=[[1]])))
            self.assertEqual(fig.data[0].texttemplate is not None, enabled)
        plot = d.LinePlot('line', 'x', 'y', point_labels=False)
        fig = plot.figure_from_data(pl.DataFrame(dict(x=[1], y=[2])))
        self.assertIsNone(fig.data[0].texttemplate)

    def test_theme_colours_resolve_per_figure_and_survive_filtering(self):
        from unittest.mock import patch
        import plotly.io as pio
        style = d.PlotStyle(series=(d.SeriesStyle(group={'group': 'second'}, colour=d.ThemeColour(1)),))
        plot = self.bars(style=style)
        for streamlit in (False, True):
            with patch('duckndash.theme._in_streamlit', return_value=streamlit):
                template = 'streamlit' if streamlit else 'plotly'
                expected = pio.templates[template].layout.colorway[1]
                for frame in (self.frame(), self.frame().filter(pl.col('group') == 'second')):
                    trace = next(t for t in plot.figure_from_data(frame, self.metrics).data if t.meta['group']['group'] == 'second')
                    self.assertEqual(trace.marker.color, expected)
                line = d.LinePlot('line', 'x', 'y', style=d.PlotStyle(line=d.LineStyle(colour=d.ThemeColour(1))))
                fig = line.figure_from_data(pl.DataFrame(dict(x=[1], y=[2])))
                self.assertEqual(fig.data[0].line.color, expected)
                self.assertEqual(fig.data[0].marker.color, expected)
                plot.style = d.PlotStyle(palette=(d.ThemeColour(1), '#123456'))
                fig = plot.figure_from_data(self.frame(), self.metrics)
                self.assertEqual(fig.data[0].marker.color, expected)
                self.assertEqual(fig.data[1].marker.color, '#123456')
                plot.style = style
        self.assertEqual(style.series[0].colour, d.ThemeColour(1))
        for index in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                d.ThemeColour(index)

    def test_theme_neutrals_and_linked_reference_colours(self):
        from unittest.mock import patch
        from streamlit.elements.lib.streamlit_plotly_theme import FADED_TEXT_05
        from duckndash.theme import neutral_color, series_color
        with patch('duckndash.theme._in_streamlit', return_value=True):
            self.assertEqual(neutral_color(), FADED_TEXT_05)
            primary = go.Scatter(y=[1], legendgroup='a', meta=dict(role='metric', metric='value'))
            reference = go.Scatter(y=[2], legendgroup='a', meta=dict(role='reference', metric='value'))
            plot = SimpleNamespace(style=d.PlotStyle(series=(d.SeriesStyle(role='metric', colour=d.ThemeColour(2)),)), customise=None)
            fig = finish(plot, go.Figure([primary, reference]))
            self.assertEqual(fig.data[0].line.color, series_color(2))
            self.assertEqual(fig.data[1].line.color, series_color(2))
            self.assertEqual(fig.data[1].textfont.color, series_color(2))
            plot.customise = lambda fig: fig.update_traces(line_color='#abcdef')
            fig = finish(plot, go.Figure([primary, reference]))
            self.assertEqual(fig.data[0].line.color, '#abcdef')

    def test_rolling_spline_default_and_overrides(self):
        metrics = {
            'value': d.Metric('value', 'SUM(value)'),
            'rolling': d.RollingMetric('value', d.NumericWindow(2), name='rolling'),
        }
        frame = pl.DataFrame(dict(x=[1, 2, 3], value=[2., 4., 6.], rolling=[2., 3., 5.]))
        plot = d.XYPlot('trend', 'x', ('value', 'rolling'))
        fig = plot.figure_from_data(frame, metrics)
        self.assertIsNone(fig.data[0].line.shape)
        self.assertEqual(fig.data[1].line.shape, 'spline')
        self.assertEqual(fig.data[0].mode, 'lines+markers')
        self.assertEqual(fig.data[1].mode, 'lines')
        self.assertFalse(fig.data[1].connectgaps)
        self.assertEqual(list(fig.data[1].y), [2., 3., 5.])
        plot.point_labels = True
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].mode, 'lines+text')
        plot.point_labels = False
        plot.style = d.PlotStyle(marker=d.MarkerStyle(show=True))
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].mode, 'lines+markers')
        plot.style = d.PlotStyle(series=(d.SeriesStyle(metric='rolling', marker=d.MarkerStyle(show=True)),))
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].mode, 'lines+markers')
        plot.customise = lambda fig: fig.update_traces(mode='lines+markers')
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].mode, 'lines+markers')
        plot.customise = None
        plot.style = d.PlotStyle(line=d.LineStyle(width=3))
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].line.shape, 'spline')
        plot.style = d.PlotStyle(line=d.LineStyle(shape='linear'))
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].line.shape, 'linear')
        plot.style = d.PlotStyle(series=(d.SeriesStyle(metric='rolling', line=d.LineStyle(shape='hv')),))
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].line.shape, 'hv')
        plot.customise = lambda fig: fig.update_traces(line_shape='linear')
        self.assertEqual(plot.figure_from_data(frame, metrics).data[1].line.shape, 'linear')
        reference = go.Scatter(y=[3], meta=dict(role='reference', metric='rolling'))
        fig = finish(SimpleNamespace(customise=None), go.Figure(reference), metrics)
        self.assertIsNone(fig.data[0].line.shape)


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
            style = d.PlotStyle(palette=('red', 'blue'))
            plots = [d.XYPlot('xy', 'x', 'mean'), d.TimeSeriesPlot('time', 'day', 'mean', average_lines=True),
                     d.OneWayPlot('one', 'x', 'rows', y='mean', group_by='g', bins=d.BinSpec(n=2)), d.BarPlot('bar', 'g', 'rows'),
                     d.HistogramPlot('hist', 'x', group_by='g', marginal='box'), d.BoxPlot('box', 'x'),
                     d.HeatmapPlot('heat', 'g', 'x', 'mean', x_levels=('A', 'B'), y_bins=d.BinSpec(n=2)),
                     d.DoubleLiftPlot('lift', 'y', 'p', 'x', ranking='difference'),
                     d.ScatterPlot('scatter', 'x', 'y'), d.LinePlot('line', 'x', 'y'), d.ROCPlot('roc', 'y', 'p')]
            for plot in plots:
                with self.subTest(plot=plot.name):
                    plot.style = style
                    plot.height = 420
                    calls = []
                    plot.customise = lambda fig: (calls.append(fig), fig.update_layout(height=430))
                    if hasattr(plot, 'bar_labels'):
                        plot.bar_labels = 'inside_top'
                    if hasattr(plot, 'point_labels'):
                        plot.point_labels = True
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

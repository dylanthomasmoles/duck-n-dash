import unittest
from unittest.mock import patch
from types import SimpleNamespace
import polars as pl
import duckndash as d
from duckndash.theme import series_color, neutral_color


class OneWayLineStyleTests(unittest.TestCase):
    metrics = {name: SimpleNamespace(label=name, format='') for name in ('bar', 'a', 'b', 'c')}

    def figure(self, y=('a','b','c'), grouped=False, **kwargs):
        plot = d.OneWayPlot('O', 'x', 'bar', y=y, group_by='g' if grouped else (), **kwargs)
        frame = pl.DataFrame(dict(category=['X','Y','X','Y'], is_other=[False]*4,
            g=['B','B','A','A'], bar=[1.,2.,3.,4.], a=[1.,2.,3.,4.], b=[2.,3.,4.,5.], c=[3.,4.,5.,6.]))
        if not grouped:
            frame = frame.head(2).drop('g')
        return plot.figure_from_data(frame, self.metrics,
            bar_frame=frame.head(2).drop('g') if grouped and kwargs.get('shared_bars') else None)

    def test_ungrouped_multiple_and_single(self):
        fig = self.figure()
        lines = [t for t in fig.data if t.type == 'scatter']
        self.assertEqual([t.line.color for t in lines], [series_color(i) for i in range(3)])
        self.assertEqual([t.line.dash for t in lines], ['solid']*3)
        self.assertEqual([t.marker.symbol for t in lines], ['circle']*3)
        self.assertEqual(fig.data[0].marker.color, neutral_color())
        flipped = self.figure(series_style_by='group')
        self.assertEqual([t.line.dash for t in flipped.data if t.type=='scatter'], ['solid']*3)
        self.assertEqual([t.marker.symbol for t in flipped.data if t.type=='scatter'], ['circle']*3)
        self.assertEqual(self.figure(y=('a',)).data[0].marker.color, neutral_color())

    def test_group_metric_encodings_and_flip(self):
        for mode in ('metric','group'):
            fig = self.figure(grouped=True, series_style_by=mode)
            lines = [t for t in fig.data if t.type == 'scatter']
            for t in lines:
                group = ['A','B'].index(t.meta['group']['g'])
                metric = ['a','b','c'].index(t.meta['metric'])
                colour_index, style_index = (group,metric) if mode == 'metric' else (metric,group)
                self.assertEqual(t.line.color, series_color(colour_index))
                self.assertEqual(t.line.dash, ['solid','dash','dot'][style_index])
                self.assertEqual(t.marker.symbol, ['circle','square','diamond'][style_index])
            self.assertTrue(all(t.marker.color == neutral_color() for t in fig.data if t.type == 'bar'))
        fig = self.figure(y=('a',), grouped=True)
        for bar, line in zip(fig.data[::2],fig.data[1::2]):
            self.assertEqual(bar.marker.color, line.line.color)
            self.assertEqual(line.line.dash, 'solid')

    def test_overrides_and_neutral_bar_links(self):
        style = d.PlotStyle(palette=('red','green','blue'), series=(
            d.SeriesStyle(metric='a', colour='orange', marker=d.MarkerStyle(symbol='star')),
            d.SeriesStyle(metric='b', line=d.LineStyle(dash='longdash')),))
        fig = self.figure(style=style)
        self.assertEqual(fig.data[0].marker.color, neutral_color())
        self.assertEqual(fig.data[1].line.color, 'orange')
        self.assertEqual(fig.data[1].marker.symbol, 'star')
        self.assertEqual(fig.data[2].line.color, 'green')
        self.assertEqual(fig.data[2].line.dash, 'longdash')
        for mode in ('metric','group'):
            fig = self.figure(grouped=True, series_style_by=mode, style=d.PlotStyle(palette=('red','green','blue')))
            lines = [t for t in fig.data if t.type=='scatter']
            self.assertEqual([t.line.color for t in lines], ['red']*3+['green']*3 if mode=='metric' else ['red','green','blue']*2)
        style.series += (d.SeriesStyle(role='exposure',colour='black'),)
        self.assertEqual(self.figure(style=style).data[0].marker.color, 'black')
        fig = self.figure(y=('a',), grouped=True, style=d.PlotStyle(series=(d.SeriesStyle(metric='a',colour='red'),)))
        self.assertTrue(all(t.marker.color=='red' for t in fig.data if t.type=='bar'))
        fig = self.figure(grouped=True,shared_bars=True,style=style)
        self.assertEqual(fig.data[0].marker.color, 'black')

    def test_rolling_markers_callback_and_validation(self):
        metrics = dict(self.metrics, a=d.RollingMetric('bar', d.NumericWindow(2), name='a'))
        with patch.object(self,'metrics',metrics):
            fig = self.figure()
            self.assertEqual(fig.data[1].mode,'lines')
            self.assertEqual(fig.data[1].line.shape,'spline')
            fig = self.figure(style=d.PlotStyle(marker=d.MarkerStyle(show=True,symbol='star')))
            self.assertEqual(fig.data[1].mode,'lines+markers')
            self.assertEqual(fig.data[1].marker.symbol,'star')
        calls=[]
        fig=self.figure(customise=lambda fig: (calls.append(True),fig.update_traces(marker_symbol='star',selector={'type':'scatter'})))
        self.assertEqual(calls,[True])
        self.assertEqual(fig.data[1].marker.symbol,'star')
        with self.assertRaises(ValueError): self.figure(series_style_by='invalid')
        with self.assertRaises(ValueError): d.MarkerStyle(symbol='invalid')
        self.assertTrue(all(t.type=='bar' for t in self.figure(y=(),grouped=True).data))

    def test_theme_empty_missing_and_style_cycle(self):
        with patch('duckndash.theme._in_streamlit',return_value=True):
            fig=self.figure()
            self.assertEqual(fig.data[2].line.color,series_color(1))
        names=tuple(f'm{i}' for i in range(7))
        frame=pl.DataFrame(dict(category=['X'],is_other=[False],bar=[1],**{n:[1] for n in names}))
        metrics=dict(self.metrics,**{n:SimpleNamespace(label=n,format='') for n in names})
        frame=frame.with_columns(pl.lit('A').alias('g'))
        plot=d.OneWayPlot('O','x','bar',y=names,group_by='g')
        fig=plot.figure_from_data(frame,metrics)
        self.assertEqual(fig.data[1].line.dash,fig.data[7].line.dash)
        self.assertEqual(fig.data[1].marker.symbol,fig.data[7].marker.symbol)
        self.assertFalse(plot.figure_from_data(frame.clear(),metrics).data)

    def test_engine_rendering_and_missing_groups(self):
        source = pl.DataFrame(dict(x=['A','B','A','B'],g=['known','known',None,None],v=[1.,2.,3.,4.]))
        metrics = (d.Metric('bar','COUNT(*)'),d.Metric('a','AVG(v)'),d.Metric('b','SUM(v)'))
        with d.DuckDBEngine.from_frame(source,metrics) as engine:
            plot=d.OneWayPlot('O','x','bar',y=('a','b'),group_by='g')
            fig=plot.figure(engine)
            lines=[t for t in fig.data if t.type=='scatter']
            self.assertEqual([t.meta['group']['g'] for t in lines],['known','known',None,None])
            self.assertEqual(lines[0].line.color,lines[1].line.color)
            self.assertNotEqual(lines[0].line.color,lines[2].line.color)
            with patch('streamlit.plotly_chart') as chart:
                plot.render(engine)
            chart.assert_called_once()
            self.assertEqual([t.line.dash for t in chart.call_args.args[0].data if t.type=='scatter'],['solid','dash']*2)

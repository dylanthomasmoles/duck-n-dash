from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
import plotly.io as pio
from streamlit.testing.v1 import AppTest

import duckndash as d


class RunnerTests(unittest.TestCase):
    def test_configure_before_factory_and_render_or_accept_dashboard(self):
        events=[]
        dashboard=d.Dashboard('Example',d.Dataset('/not/read/until/render'),())
        def factory():
            events.append('factory');return dashboard
        with patch('streamlit.set_page_config',side_effect=lambda **kw: events.append(('page',kw))), \
             patch('streamlit.caption',side_effect=lambda text: events.append(('caption',text))), \
             patch.object(dashboard,'render',side_effect=lambda: events.append('render')):
            d.run(factory,page_title='Title',page_icon='📈',caption='Caption')
            self.assertEqual(events[0],('page',dict(page_title='Title',page_icon='📈',layout='wide')))
            self.assertEqual(events[1:], [('caption','Caption'),'factory','render'])
            events.clear();d.run(dashboard)
            self.assertEqual(events[0][1]['page_title'],'Example')
            self.assertEqual(events[0][1]['page_icon'],'🦆')
            self.assertEqual(events[-1],'render')

    def test_useful_expected_errors_and_concise_logged_unexpected_errors(self):
        def missing(): raise FileNotFoundError('source.parquet')
        def configuration(): raise ValueError('Unknown column: premium')
        def broken(): raise RuntimeError('internal detail')
        with patch('streamlit.set_page_config'),patch('streamlit.error') as error:
            d.run(missing,missing_data_message='Author missing-data message')
            error.assert_called_with('Author missing-data message')
            d.run(configuration)
            self.assertIn('Unknown column: premium',error.call_args.args[0])
            d.run(lambda: 'not a dashboard')
            self.assertIn('zero-argument factory',error.call_args.args[0])
            with self.assertLogs(level='ERROR') as logs: d.run(broken)
            self.assertIn('internal detail','\n'.join(logs.output))
            self.assertNotIn('internal detail',error.call_args.args[0])

    def test_streamlit_stop_rerun_flow_is_not_swallowed(self):
        from streamlit.runtime.scriptrunner import StopException, RerunException, RerunData
        with patch('streamlit.set_page_config'),patch('streamlit.error') as error:
            for exception in (StopException(),RerunException(RerunData())):
                def stop(): raise exception
                with self.assertRaises(type(exception)): d.run(stop)
            error.assert_not_called()

    def test_runner_preserves_widgets_and_expected_factory_errors_in_app(self):
        code='''
import duckndash as d
def build():
    return d.Dashboard('Runner',d.Dataset('data/quotes.parquet'),(d.metrics.Count('rows'),),
        filters=d.FilterGroup('product',d.Filter('product')),plots=(d.KPICard('Rows','rows'),))
d.run(build,caption='Author caption')
'''
        app=AppTest.from_string(code).run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        before=app.metric[0].value
        app.multiselect[0].set_value(['Home'])
        app.button(key='FormSubmitter:Runner:filter:product:form-Apply filters').click().run()
        self.assertNotEqual(app.metric[0].value,before)
        app.session_state['dashboard:Runner:engine'][1].close()
        bad=AppTest.from_string("import duckndash as d\ndef build(): raise ValueError('Bad author configuration')\nd.run(build)").run()
        self.assertFalse(bad.exception)
        self.assertIn('Bad author configuration',bad.error[0].value)


class ThemeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'facts.parquet'
        pl.DataFrame({'day':[__import__('datetime').date(2026,1,1)]*4,'g':['A','A','B','B'],
            'x':[1.,2.,3.,4.],'y':[0.,1.,0.,1.],'p':[.1,.8,.2,.9]}).write_parquet(self.path)
        self.engine=d.DuckDBEngine(d.Dataset(str(self.path)),(d.metrics.Count('rows'),d.metrics.Mean('mean','x')))

    def tearDown(self): self.engine.close();self.temp.cleanup()

    def test_native_fallback_and_coordinated_metadata(self):
        with patch('duckndash.theme._in_streamlit',return_value=False):
            plot=d.TimeSeriesPlot('Reference',y='mean',group_by='g',average_lines=True, x='day')
            figure=plot.figure(self.engine)
            primary=[t for t in figure.data if t.meta['role']=='metric']
            reference=[t for t in figure.data if t.meta['role']=='reference']
            for a,b in zip(primary,reference):
                self.assertEqual(a.line.color,b.line.color)
                self.assertEqual(a.meta['group'],b.meta['group'])
                self.assertEqual(a.meta['metric'],'mean')
            self.assertEqual(primary[0].line.color,pio.templates['plotly'].layout.colorway[0])
            one=d.OneWayPlot('One way','x','rows',y='mean',group_by='g')
            fig=one.figure(self.engine)
            for trace in fig.data:
                self.assertIn(trace.meta['role'],('metric','exposure'))
                peer=next(t for t in fig.data if t.legendgroup==trace.legendgroup and t.type!=trace.type)
                self.assertEqual(trace.marker.color if trace.type=='bar' else trace.line.color,
                                 peer.marker.color if peer.type=='bar' else peer.line.color)

    def test_streamlit_template_tokens_and_histogram_box_colour_links(self):
        with patch('duckndash.theme._in_streamlit',return_value=True):
            fig=d.HistogramPlot('Distribution','x',group_by='g',marginal='box').figure(self.engine)
            for trace in fig.data:
                self.assertIn(trace.marker.color,pio.templates['streamlit'].layout.colorway)
                peers=[t for t in fig.data if t.legendgroup==trace.legendgroup]
                self.assertTrue(all(t.marker.color==trace.marker.color for t in peers))
                self.assertEqual(trace.meta['source'],'x')
                self.assertEqual(set(trace.meta['group']),{'g'})

    def test_neutral_annotations_and_background_bar_contrast(self):
        with patch('duckndash.theme._in_streamlit', return_value=True):
            plot = d.TimeSeriesPlot('Events', 'day', 'mean',
                annotations=(d.DateAnnotation('2026-01-01', 'Event'),))
            figure = plot.figure(self.engine)
            self.assertEqual(figure.layout.annotations[0].font.color, "#31333f")
            self.assertEqual(figure.layout.shapes[0].line.color, '#737373')
            figure = d.OneWayPlot('One', 'x', 'rows', y='mean', group_by='g', shared_bars=True).figure(self.engine)
            bars = [trace for trace in figure.data if trace.type == 'bar']
            self.assertEqual(bars[0].marker.color, '#737373')
            self.assertEqual(bars[0].opacity, .65)
            figure = d.OneWayPlot('Grouped', 'x', 'rows', y='mean', group_by='g').figure(self.engine)
            self.assertTrue(all(trace.opacity == .65 for trace in figure.data if trace.type == 'bar'))

    def test_metadata_for_every_builtin_and_overrides_last(self):
        plots=(d.XYPlot('XY','x','mean'),d.BarPlot('bar','g','rows'),
               d.BoxPlot('box','x'),d.HeatmapPlot('heat','g','x','mean',x_levels=('A','B'),y_bins=d.BinSpec(n=2)),
               d.DoubleLiftPlot('lift','y','p','x',ranking='difference'),
               d.ScatterPlot('scatter','x','y'),d.LinePlot('line','x','y'),d.ROCPlot('ROC','y','p'))
        for plot in plots:
            with self.subTest(plot=plot.name):
                calls=[]
                plot.customise=lambda fig: (calls.append(True),fig.update_traces(line_color='#123456',selector={'type':'scatter'}))
                figure=plot.figure(self.engine)
                self.assertEqual(len(calls),1)
                for trace in figure.data:
                    self.assertEqual(set(('role','metric','source','group'))-set(trace.meta),set())
                    if trace.type=='scatter': self.assertEqual(trace.line.color,'#123456')


if __name__=='__main__': unittest.main()

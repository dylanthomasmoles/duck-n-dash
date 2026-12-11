from dataclasses import dataclass
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
import plotly.graph_objects as go
from streamlit.testing.v1 import AppTest

import duckndash as d


@dataclass
class CustomPlot(d.BasePlot):
    name: str
    title: str | None = None
    customise: object = None

    def data_requests(self, *, chart=True):
        return {'rows': d.operation('rows', ('x', 'y'))}

    def prepare_data(self, results, metrics):
        return results['rows']

    def figure_from_data(self, frame, metrics=None):
        figure = go.Figure(go.Scatter(x=frame['x'], y=frame['y']))
        figure.update_layout(title=self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure


class RowTests(unittest.TestCase):
    def test_public_plot_imports_remain_compatible(self):
        import duckndash.plots as plots
        from duckndash.base import BasePlot
        self.assertIs(BasePlot,d.BasePlot)
        for name in ('BasePlot','XYPlot','TimeSeriesPlot','OneWayPlot','BarPlot',
                     'HistogramPlot','BoxPlot','HeatmapPlot','DoubleLiftPlot',
                     'ScatterPlot','LinePlot','ROCPlot'):
            with self.subTest(name=name):
                self.assertIs(getattr(plots,name),getattr(d,name))
        import pickle
        # References serialized with the former plots.py module still resolve.
        self.assertIs(pickle.loads(b'cduckndash.plots\nTimeSeriesPlot\n.'),d.TimeSeriesPlot)
        self.assertIs(pickle.loads(b'cduckndash.base\nBasePlot\n.'),d.BasePlot)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'facts.parquet'
        pl.DataFrame(dict(x=[2,1,1,None,1],y=[20.,None,12.,40.,15.],g=['A','A','A','B','B'],
                          tie=[3,2,1,4,5],unused=['large']*5)).write_parquet(self.path)
        self.dataset=d.Dataset(str(self.path),columns=(d.Column('shift','y+1'),),
            post_filter_columns=(d.Column('relative','y/AVG(y) OVER()'),))

    def tearDown(self): self.temp.cleanup()

    def test_scatter_projects_and_keeps_duplicates_and_null_y(self):
        plot=d.ScatterPlot('rows','x',('y','shift'),group_by='g',hover_columns='tie')
        with d.DuckDBEngine(self.dataset) as e:
            frame=plot.data(e)
            self.assertEqual(frame.height,4)
            self.assertEqual(frame.columns,['x','y','shift','g','tie'])
            self.assertEqual(frame['x'].to_list().count(1),3)
            self.assertEqual(frame['y'].null_count(),1)
            fig=plot.figure(e)
            self.assertEqual(len(fig.data),4)
            self.assertTrue(all(t.mode=='markers' and t.connectgaps is False for t in fig.data))
            self.assertEqual(len(fig.data[0].customdata),3)
            with self.assertRaisesRegex(ValueError,'scoped'):
                plot.data(e,(d.Predicate('g','eq','A',scope='s'),))

    def test_line_sorting_ties_gaps_and_post_filter_values(self):
        plot=d.LinePlot('line','x','relative',group_by='g',order_by='tie')
        filters=(d.Predicate('g','eq','A'),)
        with d.DuckDBEngine(self.dataset) as e:
            frame=plot.data(e,filters)
            self.assertEqual(frame['tie'].to_list(),[1,2,3])
            self.assertEqual(frame['x'].to_list(),[1,1,2])
            self.assertEqual(frame['relative'].to_list(),[.75,None,1.25])
            fig=plot.figure(e,filters)
            self.assertEqual(fig.data[0].mode,'lines')
            self.assertFalse(fig.data[0].connectgaps)
            self.assertEqual(d.DataTable.from_plot('table',plot).data(e,filters).height,3)
            self.assertNotIn('unused',e.rows(('x','y')).columns)

    def test_custom_plot_prepared_frames_overrides_and_contract(self):
        with d.DuckDBEngine(self.dataset) as e:
            self.assertEqual(CustomPlot('Default title').figure(e).layout.title.text,'Default title')
            plot=CustomPlot('custom',customise=lambda fig: fig.update_layout(title='Author title'))
            self.assertEqual(plot.figure(e).layout.title.text,'Author title')
            with patch.object(e,'rows',side_effect=AssertionError('Prepared frame queried')):
                self.assertEqual(len(plot.figure_from_data(pl.DataFrame({'x':[1],'y':[2]})).data),1)
        dashboard=d.Dashboard('custom',self.dataset,(),plots=(d.PlotGroup('grid',plot),))
        self.assertIsInstance(dashboard.leaf_plots[0],d.BaseDisplay)
        with self.assertRaises(TypeError): d.Dashboard('invalid',self.dataset,(),plots=(object(),))

    def test_dataclass_extensions_controls_grids_and_hidden_queries(self):
        code=f'''
from dataclasses import dataclass
import streamlit as st
import duckndash as d
@dataclass
class Note(d.BaseDisplay):
    name: str
    message: object
    title: str | None = None
    def render_from_results(self, frame, results, metrics, *, key=None):
        assert frame is None and not results
        st.caption(self.message)

    def report_from_results(self, frame, results, metrics):
        return (d.ReportSection(self.name, 'text', self.message),)
message=d.Control('message','selectbox','First',options=('First','Second'))
d.Dashboard('Extensions',d.Dataset({str(self.path)!r}),(),
 controls=d.ControlGroup('text',message),
 plots=(d.PlotGroup('grid',(Note('note',message),d.ScatterPlot('scatter','x','y')),max_columns=2),)).render()
'''
        app=AppTest.from_string(code).run()
        self.assertFalse(app.exception)
        self.assertTrue(any(c.value=='First' for c in app.caption))
        app.selectbox[0].set_value('Second')
        app.button(key='FormSubmitter:Extensions:control:text:form-Apply settings').click().run()
        self.assertTrue(any(c.value=='Second' for c in app.caption))
        with patch.object(d.DuckDBEngine,'rows',side_effect=AssertionError('Hidden row plot queried')):
            app.multiselect(key='Extensions:plots').set_value(['note']).run()
        self.assertFalse(app.exception);self.assertFalse(app.get('plotly_chart'))
        with patch.object(d.DuckDBEngine, 'rows', side_effect=AssertionError('Hidden row plot queried')):
            app.button(key='Extensions:generate_report').click().run()
        self.assertFalse(app.error)
        self.assertIn(b'Second', app.session_state['dashboard:Extensions:engine:report'][1])
        app.session_state['dashboard:Extensions:engine'][1].close()


if __name__=='__main__': unittest.main()

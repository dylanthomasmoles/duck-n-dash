from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import unittest

import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.models import resolve_controls


class FillReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'facts.parquet'
        pl.DataFrame(dict(day=[date(2026,1,n) for n in (1,2,4,5,6,9)],
            g=['B','A','A','C','A','B'],quotes=[10,0,4,10,8,3],sales=[1,0,2,3,2,2])).write_parquet(self.path)
        self.ds=d.Dataset(str(self.path),time_column='day')
        self.metrics=(d.metrics.Sum('q','quotes',null_value=0),d.metrics.Count('rows',null_value=0),
            d.Metric('raw_count','COUNT(*)',null_value=0),d.Metric('zero_override','SUM(quotes)',null_value=0),
            d.metrics.Sum('all','quotes',null_value=0,fill='all'),d.metrics.Sum('sales','sales',null_value=0),
            d.Metric('unfilled','SUM(quotes)'),
            d.DerivedMetric('ratio','sales/NULLIF(q,0)',format='.1%'),
            d.DerivedMetric('override','sales/NULLIF(q,0)',null_value=7),
            d.DerivedMetric('override_all','sales/NULLIF(q,0)',null_value=7,fill='all'),
            d.Metric('picked','SUM(quotes)',scope='picked',null_value=-2),
            d.RollingMetric('q',d.CalendarWindow(periods=2),name='roll'),
            d.RollingMetric('rows',d.CalendarWindow(periods=2),name='roll_count'))
        self.spec=d.QuerySpec(('q','rows','all','unfilled','override','override_all'),grain='daily',group_by=('g',),
            start=date(2026,1,1),end=date(2026,1,8))

    def tearDown(self): self.temp.cleanup()

    def a(self, frame): return frame.filter(pl.col('g')=='A')

    def test_activity_default_real_zeros_interior_gaps_count_and_explicit_all(self):
        with d.DuckDBEngine(self.ds,self.metrics) as e:
            f=self.a(e.query(replace(self.spec,metrics=self.spec.metrics+('raw_count',))))
            self.assertEqual(f['q'].to_list(),[None,0,0,4,0,8,None,None])
            self.assertEqual(f['rows'].to_list(),[None,1,0,1,0,1,None,None])
            self.assertEqual(f['raw_count'].to_list(),f['rows'].to_list())
            self.assertEqual(f['all'].to_list(),[0,0,0,4,0,8,0,0])
            self.assertEqual(f['unfilled'].to_list(),[None,0,None,4,None,8,None,None])
            self.assertEqual(f['override'].to_list(),[None,7,7,.5,7,.25,None,None])
            self.assertEqual(f['override_all'].to_list(),[7,7,7,.5,7,.25,7,7])

    def test_explicit_metric_nulls_nonzero_replacements_and_non_temporal_values(self):
        with d.DuckDBEngine(self.ds,tuple(replace(m,null_value=None) if m.name in ('q','rows') else m for m in self.metrics)) as e:
            f=self.a(e.query(replace(self.spec,metrics=self.spec.metrics+('zero_override',))))
            self.assertEqual(f['q'].to_list(),[None,0,None,4,None,8,None,None])
            self.assertEqual(f['rows'].to_list(),[None,1,None,1,None,1,None,None])
            self.assertEqual(f['zero_override'].to_list(),[None,0,0,4,0,8,None,None])
            self.assertEqual(f['override'][2],7)
            self.assertIsNone(f['override'][6])
            total=e.query(d.QuerySpec(('override','rows'),filters=(d.Predicate('g','eq','absent'),)))
            self.assertEqual(total['override'][0],7);self.assertEqual(total['rows'][0],0)

    def test_shared_activity_ignores_scopes_and_no_reporting_activity(self):
        with d.DuckDBEngine(self.ds,self.metrics) as e:
            q=replace(self.spec,metrics=('q','rows','all','picked'),start=date(2026,1,2),end=date(2026,1,7),
                      filters=(d.Predicate('g','eq','absent',scope='picked'),))
            frame=e.query(q);a=self.a(frame);b=frame.filter(pl.col('g')=='B')
            self.assertEqual(a['picked'].to_list(),[-2]*5+[None])
            self.assertEqual(b['q'].null_count(),6);self.assertEqual(b['rows'].null_count(),6)
            self.assertEqual(b['all'].to_list(),[0]*6)
            empty=e.query(replace(q,group_by=(),filters=(d.Predicate('g','in',()),)))
            self.assertEqual(empty['rows'].null_count(),6)
            self.assertEqual(empty['all'].to_list(),[0]*6)

    def test_rolling_tail_history_inheritance_and_override(self):
        metrics=self.metrics+(d.RollingMetric('all',d.CalendarWindow(periods=2),name='inherit'),
            d.RollingMetric('all',d.CalendarWindow(periods=2),name='restricted',fill='activity'),)
        with d.DuckDBEngine(self.ds,metrics) as e:
            q=replace(self.spec,metrics=('roll','roll_count','inherit','restricted'))
            a=self.a(e.query(q))
            self.assertEqual(a['roll'].to_list(),[None,0,0,2,2,4,None,None])
            self.assertEqual(a['roll_count'].to_list(),[None,1,.5,.5,.5,.5,None,None])
            self.assertEqual(a['inherit'][-1],0);self.assertIsNone(a['restricted'][-1])
            history=e.query(replace(q,start=date(2026,1,7),end=date(2026,1,7)))
            self.assertIsNone(self.a(history)['roll'][0])  # no reporting activity
            self.assertEqual(self.a(history)['inherit'][0],4)  # all retains rolling history
            self.assertEqual(e.metrics['inherit'].fill,'all')
            self.assertEqual(e.metrics['restricted'].fill,'activity')

    def test_rolling_average_activity_masks_ends_without_losing_history(self):
        metrics=(d.metrics.Mean('price','quotes'),
            d.RollingMetric('price',d.CalendarWindow(periods=3),name='average'),
            d.RollingMetric('price',d.CalendarWindow(periods=3),name='average_all',fill='all'),
            d.DerivedMetric('adjusted','average+1',null_value=-1))
        with d.DuckDBEngine(self.ds,metrics) as e:
            q=replace(self.spec,metrics=('average','average_all','adjusted'))
            a=self.a(e.query(q))
            # Jan 6 includes Jan 4 history; Jan 7 still has window data but no activity.
            self.assertEqual(a['average'].to_list(),[None,0,0,2,4,6,None,None])
            self.assertEqual(a['average_all'].to_list(),[None,0,0,2,4,6,8,8])
            self.assertIsNone(a['adjusted'][0]);self.assertIsNone(a['adjusted'][-2])
            reporting=self.a(e.query(replace(q,start=date(2026,1,6))))
            self.assertEqual(reporting['average'][0],6)  # pre-reporting history still counts
            scoped=self.a(e.query(replace(q,filters=(d.Predicate('day','range',
                (date(2026,1,6),date(2026,1,8))),))))
            self.assertEqual(scoped['average'].to_list(),[6,None,None])

    def test_mean_final_source_periods_include_fills_exclude_nulls_and_ratios(self):
        with d.DuckDBEngine(self.ds,self.metrics) as e:
            q=replace(self.spec,metrics=('q','all','unfilled','override','ratio'))
            a=self.a(e.time_series_averages(q,modes='mean')).row(0,named=True)
            self.assertAlmostEqual(a['q'],12/5);self.assertAlmostEqual(a['all'],12/8)
            self.assertEqual(a['unfilled'],4)
            self.assertAlmostEqual(a['override'],21.75/5)
            self.assertAlmostEqual(a['ratio'],.375)
            overall=self.a(e.time_series_averages(q,modes='overall')).row(0,named=True)
            self.assertEqual(overall['q'],12);self.assertAlmostEqual(overall['ratio'],1/3)
            mixed=self.a(e.time_series_averages(q,modes={'q':'mean','ratio':'overall'}))
            self.assertEqual(mixed.columns,['g','q','ratio'])
            self.assertAlmostEqual(mixed['q'][0],12/5);self.assertAlmostEqual(mixed['ratio'][0],1/3)

    def test_rolling_source_reference_fill_and_derived_dependencies(self):
        metrics=self.metrics+(d.RollingMetric('q',d.CalendarWindow(periods=2),name='override_roll',fill='all'),
            d.DerivedMetric('combined','roll + q',null_value=9,fill='all'),)
        with d.DuckDBEngine(self.ds,metrics) as e:
            before=dict(e.metrics)
            q=replace(self.spec,metrics=('override_roll','combined'))
            mean=self.a(e.time_series_averages(q,modes='mean'))
            self.assertEqual(mean['override_roll'][0],12/5)
            self.assertEqual(mean['combined'][0],69/8)  # source expression 2*q, not rolling points
            overall=self.a(e.time_series_averages(q))
            self.assertEqual(overall['combined'][0],24)
            self.assertEqual(e.metrics,before)

    def test_partial_buckets_grain_cache_reuse_and_fill_cache_sensitivity(self):
        with d.DuckDBEngine(self.ds,self.metrics) as e:
            q=replace(self.spec,metrics=('q','ratio'))
            overall=e.time_series_averages(q);cache=len(e._cache)
            weekly=replace(q,grain='weekly')
            assert_frame_equal(overall,e.time_series_averages(weekly));self.assertEqual(cache,len(e._cache))
            daily=self.a(e.time_series_averages(q,modes='mean'))
            week=self.a(e.time_series_averages(weekly,modes='mean'))
            self.assertAlmostEqual(daily['q'][0],12/5);self.assertEqual(week['q'][0],6)
            changed=tuple(replace(m,fill='all') if m.name=='q' else m for m in self.metrics)
            e.set_metrics(changed)
            self.assertAlmostEqual(self.a(e.time_series_averages(q,modes='mean'))['q'][0],12/8)
            partial=replace(q,start=date(2026,1,3),end=date(2026,1,5),grain='weekly')
            self.assertEqual(self.a(e.time_series_averages(partial,modes='mean'))['q'][0],2)

    def test_no_intermediate_fills_and_post_filter_populations(self):
        metrics=self.metrics+(d.DerivedMetric('plus','q+1',null_value=9),d.metrics.Mean('rel','relative'))
        ds=replace(self.ds,post_filter_columns=(d.Column('relative','quotes/NULLIF(SUM(quotes) OVER(),0)'),))
        with d.DuckDBEngine(ds,metrics) as e:
            q=replace(self.spec,metrics=('plus','roll','rel'),filters=(d.Predicate('g','eq','A'),))
            f=e.query(q)
            self.assertEqual(f['plus'].to_list(),[None,1,9,5,9,9,None,None])
            self.assertIsNone(f['roll'][-2])
            tail=e.query(replace(q,start=date(2026,1,7),end=date(2026,1,7)))
            self.assertEqual(tail.height,1)
            self.assertIsNone(tail['roll'][0])  # group remains, but activity masks its output
            self.assertIsNone(tail['rel'][0])
            self.assertAlmostEqual(e.time_series_averages(q,modes={'rel':'overall'})['rel'][0],1/3)

    def test_null_group_alignment_empty_mapping_and_invalid_modes(self):
        data=pl.read_parquet(self.path).with_columns(pl.when(pl.col('g')=='C').then(None).otherwise(pl.col('g')).alias('g'))
        data.write_parquet(self.path)
        ds=replace(self.ds,columns=(d.Column('first_bucket','g'),d.Column('last_bucket','g')))
        with d.DuckDBEngine(ds,self.metrics) as e:
            q=replace(self.spec,metrics=('q','ratio'))
            frame=e.time_series_averages(q,modes={'q':'mean','ratio':'overall'})
            self.assertEqual(frame.height,3);self.assertEqual(frame['g'].null_count(),1)
            self.assertEqual(e.time_series_averages(replace(q,group_by=('first_bucket','last_bucket')),modes='mean').height,3)
            self.assertEqual(e.time_series_averages(q,modes={}).columns,['g'])
            for modes in ('bad',{'absent':'mean'},{'q':'bad'}):
                with self.assertRaises(ValueError):e.time_series_averages(q,modes=modes)
                with self.assertRaises(ValueError):d.TimeSeriesPlot('bad',y=('q','ratio'),average_lines=modes)
        with self.assertRaises(ValueError):d.Metric('bad','COUNT(*)',fill='bad')
        with self.assertRaises(ValueError):d.RollingMetric('q',fill='bad')

    def test_inward_labels_mapping_prepared_frames_and_overrides(self):
        with d.DuckDBEngine(self.ds,self.metrics) as e:
            q=replace(self.spec,metrics=('roll','ratio'))
            plot=d.TimeSeriesPlot('Sources',x='day',y=q.metrics,start=q.start,end=q.end,group_by='g',
                                 average_lines={'roll':'mean','ratio':'overall'})
            f=plot.data(e)
            with self.assertRaisesRegex(ValueError,'average_frame'):plot.figure_from_data(f,e.metrics)
            fig=plot.figure(e)
            for ref in (t for t in fig.data if t.meta['role']=='reference'):
                self.assertEqual(ref.textposition,'top left')
                peer=next(t for t in fig.data if t.legendgroup==ref.legendgroup and t.meta['role']=='metric')
                self.assertEqual(ref.line.color,peer.line.color);self.assertFalse(ref.showlegend)
                self.assertIn('source',ref.hovertemplate)
            selected=d.TimeSeriesPlot('One',y=('q','ratio'),average_lines={'q':'mean'}).figure(e)
            self.assertEqual(len(selected.data),3)
            plot.customise=lambda fig: fig.update_layout(title='Author')
            self.assertEqual(plot.figure(e).layout.title.text,'Author')

    def test_intraday_activity_and_mean_source(self):
        origin=datetime(2026,1,1)
        pl.DataFrame({'ts':[origin+timedelta(seconds=n) for n in (0,1,3)],'g':['B','A','A'],'q':[2,0,4]}).write_parquet(self.path)
        with d.DuckDBEngine(d.Dataset(str(self.path),time_column='ts'),
                (d.metrics.Sum('q','q'),d.RollingMetric('q',d.DurationWindow(seconds=2),name='duration'))) as e:
            q=d.QuerySpec(('q',),grain='second',group_by=('g',),start=origin,end=origin+timedelta(seconds=4))
            self.assertEqual(self.a(e.query(q))['q'].to_list(),[None,0,None,4,None])
            self.assertAlmostEqual(self.a(e.time_series_averages(q,modes='mean'))['q'][0],2)
            rolling=replace(q,metrics=('duration',))
            self.assertIsNone(self.a(e.query(rolling))['duration'][-1])
            self.assertAlmostEqual(self.a(e.time_series_averages(rolling,modes='mean'))['duration'][0],2)

    def test_controls_helpers_and_session_isolation(self):
        fill=d.Control('fill','selectbox','activity',options=('activity','all'))
        defs=(d.metrics.Count('rows',fill=fill),d.RollingMetric('rows',name='roll'))
        resolved=resolve_controls(defs,{'fill':'all'})
        with d.DuckDBEngine(self.ds,resolved) as a,d.DuckDBEngine(self.ds,self.metrics) as b:
            self.assertEqual(a.metrics['roll'].fill,'all')
            self.assertEqual(b.metrics['q'].fill,'activity')
        for helper,args in ((d.metrics.Sum,('x','quotes')),(d.metrics.Mean,('x','quotes'))):
            self.assertEqual(helper(*args,fill='all').fill,'all')
        self.assertEqual(d.metrics.model.Accuracy('a',actual='sales',prediction='quotes',fill='all').fill,'all')
        self.assertEqual(d.metrics.model.BrierScore('b',actual='sales',prediction='quotes',fill='all').fill,'all')
        code=f'''
import duckndash as d
f=d.Control('fill','selectbox','activity',options=('activity','all'))
m=d.Control('mode','selectbox','mean',options=('mean','overall'))
d.Dashboard('Fill UI',d.Dataset({str(self.path)!r},time_column='day'),(d.metrics.Sum('q','quotes',fill=f),),
 controls=d.ControlGroup('settings',(f,m)),plots=(d.TimeSeriesPlot('Q',y='q',average_lines=m),)).render()
'''
        app=AppTest.from_string(code).run();self.assertFalse(app.exception)
        app.selectbox[0].set_value('all');app.selectbox[1].set_value('overall')
        app.button(key='FormSubmitter:Fill UI:control:settings:form-Apply settings').click().run()
        self.assertFalse(app.exception)
        app.session_state['dashboard:Fill UI:engine'][1].close()


if __name__=='__main__': unittest.main()

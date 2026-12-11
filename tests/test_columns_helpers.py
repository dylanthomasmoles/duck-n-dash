from dataclasses import replace
from datetime import date
from pathlib import Path
import tempfile
import unittest

import polars as pl
from polars.testing import assert_frame_equal

import duckndash as d
from duckndash import metrics as m


class ColumnTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'facts.parquet'
        pl.DataFrame(dict(day=[date(2026,1,1),date(2026,1,1),date(2026,1,2),date(2026,1,2)],
                          insurer=['A','B','A','B'], price=[10.,20.,40.,30.],
                          tier=[1,1,2,2], actual=[0,1,1,None], prediction=[.2,.5,.8,None])).write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path),
            columns=(d.Column('error','actual - prediction'),d.Column('squared_error','error * error')),
            post_filter_columns=(d.Column('relative','price / AVG(price) OVER ()'),
                                 d.Column('rank','RANK() OVER (PARTITION BY day, tier ORDER BY price)'),
                                 d.Column('double_relative','2*relative')))
        self.metrics = (m.Count('rows'),m.Sum('total','price'),m.Mean('relative_mean','relative'),
                        m.Mean('rank_mean','rank',scope='competitor'),
                        d.DerivedMetric('derived','relative_mean * 2'))

    def tearDown(self):
        self.temp.cleanup()

    def test_shared_filters_then_columns_then_scopes_and_cache(self):
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            spec=d.QuerySpec(('relative_mean','rank_mean'),filters=(d.Predicate('insurer','eq','A',scope='competitor'),))
            row=e.query(spec).row(0,named=True)
            self.assertEqual(row['relative_mean'],1.)
            self.assertEqual(row['rank_mean'],1.5)
            filtered=replace(spec,filters=spec.filters+(d.Predicate('tier','eq',2),))
            self.assertEqual(e.query(filtered)['rank_mean'][0],2.)
            self.assertEqual(e.query(filtered)['relative_mean'][0],1.)
            smaller=replace(spec,filters=(d.Predicate('insurer','eq','A'),))
            self.assertEqual(e.query(smaller)['rank_mean'][0],1.)
            assert_frame_equal(e.query(spec),e.query(spec))
            bounds=e.filter_options('squared_error','range')
            self.assertAlmostEqual(bounds[0],.04);self.assertEqual(bounds[1],.25)

    def test_order_dependencies_and_collision_errors(self):
        for definitions in ((d.Column('later','missing+1'),), (d.Column('price','1'),),
                            (d.Column('PRICE','1'),), (d.Column('first','last+1'),d.Column('last','1'))):
            with self.subTest(definitions=definitions), self.assertRaises(ValueError):
                d.DuckDBEngine(replace(self.dataset,columns=definitions))
        with self.assertRaises(ValueError):
            d.Dataset(str(self.path), columns=(d.Column('a','1'),),post_filter_columns=(d.Column('A','2'),))
        with self.assertRaises(ValueError): d.Column('__de_internal','1')
        with d.DuckDBEngine(self.dataset) as e:
            self.assertIn('double_relative',e.schema())

    def test_post_columns_cannot_filter_or_roll_even_indirectly(self):
        metrics=self.metrics+(d.RollingMetric('derived',d.CalendarWindow(periods=2),name='bad'),)
        with d.DuckDBEngine(self.dataset,metrics) as e:
            for scope in (None,'competitor'):
                with self.assertRaisesRegex(ValueError,'cannot be used as a filter'):
                    e.query(d.QuerySpec(('rows',),filters=(d.Predicate('relative','eq',1,scope=scope),)))
            with self.assertRaisesRegex(ValueError,'cannot be used as a filter'): e.filter_options('rank')
            with self.assertRaisesRegex(ValueError,'rolling inputs'):
                e.query(d.QuerySpec(('bad',),grain='daily', x='day'))

    def test_reporting_population_does_not_cut_rolling_history(self):
        metrics=self.metrics+(d.RollingMetric('total',d.CalendarWindow(periods=2),name='rolling'),)
        with d.DuckDBEngine(self.dataset,metrics) as e:
            q=d.QuerySpec(('rolling','relative_mean'),grain='daily',start=date(2026,1,2),end=date(2026,1,2), x='day')
            row=e.query(q).row(0,named=True)
            self.assertEqual(row['rolling'],50.)
            self.assertEqual(row['relative_mean'],1.)
            scoped=replace(q,metrics=('rank_mean',),filters=(d.Predicate('insurer','eq','A',scope='competitor'),))
            self.assertEqual(e.query(scoped)['rank_mean'][0],2.)
            self.assertEqual(e.time_series_averages(scoped)['rank_mean'][0],2.)
            predicate=replace(q,start=None,end=None,filters=(d.Predicate('day','range',(date(2026,1,2),date(2026,1,2))),))
            row=e.query(predicate).row(0,named=True)
            self.assertEqual(row['rolling'],70.)
            self.assertEqual(row['relative_mean'],1.)

    def test_all_aggregate_and_distribution_paths_consume_stages(self):
        filters=(d.Predicate('tier','eq',2),)
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            one=e.one_way('rank','rows',('relative_mean',),filters=filters)
            self.assertEqual(one['rows'].sum(),2)
            self.assertEqual(e.histogram('relative',filters=filters)['count'].sum(),2)
            self.assertEqual(e.box_summary('relative',filters=filters)['median'][0],1.)
            heat=e.heatmap('rank','insurer','rows',rank_by='rows',filters=filters)
            self.assertEqual(heat['rows'].sum(),2)
            scenario=e.scenario_table('insurer','B',('relative_mean',),filters=filters)
            self.assertAlmostEqual(scenario['scenario_value'][0],40/35)
            lift=e.double_lift('actual','prediction','relative',ranking='difference',filters=filters)
            self.assertEqual(lift.diagnostics['eligible_rows'],1)

    def test_filtered_bins_and_separate_engines(self):
        bins=d.BinSpec(n=2,lower_quantile=0,upper_quantile=1)
        with d.DuckDBEngine(self.dataset,self.metrics) as a, d.DuckDBEngine(self.dataset,self.metrics) as b:
            a_hist=a.histogram('relative')
            small=a.histogram('relative',filters=(d.Predicate('tier','eq',2),))
            self.assertNotEqual(a_hist['bin_left'].to_list(),small['bin_left'].to_list())
            assert_frame_equal(a_hist,b.histogram('relative'))
            self.assertEqual(a.bin_edges('price',bins),b.bin_edges('price',bins))
            a.dataset=replace(self.dataset,post_filter_columns=(d.Column('relative','2*price/AVG(price) OVER()'),))
            self.assertEqual(a.query(d.QuerySpec(('relative_mean',)))['relative_mean'][0],2.)
            self.assertEqual(b.query(d.QuerySpec(('relative_mean',)))['relative_mean'][0],1.)

    def test_numeric_history_and_static_filter_prohibition(self):
        with d.DuckDBEngine(self.dataset,self.metrics+(d.RollingMetric('total',d.NumericWindow(15),name='roll'),)) as e:
            row=e.query(d.QuerySpec(('roll','relative_mean'),x='price',
                filters=(d.Predicate('price','range',(30,30)),))).row(0,named=True)
            self.assertEqual(row['roll'],25.)  # Mean of 20 and 30, despite reporting only x=30.
            self.assertEqual(row['relative_mean'],1.)
            for display in (d.HistogramPlot('bad','price',filters=(d.Predicate('rank','eq',1),)),
                            d.XYPlot('bad',x='insurer',y='rows',filters=(d.Predicate('rank','eq',1,scope='competitor'),))):
                with self.assertRaisesRegex(ValueError,'cannot be used as a filter'): display.data(e)

    def test_post_column_metadata_and_rolling_group_prohibition(self):
        dataset=replace(self.dataset,post_filter_columns=self.dataset.post_filter_columns+(d.Column('report_day','day'),))
        with d.DuckDBEngine(dataset,self.metrics+(d.RollingMetric('total',name='roll'),)) as e:
            plot=d.TimeSeriesPlot('Post date',x='report_day',y='relative_mean',
                                 annotations=(d.DateAnnotation('2026-01-01','Marker'),))
            self.assertEqual(plot.data(e).height,2)
            self.assertEqual(len(plot.figure(e).layout.shapes),1)
            self.assertTrue(e.bin_edges('relative',d.BinSpec(n=2)))
            with self.assertRaisesRegex(ValueError,'rolling inputs'):
                e.query(d.QuerySpec(('roll',),grain='daily',group_by=('rank',), x='day'))

    def test_dashboard_routes_metric_scopes_away_from_distributions(self):
        from streamlit.testing.v1 import AppTest
        code=f'''
import duckndash as d
d.Dashboard('Scopes and rows',d.Dataset({str(self.path)!r},post_filter_columns=(d.Column('rank','RANK() OVER(ORDER BY price)'),)),
    (d.metrics.Mean('rank','rank',scope='chosen'),),
    filters=d.FilterGroup('chosen',d.Filter('insurer','selectbox',default='A',scope='chosen')),
    plots=(d.KPICard('rank','rank'),d.BoxPlot('box','price'))).render()
'''
        app=AppTest.from_string(code).run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        self.assertEqual(len(app.get('plotly_chart')),1)
        app.session_state['dashboard:Scopes and rows:engine'][1].close()


class HelperTests(unittest.TestCase):
    def test_helpers_match_explicit_sql_nulls_scopes_and_quoted_columns(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'facts.parquet'
            pl.DataFrame({'a"b':[1.,None,3.,4.],'p':[.5,.9,None,.1],'y':[1,0,1,None], 'g':['A','B','A','B']}).write_parquet(path)
            defs=(m.Count('rows'),m.Count('known','a"b'),m.Sum('total','a"b'),m.Mean('mean','a"b'),
                  m.model.BrierScore('brier',actual='y',prediction='p',scope='s'),
                  m.model.Accuracy('accuracy',actual='y',prediction='p',threshold=.5),
                  d.Metric('manual','AVG(POWER(p-y,2)) FILTER (WHERE y IS NOT NULL AND p IS NOT NULL)',scope='s'),
                  d.DerivedMetric('ratio','total / NULLIF(known,0)'))
            with d.DuckDBEngine(d.Dataset(str(path)),defs) as e:
                r=e.query(d.QuerySpec(tuple(m.name for m in defs),filters=(d.Predicate('g','eq','A',scope='s'),))).row(0,named=True)
                self.assertEqual((r['rows'],r['known'],r['total'],r['mean'],r['accuracy']),(4,3,8.,8/3,.5))
                self.assertEqual(r['brier'],r['manual'])
                self.assertEqual(r['brier'],.25)
                self.assertEqual(r['ratio'],8/3)
                empty=e.query(d.QuerySpec(('total','mean','rows'),filters=(d.Predicate('g','eq','missing'),)))
                self.assertIsNone(empty['total'][0]);self.assertIsNone(empty['mean'][0]);self.assertEqual(empty['rows'][0],0)
        self.assertEqual(m.model.Accuracy('a',actual='y',prediction='p').format,'.1%')
        self.assertEqual(m.model.BrierScore('b',actual='y',prediction='p',format='.2f').format,'.2f')
        for invalid in (-.1,1.1,float('nan'),True):
            with self.assertRaises(ValueError): m.model.Accuracy('a',actual='y',prediction='p',threshold=invalid)


if __name__=='__main__': unittest.main()

"""Explicit query axes, independent of any dataset-wide date preference."""
from dataclasses import replace
from datetime import date
from pathlib import Path
import tempfile
import unittest

import polars as pl
from polars.testing import assert_frame_equal
import duckndash as d


class ExplicitAxisTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'facts.parquet'
        pl.DataFrame({'quote_date':[date(2026,1,n) for n in (1,2,4)],
                      'settlement_date':[date(2026,1,n) for n in (3,3,5)],
                      'premium':[10,20,30]}).write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path),post_filter_columns=(
            d.Column('share','premium / SUM(premium) OVER ()'),))
        self.metrics=(d.Metric('premium','SUM(premium)'),d.Metric('share','AVG(share)'),
                      d.RollingMetric('premium',d.CalendarWindow(periods=2),name='rolling'))

    def tearDown(self): self.temp.cleanup()

    def test_axis_and_bounds_validation(self):
        with self.assertRaises(TypeError): d.Dataset(str(self.path),time_column='quote_date')
        with self.assertRaises(TypeError): d.TimeSeriesPlot('Missing',y='premium')
        for axis in (None,'',' '):
            with self.assertRaisesRegex(ValueError,'explicit x'):
                d.TimeSeriesPlot('Missing',x=axis,y='premium')
            with self.assertRaisesRegex(ValueError,'explicit x'):
                d.QuerySpec(('premium',),grain='daily',x=axis)
        for bounds in ({'start':date(2026,1,1)},{'end':date(2026,1,2)}):
            for axis in (None,'quote_date'):
                with self.assertRaisesRegex(ValueError,'range Predicate'):
                    d.QuerySpec(('premium',),x=axis,**bounds)
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            self.assertEqual(e.query(d.QuerySpec(('premium',)))['premium'][0],60)
            with self.assertRaisesRegex(ValueError,'explicit x'):
                e.time_series_bounds(d.QuerySpec(('premium',)))
            with self.assertRaisesRegex(ValueError,'date/timestamp'):
                e.query(d.QuerySpec(('rolling',),x='premium',grain='daily'))

    def test_two_axes_cache_references_and_figures(self):
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            q=d.QuerySpec(('premium',),x='quote_date',grain='daily')
            other=replace(q,x='settlement_date')
            a=e.query(q);b=e.query(other)
            self.assertEqual(a['premium'].to_list(),[10,20,30])
            self.assertEqual(b['premium'].to_list(),[30,30])
            self.assertEqual(e.time_series_averages(q,modes='mean')['premium'][0],20)
            self.assertEqual(e.time_series_averages(other,modes='mean')['premium'][0],30)
            for spec in (q,other):
                plot=d.TimeSeriesPlot('Explicit',x=spec.x,y='premium',average_lines='mean',
                    annotations=d.DateAnnotation(date(2026,1,3),'Marker'))
                assert_frame_equal(plot.data(e),e.query(spec))
                figure=plot.figure(e)
                self.assertEqual(sum(shape.type == "line" for shape in figure.layout.shapes),1)
                reference=next(t for t in figure.data if t.meta['role']=='reference')
                self.assertEqual(reference.y[0],20 if spec.x=='quote_date' else 30)
            assert_frame_equal(e.query(q),a)
            assert_frame_equal(e.query(other),b)

    def test_overall_predicate_filters_before_post_filter_columns(self):
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            q=d.QuerySpec(('premium','share'),filters=(d.Predicate('quote_date','range',
                (date(2026,1,1),date(2026,1,2))),))
            f=e.query(q)
            self.assertEqual(f.columns,['premium','share'])
            self.assertEqual(f.height,1)
            self.assertEqual(f['premium'][0],30)
            self.assertEqual(f['share'][0],.5)
            other=replace(q,filters=(d.Predicate('settlement_date','range',
                (date(2026,1,5),date(2026,1,5))),))
            self.assertEqual(e.query(other).row(0),(30,1))

    def test_reporting_history_and_population_staging_follow_explicit_axis(self):
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            q=d.QuerySpec(('rolling','share'),x='quote_date',grain='daily',
                start=date(2026,1,2),end=date(2026,1,2))
            self.assertEqual(e.query(q).row(0),(date(2026,1,2),15,1))
            filtered=replace(q,start=None,end=None,filters=(d.Predicate('quote_date','range',
                (date(2026,1,2),date(2026,1,2))),))
            self.assertEqual(e.query(filtered).row(0),(date(2026,1,2),20,1))
            settlement=d.QuerySpec(('rolling',),x='settlement_date',grain='daily')
            self.assertEqual(e.query(settlement)['rolling'].to_list(),[30,30])

    def test_date_filter_does_not_select_or_replace_the_axis(self):
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            filters=(d.Predicate('settlement_date','range',(date(2026,1,3),date(2026,1,3))),)
            quote=d.QuerySpec(('premium',),x='quote_date',grain='daily',filters=filters)
            settlement=replace(quote,x='settlement_date')
            self.assertEqual(e.query(quote)['premium'].to_list(),[10,20])
            self.assertEqual(e.query(settlement)['premium'].to_list(),[30])
            overall=e.query(d.QuerySpec(('premium',),filters=filters))
            self.assertEqual(overall.row(0),(30,))


if __name__=='__main__': unittest.main()

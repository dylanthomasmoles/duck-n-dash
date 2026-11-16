"""General calendar rolling rates, independent of dataset dashboards."""
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

import polars as pl
import duckndash as d


class RollingMeanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'facts.parquet'
        # Two complete weeks, with weekly quote totals of 7 and 21.
        start = date(2026, 1, 5)
        pl.DataFrame({'day': [start + timedelta(days=i) for i in range(14)],
                      'q': [1]*7 + [3]*7, 'g': ['A']*14}).write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path), time_column='day')
        self.metrics = (d.metrics.Sum('quotes', 'q'),
            d.RollingMetric('quotes', d.CalendarWindow('weeks', 2), name='total'),
            d.RollingMetric('quotes', d.CalendarWindow('weeks', 2), name='mean', aggregation='mean'),
            d.DerivedMetric('twice', 'mean * 2'))
        self.query = d.QuerySpec(('total', 'mean', 'twice'), grain='weekly', group_by=('g',))

    def tearDown(self):
        self.temp.cleanup()

    def test_weekly_mean_expanding_denominator_history_activity_and_sampling(self):
        with d.DuckDBEngine(self.dataset, self.metrics) as e:
            f = e.query(self.query)
            self.assertEqual(f['total'].to_list(), [7, 28])
            self.assertEqual(f['mean'].to_list(), [7, 14])
            self.assertEqual(f['twice'].to_list(), [14, 28])
            daily = e.query(replace(self.query, grain='daily', start=date(2026,1,18), end=date(2026,1,19)))
            self.assertEqual(daily['mean'].to_list(), [14, None])
            self.assertEqual(daily['total'][0], 28)  # history before reporting start
            e.set_metrics(tuple(replace(m,scope='picked') if m.name=='quotes' else m for m in self.metrics))
            scoped = e.query(replace(self.query, filters=(d.Predicate('q','eq',3,scope='picked'),)))
            self.assertEqual(scoped['mean'].to_list(), [0,10.5])
            e.set_metrics(tuple(replace(m,fill='all') if m.name=='mean' else m for m in self.metrics))
            tail = e.query(replace(self.query,grain='daily',start=date(2026,1,19),end=date(2026,1,19)))
            self.assertEqual(tail['mean'][0], 10.5)  # preceding week total / 2

    def test_partial_edge_weeks_expand_and_keep_group_activity(self):
        # Wednesday start and Tuesday finish: neither edge week is complete.
        start = date(2026,1,7)
        pl.DataFrame({'day':[start+timedelta(days=i) for i in range(14)] + [date(2026,1,14)],
                      'q':[1]*14+[6], 'g':['A']*14+[None]}).write_parquet(self.path)
        metrics=(d.metrics.Sum('quotes','q'),
                 d.RollingMetric('quotes',d.CalendarWindow('weeks',3),name='mean',aggregation='mean'),
                 d.RollingMetric('quotes',d.CalendarWindow('weeks',3),name='total'))
        with d.DuckDBEngine(replace(self.dataset,missing_dates='unknown'),metrics) as e:
            q=replace(self.query,metrics=('mean','total'),start=date(2026,1,1),end=date(2026,1,31))
            f=e.query(q);a=f.filter(pl.col('g')=='A')
            self.assertEqual(a['mean'].to_list(),[None,5,6,14/3,None])
            self.assertEqual(a['total'].to_list(),[None,5,12,14,None])
            self.assertEqual(f.filter(pl.col('g').is_null())['mean'].to_list(),[None,None,6,None,None])
            # Reporting starts later; the preceding partial week still counts.
            history=e.query(replace(q,start=date(2026,1,12),end=date(2026,1,18)))
            self.assertEqual(history.filter(pl.col('g')=='A')['mean'][0],6)
            filtered=e.query(replace(q,filters=(d.Predicate('day','range',(date(2026,1,12),date(2026,1,18))),)))
            self.assertEqual(filtered.filter(pl.col('g')=='A')['mean'][0],6)

    def test_internal_unknown_days_stay_unknown_but_no_activity_days_count(self):
        pl.read_parquet(self.path).filter(pl.col('day')!=date(2026,1,10)).write_parquet(self.path)
        with d.DuckDBEngine(replace(self.dataset,missing_dates='unknown'),self.metrics) as e:
            self.assertEqual(e.query(self.query)['mean'].to_list(),[None,None])
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            self.assertEqual(e.query(self.query)['mean'].to_list(),[6,13.5])

    def test_duration_partial_history_and_end_coverage(self):
        from datetime import datetime
        origin=datetime(2026,1,1)
        pl.DataFrame({'ts':[origin+timedelta(seconds=i) for i in (1,2,3)],'q':[1,2,3]}).write_parquet(self.path)
        metrics=(d.metrics.Sum('q','q'),d.RollingMetric('q',d.DurationWindow(seconds=5),name='roll',fill='all'))
        with d.DuckDBEngine(d.Dataset(str(self.path),time_column='ts',missing_dates='unknown'),metrics) as e:
            q=d.QuerySpec(('roll',),grain='second',start=origin+timedelta(seconds=1),end=origin+timedelta(seconds=4))
            self.assertEqual(e.query(q)['roll'].to_list(),[1,3,6,6])

    def test_reference_units_metadata_and_nulls(self):
        with d.DuckDBEngine(self.dataset, self.metrics) as e:
            # Changing display sampling must not turn a weekly reference into a monthly total.
            q = replace(self.query, metrics=('mean','total'), grain='monthly')
            reference = e.time_series_averages(q, modes='mean')
            self.assertEqual(reference['mean'][0], 14)
            self.assertEqual(reference['total'][0], 28)
            fig = d.TimeSeriesPlot('Example', y='mean', grain='monthly',group_by='g',average_lines='mean').figure(e)
            line = next(t for t in fig.data if t.meta['role']=='reference')
            self.assertEqual(line.meta['source_grain'], 'weekly')
            self.assertIn('Mean weekly', line.hovertemplate)
            self.assertEqual(e.time_series_averages(replace(q,metrics=('mean',)))['mean'][0],28)
        # Unknown coverage remains unknown; averaging does not inject observations.
        data = pl.read_parquet(self.path).filter(pl.col('day') != date(2026,1,10))
        data.write_parquet(self.path)
        with d.DuckDBEngine(replace(self.dataset,missing_dates='unknown'),self.metrics) as e:
            self.assertIsNone(e.query(self.query)['mean'][-1])

    def test_validation_names_and_cache(self):
        self.assertEqual(d.RollingMetric('quotes',aggregation='mean').name,'quotes_7d_mean')
        for kwargs in ({'aggregation':'bad'}, {'aggregation':'mean','window':d.NumericWindow(2)},
                       {'aggregation':'mean','window':d.DurationWindow(seconds=2)}):
            with self.assertRaises(ValueError):
                d.RollingMetric('quotes',**kwargs)
        with self.assertRaisesRegex(ValueError,'additive'):
            d.DuckDBEngine(self.dataset,(d.Metric('ratio','AVG(q)'),d.RollingMetric('ratio',aggregation='mean')))
        with d.DuckDBEngine(self.dataset,self.metrics) as e:
            original=e.query(self.query)
            e.set_metrics(tuple(replace(m,aggregation='source') if m.name=='mean' else m for m in self.metrics))
            changed=e.query(self.query)
            self.assertEqual(original['mean'][-1],14)
            self.assertEqual(changed['mean'][-1],28)


if __name__ == '__main__':
    unittest.main()

"""Independent period-value oracles; no dataset-dashboard contracts."""
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import unittest

import polars as pl
import duckndash as d


class RollingMeanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'facts.parquet'
        self.start = date(2024,12,30)  # Monday, ISO week 1 of 2025

    def tearDown(self): self.temp.cleanup()

    def write(self, values):
        pl.DataFrame({'day':[self.start+timedelta(weeks=i) for i in range(len(values))],
                      'v':values}).write_parquet(self.path)
        return d.Dataset(str(self.path))

    def test_calendar_sql_avg_oracle_gaps_zeros_all_null_and_no_reachback(self):
        values=[10.,None,20.,40.,0.,None,None,None,90.]
        ds=self.write(values)
        metrics=(d.Metric('v','SUM(v)'),d.RollingMetric('v',d.CalendarWindow('weeks',3),name='roll'))
        with d.DuckDBEngine(ds,metrics) as e:
            f=e.query(d.QuerySpec(('roll',),grain='weekly', x='day'))
            expected=[]
            for i in range(len(values)):
                window=[v for v in values[max(0,i-2):i+1] if v is not None]
                expected.append(sum(window)/len(window) if window else None)
            self.assertEqual(f['roll'].to_list(),expected)
            self.assertEqual(f['day'][0],date(2024,12,30))

    def test_absent_count_periods_zero_fill_and_activity_tails(self):
        ds=self.write([10.,20.,30.,40.,50.])
        pl.read_parquet(self.path).filter(~pl.col('day').is_in([self.start+timedelta(weeks=1),self.start+timedelta(weeks=2)])).write_parquet(self.path)
        metrics=(d.Metric('count','COUNT(*)'),d.Metric('zero','COUNT(*)',null_value=0),
                 d.RollingMetric('count',d.CalendarWindow('weeks',3),name='skip'),
                 d.RollingMetric('zero',d.CalendarWindow('weeks',3),name='filled'),
                 d.RollingMetric('count',d.CalendarWindow('weeks',3),name='tail',fill='all'))
        with d.DuckDBEngine(ds,metrics) as e:
            f=e.query(d.QuerySpec(('count','skip','filled','tail'),grain='weekly',start=self.start,end=self.start+timedelta(weeks=6), x='day'))
            self.assertEqual(f['count'].to_list(),[1,None,None,1,1,None,None])
            self.assertEqual(f['skip'].to_list(),[1,1,1,1,1,None,None])
            self.assertEqual(f['filled'].to_list(),[1,.5,1/3,1/3,2/3,None,None])
            self.assertEqual(f['tail'].to_list(),[1]*7)

    def test_nested_derived_independent_missing_dependencies_and_pure_ratio(self):
        ds=self.write([1.,1.,1.])
        pl.DataFrame({'day':[self.start+timedelta(weeks=i) for i in range(3)],
                      'a':[10.,None,30.], 'b':[2.,4.,None]}).write_parquet(self.path)
        metrics=(d.Metric('a','SUM(a)'),d.Metric('b','SUM(b)'),d.DerivedMetric('ratio','a/NULLIF(b,0)'),
                 d.DerivedMetric('nested','ratio*2'),d.Metric('pure','SUM(a)/NULLIF(SUM(b),0)'),
                 d.RollingMetric('nested',d.CalendarWindow('weeks',3),name='nested_roll'),
                 d.RollingMetric('pure',d.CalendarWindow('weeks',3),name='pure_roll'))
        with d.DuckDBEngine(ds,metrics) as e:
            f=e.query(d.QuerySpec(('nested_roll','pure_roll'),grain='weekly', x='day'))
            self.assertAlmostEqual(f['nested_roll'][-1],2*((10+30)/2)/((2+4)/2))
            self.assertEqual(f['pure_roll'].to_list(),[5,5,5])

    def test_partial_weeks_sampling_history_and_no_future_leakage(self):
        start=date(2026,1,7)
        pl.DataFrame({'day':[start+timedelta(days=i) for i in range(14)],'v':[1]*14}).write_parquet(self.path)
        metrics=(d.Metric('v','SUM(v)'),d.RollingMetric('v',d.CalendarWindow('weeks',3),name='roll'))
        with d.DuckDBEngine(d.Dataset(str(self.path)),metrics) as e:
            f=e.query(d.QuerySpec(('roll',),grain='weekly', x='day'))
            self.assertEqual(f['roll'].to_list(),[5,6,14/3])
            f=e.query(d.QuerySpec(('roll',),grain='daily',start=date(2026,1,13),end=date(2026,1,13), x='day'))
            self.assertEqual(f['roll'][0],3.5)  # completed first week 5, current partial 2
            # Reuse the completed first week across reporting endpoints while
            # keeping three different partial values for the current week.
            daily=e.query(d.QuerySpec(('roll',),grain='daily',start=date(2026,1,12),end=date(2026,1,14), x='day'))
            self.assertEqual(daily['roll'].to_list(),[3.,3.5,4.])
            filtered=e.query(d.QuerySpec(('roll',),grain='daily',filters=(d.Predicate('day','range',(date(2026,1,13),date(2026,1,13))),), x='day'))
            self.assertEqual(filtered['roll'][0],1.)

    def test_datetime_filter_clips_rolling_inputs_before_daily_aggregation(self):
        origin=datetime(2026,1,1)
        pl.DataFrame({'ts':[origin+timedelta(hours=h) for h in (8, 32, 38, 62, 68)],
                      'v':[100, 100, 4, 8, 100]}).write_parquet(self.path)
        metrics=(d.Metric('v','SUM(v)'),d.RollingMetric('v',d.CalendarWindow(periods=7),name='roll'))
        filters=(d.Predicate('ts','range',(origin+timedelta(hours=36), origin+timedelta(hours=63))),)
        with d.DuckDBEngine(d.Dataset(str(self.path)),metrics) as e:
            frame=e.query(d.QuerySpec(('v','roll'),x='ts',grain='daily',filters=filters))
            self.assertEqual(frame.select('v','roll').rows(),[(4,4.),(8,6.)])

    def test_numeric_coordinates_are_aggregated_before_averaging(self):
        pl.DataFrame({'x':[0,0,2,5], 'v':[2.,4.,10.,20.]}).write_parquet(self.path)
        metrics=(d.Metric('v','SUM(v)'),d.RollingMetric('v',d.NumericWindow(3),name='roll'))
        with d.DuckDBEngine(d.Dataset(str(self.path)),metrics) as e:
            f=e.query(d.QuerySpec(('roll',),x='x'))
            self.assertEqual(f['roll'].to_list(),[6,8,15])

    def test_duration_exact_partial_unit_buckets(self):
        origin=datetime(2026,1,1)
        pl.DataFrame({'ts':[origin+timedelta(milliseconds=n) for n in (0,500,1000,1500)],'v':[2.,4.,8.,10.]}).write_parquet(self.path)
        metrics=(d.Metric('v','SUM(v)'),d.RollingMetric('v',d.DurationWindow(seconds=1),name='roll'))
        with d.DuckDBEngine(d.Dataset(str(self.path)),metrics) as e:
            f=e.query(d.QuerySpec(('roll',),grain='second',start=origin+timedelta(milliseconds=500),end=origin+timedelta(milliseconds=1500), x='ts'))
            self.assertEqual(f['roll'].to_list(),[6,18])  # (0.5,1.5] excludes the observation exactly at 0.5

    def test_grouped_scoped_window_oracle_including_iso_week_53(self):
        import random
        rng=random.Random(4)
        start=date(2020,12,21)  # spans ISO week 53 and January
        groups=('A','B',None)
        records=[]
        for g in groups:
            for i in range(10):
                if rng.random()<.25:
                    continue
                records.append({'day':start+timedelta(weeks=i),'g':g,
                                'v':rng.choice((None,0.,10.,20.)), 'picked':i%2==0})
        pl.DataFrame(records).write_parquet(self.path)
        metrics=(d.Metric('v','SUM(v)',scope='selected'),
                 d.Metric('zero','SUM(v)',scope='selected',null_value=0),
                 d.RollingMetric('v',d.CalendarWindow('weeks',4),name='skip'),
                 d.RollingMetric('zero',d.CalendarWindow('weeks',4),name='filled'))
        with d.DuckDBEngine(d.Dataset(str(self.path)),metrics) as e:
            f=e.query(d.QuerySpec(('skip','filled'),grain='weekly',group_by=('g',),
                start=start,end=start+timedelta(weeks=9),filters=(d.Predicate('picked','eq',True,scope='selected'),), x='day'))
            for row in f.iter_rows(named=True):
                observations={r['day']:r for r in records if r['g']==row['g']}
                day=row['day'];first,last=min(observations),max(observations)
                for name,zero in (('skip',False),('filled',True)):
                    inputs=[]
                    for i in range(4):
                        period=day-timedelta(weeks=i);record=observations.get(period)
                        value=record['v'] if record and record['picked'] else None
                        if value is None and zero and first<=period<=last:
                            value=0
                        if value is not None:
                            inputs.append(value)
                    expected=sum(inputs)/len(inputs) if inputs and first<=day<=last else None
                    if expected is None:self.assertIsNone(row[name])
                    else:self.assertAlmostEqual(row[name],expected)

    def test_removed_api_names_and_shared_dependency_compilation(self):
        ds=self.write([1.,2.,3.])
        with self.assertRaises(TypeError): d.Metric('x','SUM(v)',additive=True)
        with self.assertRaises(TypeError): d.Dataset(str(self.path),missing_dates='unknown')
        with self.assertRaises(TypeError): d.RollingMetric('x',null_value=0)
        metrics=(d.Metric('__key','SUM(v)'),d.RollingMetric('__key',name='a'),d.RollingMetric('__key',name='b'))
        with d.DuckDBEngine(ds,metrics) as e:
            q=d.QuerySpec(('a','b'),grain='weekly', x='day')
            sql,_=e._compile(q)
            self.assertEqual(sql.count('__de_roll_0 AS MATERIALIZED'),1)
            f=e.query(q);self.assertEqual(f['a'].to_list(),f['b'].to_list())
            e.set_metrics(metrics[:1]+(replace(metrics[1],window=d.CalendarWindow('weeks',2)),metrics[2]))
            self.assertEqual(e.query(q)['a'].to_list(),[1,1.5,2.5])

    def test_aligned_windows_share_buckets_with_exact_partial_end(self):
        facts = pl.DataFrame({
            "ts": [datetime(2025, 1, day, 12) for day in (6, 8, 20, 24)],
            "group": [None] * 4,
            "value": [4., 8., 6., 100.],
        }, schema_overrides={"group": pl.String})
        metrics = (
            d.Metric("total", "SUM(value)", null_value=0),
            d.RollingMetric("total", d.CalendarWindow("weeks", 2), name="short"),
            d.RollingMetric("total", d.CalendarWindow("weeks", 3), name="long"),
        )
        spec = d.QuerySpec(("short", "long"), x="ts", grain="weekly", group_by=("group",),
                           start=datetime(2025, 1, 8), end=datetime(2025, 1, 22))
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            result = engine.query(spec)
            self.assertEqual(result.select("short", "long").rows(), [(12., 12.), (6., 6.), (3., 6.)])
            self.assertEqual(result["group"].to_list(), [None, None, None])
            self.assertEqual(engine.explain(spec)["sql"].count("_aligned_buckets AS ("), 1)


if __name__=='__main__': unittest.main()

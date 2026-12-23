from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

from duckndash import (Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow, DurationWindow,
    DateAnnotation, DatetimeAnnotation, DuckDBEngine, QuerySpec, Predicate, TimeSeriesPlot)
from duckndash.models import time_bound_ns


class TimeEnhancementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'events.parquet'
        self.origin = datetime(2026, 11, 13, 23, 59, 58)
        ns = time_bound_ns(self.origin)
        self.ns = ns
        pl.DataFrame({
            'ts': pl.Series([ns, ns+999_999_999, ns+1_000_000_000, ns+2_000_000_000,
                             ns+2_500_000_000, ns+4_000_000_000], dtype=pl.Datetime('ns')),
            'alternate': pl.Series([ns-1_000_000_000, ns+999_999_999, ns+1_000_000_000,
                                   ns+2_000_000_000, None, ns+4_000_000_000], dtype=pl.Datetime('ns')),
            'group': ['A', 'A', 'A', 'A', 'B', 'A'],
            'quotes': [1, 3, 2, 4, 10, 5], 'sales': [1, 1, 1, 2, 1, 4],
        }).write_parquet(self.path)
        self.dataset = Dataset(str(self.path))
        self.metrics = (Metric('quotes','SUM(quotes)',alias='Quotes',format=',.0f',null_value=0),
                        Metric('sales','COALESCE(SUM(sales),0)',scope='sold'),
                        DerivedMetric('ratio','sales/NULLIF(quotes,0)',format='.1%'))

    def tearDown(self):
        self.temp.cleanup()

    def engine(self, *metrics):
        return DuckDBEngine(Dataset(str(self.path)),self.metrics+metrics)

    def test_annotation_width_contract_and_defaults(self):
        with self.engine() as engine:
            for model, at in ((DateAnnotation, '2026-11-14'), (DatetimeAnnotation, '2026-11-14T00:00:00')):
                with self.subTest(model=model):
                    for invalid in (True, False, 1.5, '50'):
                        with self.assertRaisesRegex(TypeError, 'max_width'):
                            model(at, 'Launch', max_width=invalid)
                    for invalid in (0, -1):
                        with self.assertRaisesRegex(ValueError, 'max_width'):
                            model(at, 'Launch', max_width=invalid)
                    with self.assertRaises(TypeError):
                        model(at, 'Launch', 120)
                    self.assertEqual(model(at, 'Launch', max_width=1).max_width, 1)
                    def figure(**options):
                        event = model(at, 'New pricing model introduced', **options)
                        return TimeSeriesPlot('Events', 'ts', 'quotes', annotations=event).figure(engine)
                    self.assertEqual(figure(), figure(max_width=None))

    def test_annotation_contracts_and_merging_clipping(self):
        for value in (datetime(2026,1,1), '2026-01-01T00:00:00', '2026-1-1'):
            with self.assertRaises(ValueError):
                DateAnnotation(value,'bad')
        for value in (date(2026,1,1), '2026-01-01', '2026-01-01T01:00:00Z', datetime(2026,1,1,tzinfo=timezone.utc)):
            with self.assertRaises(ValueError):
                DatetimeAnnotation(value,'bad')
        annotation = DatetimeAnnotation('2026-11-14 00:00:00.250001', 'Fraction')
        self.assertEqual(annotation.at.microsecond,250001)
        annotations = (DateAnnotation('2026-11-14','Date'), DatetimeAnnotation('2026-11-14T00:00:00','Midnight'),
                       annotation, DateAnnotation('2026-11-15','Outside'))
        with self.engine() as engine:
            positions=[]
            for grain in ('second','minute','hourly','daily'):
                figure=TimeSeriesPlot('Events',y='quotes',grain=grain,annotations=annotations, x='ts').figure(engine)
                self.assertEqual(len(figure.layout.shapes),2)
                self.assertEqual(figure.layout.annotations[0].text,'Date<br>Midnight')
                positions.append([shape.x0 for shape in figure.layout.shapes])
                self.assertTrue(all(shape.line.dash=='dash' for shape in figure.layout.shapes))
                self.assertLess(time_bound_ns(annotation.at), time_bound_ns(datetime(2026,11,15)))
            self.assertTrue(all(p==positions[0] for p in positions))
            singleton = TimeSeriesPlot('One',y='quotes',annotations=DateAnnotation('2026-11-14','One'), x='ts').figure(engine)
            self.assertEqual(len(singleton.layout.shapes),1)

    def test_second_boundaries_subseconds_and_missing_bucket(self):
        with self.engine() as engine:
            frame=engine.query(QuerySpec(('quotes','ratio'),grain='second', x='ts'))
            self.assertEqual(frame['quotes'].to_list(),[4,2,14,5])
            self.assertEqual(frame['ratio'][0],.5)
            self.assertNotIn(datetime(2026,11,14,0,0,1), frame['ts'].to_list())
            self.assertEqual(frame['ts'][2],datetime(2026,11,14))
            self.assertEqual(frame['ts'].dtype,pl.Datetime('ns'))
        with DuckDBEngine(self.dataset, (Metric('quotes','SUM(quotes)'),)) as engine:
            frame=engine.query(QuerySpec(('quotes',),grain='second', x='ts'))
            self.assertEqual(frame['quotes'][3],5)
            self.assertEqual(frame['quotes'][0],4)

    def test_minute_hour_day_bounds_and_exact_endpoint(self):
        with self.engine() as engine:
            for grain in ('minute','hourly','daily'):
                frame=engine.query(QuerySpec(('quotes',),grain=grain, x='ts'))
                self.assertEqual(frame['quotes'].to_list(),[6,19])
            exact=engine.query(QuerySpec(('quotes',),grain='daily',start=datetime(2026,11,14),end=datetime(2026,11,14,0,0,0,500000), x='ts'))
            self.assertEqual(exact['quotes'][0],14)
            day=engine.query(QuerySpec(('quotes',),grain='second',start=date(2026,11,14),end=datetime(2026,11,14,0,0,2), x='ts'))
            self.assertEqual(day['quotes'].to_list(),[14,5])
            combined=engine.query(QuerySpec(('quotes',),grain='second',start=date(2026,11,13),
                filters=(Predicate('ts','range',(datetime(2026,11,14),datetime(2026,11,14,0,0,0,500000))),), x='ts'))
            self.assertEqual(combined['quotes'].to_list(),[14])
            whole=engine.query(QuerySpec(('quotes',), filters=(Predicate('ts','range',(date(2026,11,14),date(2026,11,14))),)))
            self.assertEqual(whole['quotes'][0],19)
            self.assertEqual(engine.query(QuerySpec(('quotes',),filters=(Predicate('ts','range',(datetime(2026,11,14),datetime(2026,11,14,0,0,0,500000))),)))['quotes'][0],14)

    def test_duration_contracts_labels_and_grain_independence(self):
        for kwargs in ({}, {'seconds':0},{'minutes':True},{'seconds':1,'minutes':1},{'hours':1.5}):
            with self.assertRaises(ValueError): DurationWindow(**kwargs)
        for window,suffix in ((DurationWindow(seconds=5),'5s'),(DurationWindow(minutes=5),'5min'),(DurationWindow(hours=5),'5h')):
            self.assertEqual(RollingMetric('quotes',window).name,f'quotes_{suffix}')
        rolled=RollingMetric('quotes',DurationWindow(seconds=2),name='smooth')
        with self.engine(rolled) as engine:
            self.assertIn('2-second',engine.metrics['smooth'].label)
            frame=engine.query(QuerySpec(('smooth',),grain='second', x='ts'))
            # First endpoint is 23:59:58.999999999: includes both observations.
            self.assertEqual(frame['smooth'].to_list(),[4,3,8,5])
            exact=engine.query(QuerySpec(('smooth',),grain='second',start=datetime(2026,11,14),end=datetime(2026,11,14), x='ts'))
            self.assertEqual(exact['smooth'][0],3) # (23:59:58, midnight], lower endpoint excluded
            coarse=engine.query(QuerySpec(('smooth',),grain='daily',start=datetime(2026,11,14),end=datetime(2026,11,14), x='ts'))
            self.assertEqual(coarse['smooth'][0],3)
            self.assertIn('quotes',engine.metrics)

    def test_duration_history_alternate_columns_scopes_and_ratios(self):
        duration=RollingMetric('ratio',DurationWindow(seconds=3),name='smooth')
        alternate=RollingMetric('quotes',DurationWindow(seconds=3,column='alternate'),name='alternate_total')
        with self.engine(duration,alternate,DerivedMetric('delta','ratio-smooth')) as engine:
            spec=QuerySpec(('ratio','smooth','alternate_total','delta'),grain='second',start=datetime(2026,11,14),end=datetime(2026,11,14),
                           filters=(Predicate('group','eq','A',scope='sold'),), x='ts')
            row=engine.query(spec).row(0,named=True)
            self.assertAlmostEqual(row['smooth'],5/10)
            self.assertEqual(row['alternate_total'],2.25) # average includes partial unit buckets; lower endpoint is excluded
            self.assertAlmostEqual(row['delta'],.5-.5)
            cohort=engine.query(QuerySpec(('alternate_total',),grain='second',
                filters=(Predicate('ts','range',(datetime(2026,11,14),datetime(2026,11,14))),), x='ts'))
            self.assertEqual(cohort['alternate_total'][0],4)

    def test_duration_unit_averages_and_partial_calendar(self):
        with self.engine(RollingMetric('quotes',DurationWindow(seconds=2),name='seconds'),
                         RollingMetric('quotes',DurationWindow(minutes=1),name='minutes'),
                         RollingMetric('quotes',DurationWindow(minutes=2),name='minutes2'),
                         RollingMetric('quotes',CalendarWindow(periods=1),name='calendar')) as engine:
            frame=engine.query(QuerySpec(('seconds','minutes','minutes2','calendar'),grain='second', x='ts'))
            self.assertEqual(frame['seconds'][1],3)
            self.assertEqual(frame['seconds'][3],5)
            self.assertEqual(frame['minutes'][3],12.5)
            self.assertEqual(frame['minutes2'][3],12.5)  # two observed minute totals averaged independently
            self.assertEqual(frame['calendar'][2],14)
            # The exact instant includes three intersected second buckets, all observed here.
            self.assertEqual(engine.query(QuerySpec(('seconds',),grain='second',start=datetime(2026,11,14),end=datetime(2026,11,14), x='ts'))['seconds'][0],3)

    def test_averages_weighted_scoped_rolling_dependencies_and_cache(self):
        with self.engine(RollingMetric('ratio',DurationWindow(seconds=3),name='smooth'),
                         DerivedMetric('combined','smooth+ratio')) as engine:
            spec=QuerySpec(('quotes','ratio','smooth','combined'),grain='second',group_by=('group',),
                           filters=(Predicate('group','eq','A',scope='sold'),), x='ts')
            first=engine.time_series_averages(spec)
            a=first.filter(pl.col('group')=='A').row(0,named=True)
            self.assertEqual(a['quotes'],3)
            self.assertEqual(a['ratio'],9/15)
            self.assertEqual(a['smooth'],9/15)
            self.assertEqual(a['combined'],18/15)
            self.assertEqual(first.filter(pl.col('group')=='B')['ratio'][0],0)
            registry=engine.metrics
            with patch.object(engine,'_metric',side_effect=AssertionError('Average cache missed')):
                assert_frame_equal(engine.time_series_averages(QuerySpec(('ratio','smooth','combined'),grain='daily',group_by=spec.group_by,filters=spec.filters, x='ts')),first.select('group','ratio','smooth','combined'))
            self.assertIs(engine.metrics,registry)
            engine.refresh()
            self.assertEqual(engine.time_series_averages(spec).height,2)

    def test_average_population_uses_axis_not_alternate_window_and_partial_period(self):
        with self.engine(RollingMetric('quotes',DurationWindow(seconds=10,column='alternate'),name='other')) as engine:
            spec=QuerySpec(('quotes','other'),grain='daily',start=datetime(2026,11,14),end=datetime(2026,11,14,0,0,0,500000), x='ts')
            row=engine.time_series_averages(spec).row(0,named=True)
            self.assertEqual(row['quotes'],14)
            self.assertEqual(row['other'],14)

    def test_average_rendering_spans_colours_labels_singletons_nulls(self):
        with self.engine() as engine:
            plot=TimeSeriesPlot('References',y=('quotes','ratio'),grain='second',group_by='group',average_lines=True, x='ts')
            frame=plot.data(engine)
            with self.assertRaisesRegex(ValueError,'average_frame'):
                plot.figure_from_data(frame,engine.metrics)
            figure=plot.figure(engine)
            primary=figure.data[:4]
            references=figure.data[4:]
            self.assertEqual(len(references),4)
            self.assertEqual(figure.layout.legend.groupclick,'togglegroup')
            for ref in references:
                line=next(t for t in primary if t.legendgroup==ref.legendgroup)
                self.assertEqual(ref.line.color,line.line.color)
                self.assertFalse(ref.showlegend)
            quotes_b=next(r for r in references if r.name.startswith('Quotes · B'))
            self.assertEqual(len(quotes_b.x),1) # activity fill does not invent a trailing group history
            ratio_b=next(r for r in references if r.name.startswith('ratio · B'))
            self.assertEqual(len(ratio_b.x),1)
            self.assertEqual(ratio_b.mode, 'markers')
            badge = next(shape for shape in figure.layout.shapes if shape.legendgroup == ratio_b.legendgroup)
            self.assertEqual(badge.label.text, '10.0%')
            plot.customise=lambda fig: fig.update_layout(title=f'{len(fig.data)} traces')
            self.assertEqual(plot.figure(engine).layout.title.text,'8 traces')
            engine.set_metrics(self.metrics+(Metric('undefined','SUM(sales)/NULLIF(0,0)'),))
            nulls=TimeSeriesPlot('Null reference',y=('quotes','undefined'),grain='second',average_lines=True, x='ts').figure(engine)
            self.assertEqual(len(nulls.data),3)
            self.assertTrue(all(t.name != 'undefined · reference' for t in nulls.data))

    def test_datetime_widgets_validation_reset_and_day_range(self):
        script=f'''
from duckndash import *
Dashboard('Datetime UI',Dataset({str(self.path)!r}),(Metric('quotes','SUM(quotes)'),),
 filters=(FilterGroup('time',Filter('ts','datetime_range')),FilterGroup('group',Filter('group'))),
 plots=(TimeSeriesPlot('Time',y='quotes',grain='second', x='ts'),)).render()
'''
        app=AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        defaults = [v.value for v in app.text_input]
        high=defaults[1]
        self.assertTrue(high.startswith('2026-11-14 00:00:02'))
        app.text_input[0].set_value('2026-11-14 00:00:00')
        app.text_input[1].set_value('2026-11-14T00:00:00.500000')
        app.button(key='FormSubmitter:Datetime UI:filter:time:form-Apply filters').click().run()
        before=app.session_state['Datetime UI:filter:time:applied']
        app.text_input[0].set_value('not a datetime')
        app.button(key='FormSubmitter:Datetime UI:filter:time:form-Apply filters').click().run()
        self.assertTrue(app.warning)
        self.assertEqual(app.session_state['Datetime UI:filter:time:applied'],before)
        app.text_input[0].set_value('2026-11-15 00:00:00')
        app.button(key='FormSubmitter:Datetime UI:filter:time:form-Apply filters').click().run()
        self.assertTrue(app.warning)
        app.multiselect[0].set_value(['A'])
        app.button(key='FormSubmitter:Datetime UI:filter:group:form-Apply filters').click().run()
        app.button(key='FormSubmitter:Datetime UI:filter:time:form-Reset filters').click().run()
        self.assertEqual([v.value for v in app.text_input], defaults)
        self.assertEqual(tuple(str(value) for value in app.session_state['Datetime UI:filter:time:applied'][0].value), tuple(defaults))
        self.assertEqual(app.session_state['Datetime UI:filter:group:applied'][0].value,('A',))
        self.assertFalse(app.exception)
        day_script=script.replace("'datetime_range'", "'date_range'")
        day_app=AppTest.from_string(day_script).run()
        self.assertFalse(day_app.exception)
        day_app.button(key='FormSubmitter:Datetime UI:filter:time:form-Reset filters').click().run()
        self.assertFalse(day_app.exception)

    def test_native_ns_midnight_and_filter_defaults_cover_maximum(self):
        midnight = time_bound_ns(datetime(2026,11,14))
        pl.DataFrame({'ts':pl.Series([midnight-1,midnight,midnight+1],dtype=pl.Datetime('ns')),
                      'quotes':[2,3,5]}).write_parquet(self.path)
        with DuckDBEngine(self.dataset,(self.metrics[0],)) as engine:
            self.assertEqual(engine.query(QuerySpec(('quotes',),grain='daily', x='ts'))['quotes'].to_list(),[2,8])
            self.assertEqual(engine.query(QuerySpec(('quotes',),grain='second',end=datetime(2026,11,14), x='ts'))['quotes'].to_list(),[2,3])
            low,high=engine.filter_options('ts','datetime_range')
            self.assertEqual(high,datetime(2026,11,14,0,0,0,1))
            self.assertEqual(engine.query(QuerySpec(('quotes',),filters=(Predicate('ts','range',(low,high)),)))['quotes'][0],10)

    def test_duration_and_grain_controls_and_primary_table_only(self):
        script=f"""
from duckndash import *
import streamlit as st
n = st.number_input('window', value=2, min_value=1, key='window')
g = st.selectbox('grain', ('second','minute','hourly'), key='grain')
q=Metric('quotes','SUM(quotes)',null_value=0)
p=TimeSeriesPlot('Source',y='smooth',grain=g,average_lines=True, x='ts')
Dashboard('Intraday controls',Dataset({str(self.path)!r}),
 (q,RollingMetric(q,DurationWindow(seconds=n),name='smooth')),
 plots=(DataTable.from_plot('Data',p),)).render()
"""
        with patch.object(DuckDBEngine,'time_series_averages',side_effect=AssertionError('Table requested references')):
            app=AppTest.from_string(script).run()
            self.assertFalse(app.exception)
            app.number_input[0].set_value(3)
            app.selectbox[0].set_value('minute').run()
        self.assertFalse(app.exception)
        engine=app.session_state['dashboard:Intraday controls:engine'][1]
        self.assertEqual(engine.metrics['smooth'].window.seconds,3)
        self.assertEqual(len(app.dataframe[0].value),2)

    def test_presentation_does_not_change_primary_cache_and_hidden_references(self):
        with self.engine() as engine:
            spec=QuerySpec(('quotes',),grain='second', x='ts')
            frame=engine.query(spec)
            with patch.object(engine,'_compile',side_effect=AssertionError('Presentation recompiled primary data')):
                figure=TimeSeriesPlot('New styling',y='quotes',grain='second',average_lines=True,
                                      annotations=DateAnnotation('2026-11-14','Midnight'), x='ts').figure(engine)
            self.assertEqual(sum(shape.type == "line" for shape in figure.layout.shapes),1)
            self.assertEqual(len(figure.data),2)
            self.assertEqual(frame.height,4)

    def test_intraday_requires_timestamp_and_timezone_free_values(self):
        with self.assertRaises(ValueError):
            QuerySpec(('quotes',),grain='second',start=datetime(2026,1,1,tzinfo=timezone.utc), x='ts')
        path=Path(self.temp.name)/'dates.parquet'
        pl.DataFrame({'day':[date(2026,1,1)],'quotes':[1]}).write_parquet(path)
        with DuckDBEngine(Dataset(str(path)),self.metrics) as engine:
            with self.assertRaisesRegex(ValueError,'timestamp'):
                engine.query(QuerySpec(('quotes',),grain='second', x='day'))

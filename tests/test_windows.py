from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from duckndash import (Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow,
                              NumericWindow, DuckDBEngine, QuerySpec, Predicate, XYPlot, TimeSeriesPlot)


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'data.parquet'
        pl.DataFrame({
            'quote_date': [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 1), date(2024, 3, 1)],
            'inception_date': [date(2024, 2, 29), date(2024, 3, 1), date(2024, 3, 3), None],
            'group': ['A', 'A', 'A', 'B'], 'amount': [10, 20, 30, 30],
            'quotes': [10, 2, 3, 5], 'sales': [2, 1, 3, 1],
        }).write_parquet(self.path)
        self.dataset = Dataset(str(self.path))
        self.quotes = Metric('quotes', 'SUM(quotes)', format=',.0f', null_value=0)
        self.sales = Metric('sales', 'COALESCE(SUM(sales),0)', scope='sold')
        self.conversion = DerivedMetric('conversion', 'sales / NULLIF(quotes,0)', alias='Conversion', format='.1%')
        self.base = (self.quotes, self.sales, self.conversion)

    def tearDown(self):
        self.temp.cleanup()

    def engine(self, *metrics, dataset=None):
        return DuckDBEngine(dataset or self.dataset, self.base + metrics)

    def test_defaults_registration_and_metadata(self):
        for grain, periods in [('days', 7), ('weeks', 4), ('months', 3), ('years', 2)]:
            self.assertEqual(CalendarWindow(grain).periods, periods)
        roll = RollingMetric(self.conversion)
        self.assertEqual(roll.name, 'conversion_7d')
        with DuckDBEngine(self.dataset, (self.quotes, self.sales, roll)) as engine:
            self.assertIn('conversion', engine.metrics)
            self.assertEqual(engine.metrics[roll.name].format, '.1%')
            self.assertIn('Conversion', engine.metrics[roll.name].label)
            frame = engine.query(QuerySpec(('conversion', roll.name), grain='daily', x='quote_date'))
            self.assertEqual(frame.height, 31)
        for kwargs in ({'periods': 0}, {'periods': 2.5}, {'grain': 'hours'}):
            with self.assertRaises(ValueError):
                CalendarWindow(**kwargs)
        with self.assertRaises(ValueError):
            NumericWindow(0)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            self.engine(RollingMetric(Metric('quotes', 'COUNT(*)')))
        with self.assertRaisesRegex(ValueError, 'Unknown rolling source'):
            self.engine(RollingMetric('missing'))

    def test_calendar_windows_grouped_dependency_averages(self):
        roll = RollingMetric(self.conversion, CalendarWindow(periods=2))
        with self.engine(roll, RollingMetric('conversion', CalendarWindow(periods=3))) as engine:
            filters = (Predicate('quote_date', 'range', (date(2024, 3, 1), date(2024, 3, 1))),)
            frame = engine.query(QuerySpec(('conversion', roll.name, 'conversion_3d'), grain='daily',
                                          group_by=('group',), filters=filters, x='quote_date'))
            a = frame.filter(pl.col('group') == 'A').row(0, named=True)
            self.assertEqual(a['conversion'], 1)
            self.assertEqual(a[roll.name], .8)  # (1+3)/(2+3), not average(.5,1)
            self.assertEqual(a['conversion_3d'], 1.2)  # quotes include an explicit zero; sales skip NULL
            self.assertEqual(frame.filter(pl.col('group') == 'B')[roll.name][0], .2)
            # Display grain changes do not change the metric's 2-day window.
            monthly = engine.query(QuerySpec((roll.name,), grain='monthly', start=date(2024, 3, 1), end=date(2024, 3, 1), x='quote_date'))
            self.assertEqual(monthly[roll.name][0], .5)  # 5 sales / 10 quotes across A and B

    def test_calendar_months_weeks_years_and_history(self):
        metrics = [RollingMetric('quotes', CalendarWindow('months', 2)),
                   RollingMetric('quotes', CalendarWindow('weeks', 2)),
                   RollingMetric('quotes', CalendarWindow('years', 1))]
        with self.engine(*metrics) as engine:
            frame = engine.query(QuerySpec(tuple(m.name for m in metrics), grain='daily',
                                 start=date(2024, 3, 1), end=date(2024, 3, 1), x='quote_date'))
            self.assertEqual(frame['quotes_2m'][0], 5)  # Feb 1–Mar 1, leap day included
            self.assertEqual(frame['quotes_2w'][0], 5)  # Feb 19–Mar 1
            self.assertEqual(frame['quotes_1y'][0], 20)  # Jan 1–Mar 1

    def test_alternate_date_column_and_cohort_filter(self):
        roll = RollingMetric('quotes', CalendarWindow(periods=2, column='inception_date'), name='incepted')
        with self.engine(roll) as engine:
            frame = engine.query(QuerySpec(('quotes', 'incepted'), grain='daily', start=date(2024, 3, 1), end=date(2024, 3, 1), x='quote_date'))
            self.assertEqual(frame['quotes'][0], 8)
            self.assertEqual(frame['incepted'][0], 6)  # source rows dated Feb 29 and Mar 1 by inception
            scoped = engine.query(QuerySpec(('incepted',), grain='daily',
                filters=(Predicate('quote_date', 'range', (date(2024, 3, 1), date(2024, 3, 1))),), x='quote_date'))
            self.assertEqual(scoped['incepted'][0], None)  # selected quote cohort has no inception yet
            alternate_axis = engine.query(QuerySpec(('quotes',), x='inception_date', grain='daily'))
            self.assertIn('inception_date', alternate_axis.columns)

    def test_numeric_windows_and_reporting_bounds(self):
        roll = RollingMetric(self.conversion, NumericWindow(10), name='smooth')
        with self.engine(roll) as engine:
            frame = engine.query(QuerySpec(('conversion', 'smooth'), x='amount',
                group_by=('group',), filters=(Predicate('amount', 'range', (30, 30)),)))
            a = frame.filter(pl.col('group') == 'A').row(0, named=True)
            self.assertEqual(a['conversion'], 1)
            self.assertEqual(a['smooth'], .8)
            with self.assertRaisesRegex(ValueError, 'numeric x'):
                engine.query(QuerySpec(('smooth',)))
            with self.assertRaisesRegex(ValueError, 'NumericWindow'):
                engine.query(QuerySpec(('smooth',), grain='daily', x='quote_date'))

    def test_scopes_derived_from_rolls_and_missing_values(self):
        roll = RollingMetric('conversion', CalendarWindow(periods=2))
        with self.engine(roll, DerivedMetric('delta', 'conversion - conversion_2d')) as engine:
            frame = engine.query(QuerySpec(('conversion_2d', 'delta'), grain='daily',
                filters=(Predicate('group', 'eq', 'A', scope='sold'),),
                start=date(2024, 3, 1), end=date(2024, 3, 1), x='quote_date'))
            self.assertEqual(frame['conversion_2d'][0], .4)  # A sales / all quotes
            self.assertAlmostEqual(frame['delta'][0], 3/8 - .4)
        unknown = Dataset(str(self.path))
        with self.engine(RollingMetric('quotes', CalendarWindow(periods=3)), dataset=unknown) as engine:
            frame = engine.query(QuerySpec(('quotes_3d',), grain='daily', start=date(2024, 3, 1), end=date(2024, 3, 1), x='quote_date'))
            self.assertAlmostEqual(frame['quotes_3d'][0],10/3)  # explicit zeros participate
        with self.engine(RollingMetric('quotes', CalendarWindow(periods=3),  fill='all')) as engine:
            empty = engine.query(QuerySpec(('quotes_3d',), grain='daily', start=date(2024, 3, 10), end=date(2024, 3, 10), x='quote_date'))
            self.assertEqual(empty['quotes_3d'][0], None)  # no inherited post-average replacement

    def test_invalid_contexts_cycles_and_cache_reuse(self):
        roll = RollingMetric('quotes')
        with self.engine(roll) as engine:
            with self.assertRaises(ValueError):
                engine.query(QuerySpec((roll.name,), x='amount'))
            with self.assertRaisesRegex(ValueError, 'ordered XY'):
                engine.one_way('group', roll.name)
            spec = QuerySpec(('quotes', roll.name), grain='daily', x='quote_date')
            engine.query(spec)
            with patch.object(engine, '_compile', side_effect=AssertionError('Repeated query')):
                engine.query(QuerySpec((roll.name,), grain='daily', x='quote_date'))
        with self.assertRaisesRegex(ValueError, 'rolling metric'):
            self.engine(roll, RollingMetric(roll.name))
        with self.engine(DerivedMetric('cyclic', 'cyclic + 1'), RollingMetric('cyclic')) as engine:
            with self.assertRaisesRegex(ValueError, 'Cyclic'):
                engine.query(QuerySpec(('cyclic_7d',), grain='daily', x='quote_date'))

    def test_windows_cross_year_and_fixed_week_boundaries(self):
        pl.DataFrame({
            'quote_date': [date(2025, 12, 31), date(2026, 1, 2), date(2026, 1, 15)],
            'quotes': [10, 2, 3], 'sales': [1, 1, 1],
        }).write_parquet(self.path)
        with self.engine(RollingMetric('quotes', CalendarWindow(periods=2)),
                         RollingMetric('quotes', CalendarWindow('weeks', 2)),
                         RollingMetric('quotes', CalendarWindow('years', 1))) as engine:
            frame = engine.query(QuerySpec(('quotes_2d', 'quotes_2w', 'quotes_1y'), grain='daily',
                                 start=date(2026, 1, 2), end=date(2026, 1, 2), x='quote_date'))
            self.assertEqual(frame.row(0)[1:], (1, 12, 2))
            later = engine.query(QuerySpec(('quotes_2w',), grain='daily',
                                 start=date(2026, 1, 15), end=date(2026, 1, 15), x='quote_date'))
            self.assertEqual(later['quotes_2w'][0], 1.5)  # Jan 2 is outside Jan 5–15

    def test_controls_only_display_grain_and_batch_raw_with_rolling(self):
        from streamlit.testing.v1 import AppTest
        calls = []
        original = DuckDBEngine._compile
        def compile_query(engine, query):
            calls.append(query)
            return original(engine, query)
        script = f"""
from duckndash import *
q = Metric('quotes', 'SUM(quotes)', null_value=0)
grain = Control('grain', 'selectbox', 'daily', options=('daily', 'weekly'))
Dashboard('Rolling UI', Dataset({str(self.path)!r}),
    (q, RollingMetric(q)), controls=ControlGroup('display', grain), plots=(
        TimeSeriesPlot('Raw', y='quotes', grain=grain, x='quote_date'),
        TimeSeriesPlot('Smoothed', y='quotes_7d', grain='daily', x='quote_date'),
    )).render()
"""
        with patch.object(DuckDBEngine, '_compile', compile_query):
            app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.number_input), 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].metrics, ('quotes', 'quotes_7d'))
        app.selectbox[0].set_value('weekly')
        app.button[0].click().run()
        self.assertFalse(app.exception)

    def test_example_plot_and_no_plot_wide_rolling(self):
        from main import build_dashboard
        from duckndash.models import resolve_controls
        dashboard = build_dashboard()
        values = {c.name: c.default for g in dashboard.controls for c in g.controls}
        with DuckDBEngine(dashboard.dataset, resolve_controls(dashboard.metrics, values)) as engine:
            figure = resolve_controls(dashboard.leaf_plots[1], values).figure(engine)
            self.assertEqual([t.mode for t in figure.data], ['lines+markers', 'lines'])
            self.assertEqual(figure.data[1].line.shape, 'spline')
            self.assertNotEqual(figure.data[0].name, figure.data[1].name)
            self.assertEqual(len({t.legendgroup for t in figure.data}), len(figure.data))
        with self.assertRaises(TypeError):
            TimeSeriesPlot('Old', y='quotes', rolling_periods=7, x='quote_date')


if __name__ == '__main__':
    unittest.main()

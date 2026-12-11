from datetime import date
from pathlib import Path
import tempfile
import unittest

import polars as pl

from duckndash import Dataset, DuckDBEngine, Metric, DerivedMetric, RollingMetric, CalendarWindow, Predicate, QuerySpec


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / 'quotes.parquet'
        pl.DataFrame({
            'day': [date(2026, 1, 1), date(2026, 1, 3), date(2026, 1, 3), date(2026, 1, 3)],
            'sold_product': ['Home', 'Motor', None, 'Home'],
            'channel': ['Direct', 'Direct', 'Direct', 'Broker'],
            'quotes': [10, 20, 30, 40], 'sales': [1, 2, 0, 4],
        }).write_parquet(path)
        self.metrics = (
            Metric('quotes', 'SUM(quotes)', null_value=0),
            Metric('sales', 'SUM(sales)', scope='sales', null_value=0),
            Metric('eligible', 'COUNT(*) FILTER (WHERE sales > 0)', scope='sales'),
            DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
            DerivedMetric('percent', 'conversion * 100'),
        )
        self.engine = DuckDBEngine(Dataset(str(path)), self.metrics)
        self.home = Predicate('sold_product', 'in', ('Home',), scope='sales')

    def tearDown(self):
        self.engine.close()
        self.tmp.cleanup()

    def test_scope_retains_all_quotes_and_nonconversions(self):
        row = self.engine.query(QuerySpec(('quotes', 'sales', 'conversion', 'eligible', 'percent'), filters=(self.home,))).row(0, named=True)
        self.assertEqual(row['quotes'], 100)
        self.assertEqual(row['sales'], 5)
        self.assertEqual(row['eligible'], 2)
        self.assertEqual(row['conversion'], .05)
        self.assertEqual(row['percent'], 5)

    def test_shared_filters_and_scoped_empty_selection(self):
        direct = Predicate('channel', 'eq', 'Direct')
        row = self.engine.query(QuerySpec(('quotes', 'sales', 'conversion'), filters=(self.home, direct))).row(0, named=True)
        self.assertEqual(row['quotes'], 60)
        self.assertEqual(row['sales'], 1)
        row = self.engine.query(QuerySpec(('quotes', 'sales'), filters=(Predicate('sold_product', 'in', (), scope='sales'),))).row(0, named=True)
        self.assertEqual(row['quotes'], 100)
        self.assertEqual(row['sales'], 0)
        # Selection changes must not reuse the Home cache entry.
        row = self.engine.query(QuerySpec(('sales',), filters=(Predicate('sold_product', 'eq', 'Motor', scope='sales'),))).row(0, named=True)
        self.assertEqual(row['sales'], 2)

    def test_rolling_and_grouping(self):
        for name in ('quotes', 'sales', 'conversion'):
            self.engine.metrics[name + '_3d'] = RollingMetric(name, CalendarWindow(periods=3))
        frame = self.engine.query(QuerySpec(('quotes_3d', 'sales_3d', 'conversion_3d'), grain='daily',
                                 start=date(2026, 1, 3), end=date(2026, 1, 3), group_by=('channel',), filters=(self.home,), x='day'))
        direct = frame.filter(pl.col('channel') == 'Direct').row(0, named=True)
        self.assertEqual(direct['quotes_3d'], 20)
        self.assertEqual(direct['sales_3d'], 1/3)
        self.assertAlmostEqual(direct['conversion_3d'], 1/60)

    def test_one_way_other_and_bin_parameters(self):
        frame = self.engine.one_way('channel', 'quotes', ('conversion',), filters=(self.home,), levels=())
        self.assertEqual(frame['quotes'][0], 100)
        self.assertEqual(frame['conversion'][0], .05)
        frame = self.engine.one_way('channel', 'sales', ('quotes',), filters=(self.home,), max_categories=1)
        self.assertEqual(frame['category'][0], 'Broker')
        self.assertEqual(frame['quotes'].sum(), 100)

    def test_grouped_other_preserves_independent_scopes(self):
        frame = self.engine.one_way('day', 'quotes', ('conversion',),
                                    filters=(self.home,), levels=(), group_by=('channel',))
        direct = frame.filter(pl.col('channel') == 'Direct')
        self.assertEqual(direct['quotes'][0], 60)
        self.assertAlmostEqual(direct['conversion'][0], 1/60)

    def test_streamlit_scope_survives_apply(self):
        from streamlit.testing.v1 import AppTest
        path = str(Path(self.tmp.name) / 'quotes.parquet')
        script = f"""
from duckndash import *
Dashboard('Scope UI', Dataset({path!r}),
    (Metric('quotes', 'SUM(quotes)'), Metric('sales', 'SUM(sales)', scope='sales')),
    filters=(FilterGroup('sold', (Filter('sold_product', scope='sales'),)),),
    plots=(OneWayPlot('Channel', 'channel', 'quotes', ('sales',)),)).render()
"""
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        app.multiselect[0].set_value(['Home'])
        app.button[1].click().run()
        self.assertFalse(app.exception)
        predicate = app.session_state['Scope UI:filter:sold:applied'][0]
        self.assertEqual(predicate.scope, 'sales')
        row = self.engine.query(QuerySpec(('quotes', 'sales'), filters=(predicate,))).row(0, named=True)
        self.assertEqual(row['quotes'], 100)
        self.assertEqual(row['sales'], 5)

    def test_derived_validation(self):
        self.engine.metrics['bad'] = DerivedMetric('bad', 'missing / 2')
        with self.assertRaisesRegex(ValueError, 'Unknown metric'):
            self.engine.query(QuerySpec(('bad',)))
        del self.engine.metrics['bad']
        self.engine.metrics['a'] = DerivedMetric('a', 'b + 1')
        self.engine.metrics['b'] = DerivedMetric('b', 'a + 1')
        with self.assertRaisesRegex(ValueError, 'Cyclic'):
            self.engine.query(QuerySpec(('a',)))
        del self.engine.metrics['a'], self.engine.metrics['b']
        with self.assertRaisesRegex(ValueError, 'Unknown metric scope'):
            self.engine.query(QuerySpec(('quotes',), filters=(Predicate('channel', 'eq', 'Direct', scope='typo'),)))


if __name__ == '__main__':
    unittest.main()

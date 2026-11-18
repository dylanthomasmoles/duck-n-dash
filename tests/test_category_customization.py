import unittest
import polars as pl
import duckndash as d


class CategoryCustomizationTests(unittest.TestCase):
    def setUp(self):
        self.frame = pl.DataFrame(dict(x=['B', 'A', 'C', 'B', 'A', 'C'],
            g=['first']*3 + ['second']*3, n=[10., 2., 1., 1., 20., 1.],
            value=[1., 5., 3., 9., 2., None], numeric=[0., 1., 2., 3., 4., 5.]))
        self.engine = d.DuckDBEngine.from_frame(self.frame, (
            d.Metric('n', 'SUM(n)'), d.Metric('mean', 'AVG(value)'), d.Metric('rows', 'COUNT(*)'),
            d.Metric('zero', '0'), d.Metric('negative', '-COUNT(*)')))
        self.addCleanup(self.engine.close)

    def categories(self, frame):
        return list(dict.fromkeys(frame['category'].to_list()))

    def test_default_and_bar_order(self):
        self.assertEqual(self.categories(d.BarPlot('B', 'x', 'n').data(self.engine)), ['A', 'B', 'C'])
        self.assertEqual(self.categories(d.BarPlot('B', 'x', 'n', order_by='n').data(self.engine)), ['C', 'B', 'A'])
        self.assertEqual(self.categories(d.BarPlot('B', 'x', 'n', order_by='n', ascending=False).data(self.engine)), ['A', 'B', 'C'])
        plot = d.OneWayPlot('O', 'x', 'n', y='mean', group_by='g', order_using='bar')
        self.assertEqual(self.categories(plot.data(self.engine)), ['C', 'B', 'A'])
        plot.shared_bars = True
        frame = plot.data(self.engine)
        self.assertEqual(self.categories(frame), ['C', 'B', 'A'])
        self.assertEqual(list(plot.figure(self.engine).layout.xaxis.ticktext), ['C', 'B', 'A'])

    def test_line_group_order_and_precedence(self):
        plot = d.OneWayPlot('O', 'x', 'n', y='mean', group_by='g', order_by='mean')
        self.assertEqual(self.categories(plot.data(self.engine)), ['B', 'C', 'A'])
        plot.order_by_group = {'g': 'second'}
        self.assertEqual(self.categories(plot.data(self.engine)), ['A', 'B', 'C'])
        plot.ascending = False
        self.assertEqual(self.categories(plot.data(self.engine)), ['B', 'A', 'C'])
        plot.order_using = 'bar'
        with self.assertWarnsRegex(UserWarning, 'precedence'):
            self.assertEqual(self.categories(plot.data(self.engine)), ['B', 'A', 'C'])
        plot.order_using = 'value'
        plot.order_by_group = {'g': 'missing'}
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            plot.data(self.engine)

    def test_levels_numeric_order_and_validation(self):
        plot = d.BarPlot('B', 'x', 'n', levels=('C', 'B', 'A'), ascending=False)
        self.assertEqual(self.categories(plot.data(self.engine)), ['C', 'B', 'A'])
        self.assertEqual(self.categories(d.BarPlot('N', 'numeric', 'n').data(self.engine)), ['0.0','1.0','2.0','3.0','4.0','5.0'])
        for kwargs in (dict(order_by='missing'), dict(ascending=1), dict(levels=('A',), category_coverage=.9)):
            with self.assertRaises((TypeError, ValueError)):
                d.BarPlot('B', 'x', 'n', **kwargs).data(self.engine)

    def test_share_selection_and_reaggregation(self):
        frame = self.engine.one_way('x', 'n', ('mean',), category_weight='n', min_category_share=.1)
        self.assertEqual(self.categories(frame), ['A', 'B', 'Other'])
        self.assertEqual(frame.filter(pl.col('is_other'))['n'][0], 2)
        coverage = self.engine.one_way('x', 'n', category_weight='n', category_coverage=.9, max_categories=None)
        self.assertEqual(self.categories(coverage), ['A', 'B', 'Other'])
        capped = self.engine.one_way('x', 'n', category_weight='n', category_coverage=1, max_categories=1)
        self.assertEqual(capped.filter(~pl.col('is_other'))['category'].to_list(), ['A'])
        zeros = self.engine.one_way('x', 'n', category_weight='zero', min_category_share=.1)
        self.assertEqual(self.categories(zeros), ['Other'])
        other = self.engine.one_way('x', 'n', ('mean',), max_categories=1).filter(pl.col('is_other'))
        # Recompute from B and C rows: [1,3,9], excluding null, not a mean of category means.
        self.assertAlmostEqual(other['mean'][0], 13/3)
        for kwargs in (dict(category_weight='negative', min_category_share=.1),
                       dict(min_category_share=.2, category_coverage=.9), dict(category_coverage=0)):
            with self.assertRaises(ValueError):
                self.engine.one_way('x', 'n', **kwargs)

    def test_bin_tails_and_consumers(self):
        spec = d.BinSpec('explicit', edges=(1, 2, 4))
        frame = self.engine.one_way('numeric', 'rows', bins=spec, show_other=False)
        self.assertEqual(self.categories(frame), ['Under 1', '1–<2', '2–4', 'Above 4'])
        self.assertEqual(frame['rows'].to_list(), [1, 1, 3, 1])
        self.assertEqual(self.engine.histogram('numeric', bins=spec)['count'].to_list(), [1, 1, 3, 1])
        heat = self.engine.heatmap('numeric', 'g', 'rows', x_bins=spec, y_levels=('first', 'second'))
        self.assertEqual(heat['rows'].sum(), 6)
        hidden = d.BinSpec('explicit', edges=(1, 2, 4), show_tails=False)
        self.assertEqual(self.engine.one_way('numeric', 'rows', bins=hidden)['rows'].sum(), 4)
        self.assertEqual(self.engine.histogram('numeric', bins=hidden)['count'].sum(), 4)
        self.assertEqual(self.engine.heatmap('numeric', 'g', 'rows', x_bins=hidden, y_levels=('first','second'))['rows'].sum(), 4)

    def test_asymmetric_quantiles_and_empty(self):
        spec = d.BinSpec(n=2, lower_quantile=0, upper_quantile=.8)
        self.assertEqual(self.engine.bin_edges('numeric', spec), (0., 2., 4.))
        self.assertEqual(self.engine.one_way('numeric','rows',bins=spec)['rows'].sum(), 6)
        self.assertEqual(self.engine.bin_edges('numeric', d.BinSpec('quantile', n=2, lower_quantile=0, upper_quantile=1)), (0.,2.5,5.))
        for spec in (d.BinSpec(), d.BinSpec('explicit', edges=(1,4),show_tails=False)):
            empty = (d.Predicate('g','eq','absent'),)
            self.assertTrue(self.engine.one_way('numeric','rows',bins=spec,filters=empty).is_empty())
        with self.assertRaises(TypeError):
            d.BinSpec(inner_fraction=.98)
        with self.assertRaises(ValueError):
            d.BinSpec('explicit', edges=(1,2), lower_quantile=0)

    def test_filtered_membership_and_real_other_identity(self):
        frame = self.engine.one_way('x','n', category_weight='n', min_category_share=.2,
                                    filters=(d.Predicate('g','eq','first'),))
        self.assertEqual(self.categories(frame), ['B', 'Other'])
        with d.DuckDBEngine.from_frame(pl.DataFrame(dict(x=['Other','A','B'],v=[10,2,1])),
                                      (d.Metric('v','SUM(v)'),)) as engine:
            data = d.BarPlot('Other', 'x', 'v', max_categories=1, order_by='v').data(engine)
            self.assertEqual(data['category'].to_list(), ['Other','Other'])
            self.assertEqual(data['is_other'].to_list(), [False,True])
        with self.assertRaisesRegex(ValueError, 'every grouping'):
            d.OneWayPlot('O','x','n',y='mean',group_by='g',order_by='mean',order_by_group={}).data(self.engine)

    def test_missing_and_ties_and_prepared_rendering(self):
        frame = pl.DataFrame(dict(category=['A','B','C','A','B'],is_other=[False]*5,
            g=['a','a','a','b','b'],n=[1.,1.,2.,2.,3.],mean=[2.,2.,None,1.,3.]))
        plot = d.OneWayPlot('O','x','n',y='mean',group_by='g',order_by='mean',ascending=False)
        figure = plot.figure_from_data(frame, self.engine.metrics)
        self.assertEqual(list(figure.layout.xaxis.ticktext), ['A','B','C'])
        with self.assertRaisesRegex(ValueError, 'bar_frame'):
            d.OneWayPlot('O','x','n',y='mean',group_by='g',shared_bars=True,order_using='bar').figure_from_data(frame,self.engine.metrics)

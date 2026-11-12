from pathlib import Path
import tempfile
import unittest

import polars as pl

from dashboard_engine import BinSpec, Dataset, DuckDBEngine, Metric, OneWayPlot, Predicate


class GroupedOneWayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        path = Path(self.temp.name) / 'facts.parquet'
        pl.DataFrame({
            'model': ['A', 'A', 'B', 'B', 'B', None],
            'product': ['Home', 'Motor', 'Home', 'Travel', 'Travel', 'Home'],
            'age': [21, 30, 21, 45, 60, 75],
            'quotes': [10, 5, 20, 1, 4, 2],
            'sales': [2, 1, 10, 1, 1, 0],
        }).write_parquet(path)
        self.metrics = (Metric('quotes', 'SUM(quotes)'),
                        Metric('conversion', 'SUM(sales)/NULLIF(SUM(quotes),0)'))
        self.engine = DuckDBEngine(Dataset(str(path)), self.metrics)

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def test_grouped_values_and_sparse_plot_alignment(self):
        frame = self.engine.one_way('product', 'quotes', ('conversion',), group_by=('model',))
        home_a = frame.filter((pl.col('category') == 'Home') & (pl.col('model') == 'A'))
        self.assertEqual(home_a['conversion'][0], .2)
        figure = OneWayPlot('Models', x='product', bar='quotes', y='conversion', group_by='model').figure(self.engine)
        self.assertEqual(len(figure.data), 6)  # bars + line per model, including null
        lines = [t for t in figure.data if t.type == 'scatter']
        self.assertTrue(all(tuple(t.x) == tuple(lines[0].x) for t in lines))
        self.assertEqual(tuple(lines[0].y), (.2, .2, None))  # Home, Motor, Travel
        self.assertFalse(lines[0].connectgaps)
        self.assertEqual(figure.data[0].marker.color, lines[0].line.color)
        self.assertEqual(figure.layout.barmode, 'group')
        self.assertEqual(len({t.offsetgroup for t in figure.data if t.type == 'bar'}), 3)

    def test_shared_bars_keep_grouped_lines(self):
        plot = OneWayPlot('Shared', x='product', bar='quotes', y='conversion',
                          group_by='model', shared_bars=True)
        fig = plot.figure(self.engine)
        bars = [t for t in fig.data if t.type == 'bar']
        lines = [t for t in fig.data if t.type == 'scatter']
        self.assertEqual(len(bars), 1)
        self.assertEqual(len(lines), 3)
        self.assertEqual(tuple(bars[0].y), (32, 5, 5))
        self.assertEqual(tuple(lines[0].y), (.2, .2, None))
        self.assertEqual(bars[0].name, 'quotes · Overall')
        filtered = plot.figure(self.engine, filters=(Predicate('model', 'eq', 'A'),))
        self.assertEqual(sum(filtered.data[0].y), 15)

    def test_shared_ratio_bars_and_other_are_reaggregated(self):
        plot = OneWayPlot('Ratio', x='product', bar='conversion', y='quotes',
                          group_by=('model',), shared_bars=True, levels=())
        fig = plot.figure(self.engine)
        self.assertAlmostEqual(fig.data[0].y[0], 15/42)
        grouped = self.engine.one_way('product', 'conversion', ('quotes',), group_by=('model',), levels=())
        pooled = self.engine.one_way('product', 'conversion', levels=())
        prepared = plot.figure_from_data(grouped, self.engine.metrics, bar_frame=pooled)
        self.assertEqual(tuple(prepared.data[0].y), tuple(fig.data[0].y))
        with self.assertRaisesRegex(ValueError, 'bar_frame'):
            plot.figure_from_data(grouped, self.engine.metrics)
        self.assertEqual(len(OneWayPlot('Ungrouped', x='product', bar='quotes',
                                       shared_bars=True).figure(self.engine).data), 1)

    def test_shared_top_n_and_other_reaggregation(self):
        frame = self.engine.one_way('product', 'quotes', ('conversion',), group_by=('model',), max_categories=1)
        self.assertEqual(frame['category'].unique().sort().to_list(), ['Home', 'Other'])
        other_b = frame.filter(pl.col('is_other') & (pl.col('model') == 'B'))
        self.assertEqual(other_b['quotes'][0], 5)
        self.assertEqual(other_b['conversion'][0], .4)  # 2/5, not average(1, .25)
        hidden = self.engine.one_way('product', 'quotes', group_by=('model',), max_categories=1, show_other=False)
        self.assertFalse(any(hidden['is_other']))
        explicit = self.engine.one_way('product', 'quotes', group_by=('model',), levels=('Travel', 'Home'))
        self.assertEqual(explicit['category'].to_list()[0], 'Travel')
        filtered = self.engine.one_way('product', 'quotes', group_by=('model',), filters=(Predicate('model', 'eq', 'A'),))
        self.assertEqual(filtered['model'].unique().to_list(), ['A'])

    def test_shared_numeric_bins_and_multiple_dimensions(self):
        bins = BinSpec(mode='explicit', edges=(0, 40, 100), labels=('Young', 'Older'))
        frame = self.engine.one_way('age', 'quotes', ('conversion',), bins=bins, group_by=('model',))
        self.assertEqual(frame.filter(pl.col('model') == 'A')['category'].to_list(), ['Young'])
        b = frame.filter((pl.col('model') == 'B') & (pl.col('category') == 'Young'))
        self.assertEqual(b['conversion'][0], .5)
        figure = OneWayPlot('Bins', x='age', bar='quotes', y='conversion', bins=bins,
                            group_by=('model',)).figure_from_data(frame, self.engine.metrics)
        self.assertEqual(list(figure.layout.xaxis.ticktext), ['Young', 'Older'])
        multi = self.engine.one_way('age', 'quotes', bins=bins, group_by=('model', 'product'))
        self.assertEqual(multi['quotes'].sum(), 42)
        self.assertIn('product', multi.columns)
        with self.assertRaises(ValueError):
            self.engine.one_way('product', 'quotes', group_by=('product',))
        with self.assertRaises(ValueError):
            self.engine.one_way('product', 'quotes', group_by=('missing',))

    def test_display_others_defaults_and_applied_control(self):
        from dashboard_engine import Control, DataTable
        from dashboard_engine.models import resolve_controls
        others = Control('others', 'checkbox', True)
        source = OneWayPlot('Controlled', 'product', 'quotes', y='conversion',
                            levels=('Home',), group_by='model', shared_bars=True,
                            display_others=others)
        shown = resolve_controls(source, {'others': True})
        hidden = resolve_controls(source, {'others': False})
        self.assertTrue(any(shown.data(self.engine)['is_other']))
        self.assertFalse(any(hidden.data(self.engine)['is_other']))
        self.assertIn('Other', shown.figure(self.engine).layout.xaxis.ticktext)
        self.assertNotIn('Other', hidden.figure(self.engine).layout.xaxis.ticktext)
        self.assertEqual(sum(hidden.figure(self.engine).data[0].y), 32)
        self.assertFalse(any(DataTable.from_plot('Data', hidden).data(self.engine)['is_other']))
        self.assertIs(OneWayPlot('Default', 'product', 'quotes').display_others, True)
        with self.assertRaises(TypeError):
            OneWayPlot('Removed', 'product', 'quotes', other_control=True)


if __name__ == '__main__':
    unittest.main()

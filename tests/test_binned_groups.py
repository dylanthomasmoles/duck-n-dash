"""Named and request-local numeric bands share preparation and query execution."""
from dataclasses import replace
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import duckdb
import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.reports import snapshot, to_html
from duckndash.views import ViewResults


METRICS = (
    d.Metric('quotes', 'COUNT(*)', null_value=0, fill='all'),
    d.Metric('sales', 'SUM(sold)', null_value=0),
    d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
    d.RollingMetric('conversion', name='moving'),
)
BAND = d.BinSpec(column='age', mode='explicit', edges=(0, 20, 40),
                 labels=('Young', 'Missing'), show_tails=False)
MANUAL = d.Column('age_band', """CASE WHEN isfinite(age) AND age >= 0 AND age < 20 THEN 'Young'
                                    WHEN isfinite(age) AND age >= 20 AND age <= 40 THEN 'Missing' END""")


def string_bands(frame):
    # The band's Enum carries interval order, unlike a raw SQL CASE.
    return frame.cast({name: pl.String for name, dtype in frame.schema.items() if isinstance(dtype, pl.Enum)})


class BinnedGroupsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'quotes.parquet'
        self.frame = pl.DataFrame({
            'age': [-1., 0., 10., 20., 40., 41., None, float('nan'), float('inf'), float('-inf')] * 2,
            'day': [date(2026, 1, 1)] * 10 + [date(2026, 1, 8)] * 10,
            'channel': ['A', 'B', 'A', 'B', 'A', 'B', 'A', 'B', 'A', 'B'] * 2,
            'sold': [0, 1, 0, 1, 1, 0, 0, 0, 1, 1] * 2,
            'value': list(range(10)) * 2,
        })
        self.frame.write_parquet(self.path)

    def engine(self, *columns, post=(), metrics=METRICS):
        engine = d.DuckDBEngine(d.Dataset(str(self.path), columns=columns, post_filter_columns=post), metrics)
        self.addCleanup(engine.close)
        return engine

    def test_band_metadata_is_limited_to_projected_source_columns(self):
        baseline = self.engine()
        collision = self.engine(*(d.Column(name, BAND) for name in (
            'category', 'scenario', 'metric', 'x_category', 'y_category', 'bin_left', 'draw')))
        for display in (
            d.BarPlot('Channel', 'channel', 'quotes'),
            d.OneWayPlot('Channel', 'channel', 'quotes', y='conversion', group_by='value'),
            d.HistogramPlot('Distribution', 'value', group_by='channel', marginal='box'),
            d.HeatmapPlot('Heatmap', 'channel', 'value', 'quotes', rank_by='quotes'),
        ):
            with self.subTest(display=type(display).__name__):
                actual = display.data(collision)
                expected = display.data(baseline)
                assert_frame_equal(actual, expected)
                assert_frame_equal(display.data(collision), expected)
                self.assertEqual(json.loads(display.figure(collision).to_json()),
                                 json.loads(display.figure(baseline).to_json()))
        for plot in (d.BarPlot('Channel', 'channel', 'quotes'),
                     d.OneWayPlot('Channel', 'channel', 'quotes', y='conversion')):
            self.assertEqual(json.loads(plot.figure_from_data(plot.data(collision), collision.metrics).to_json()),
                             json.loads(plot.figure(baseline).to_json()))
        scenario = collision.scenario_table('channel', 'A', ('quotes',), group_by='value')
        assert_frame_equal(scenario, baseline.scenario_table('channel', 'A', ('quotes',), group_by='value'))
        assert_frame_equal(collision.scenario_table('channel', 'A', ('quotes',), group_by='value'), scenario)
        # Actual band projections still retain their interval metadata.
        rows = collision.rows(('category', 'channel'))
        self.assertIsInstance(rows.schema['category'], pl.Enum)
        grouped = collision.query(d.QuerySpec(('quotes',), x='category'))
        self.assertEqual(grouped['category'].to_list(), ['Young', 'Missing', None])
        band_scenario = collision.scenario_table('category', 'Young', ('quotes',), group_by='channel')
        self.assertIsInstance(band_scenario.schema['scenario'], pl.Enum)
        self.assertEqual(band_scenario.schema['metric'], pl.String)
        self.assertEqual(collision.scenario_table('category', 'Young', ('quotes',), group_by='channel').schema,
                         band_scenario.schema)
        for options in ({'max_categories': None}, {'max_categories': 1}, {'max_categories': 2, 'show_other': False}):
            plot = d.BarPlot('Band categories', 'category', 'quotes', **options)
            frame = plot.data(collision)
            self.assertEqual(frame.schema['category'], pl.String)
            self.assertEqual(plot.figure(collision).layout.xaxis.ticktext,
                             plot.figure_from_data(frame, collision.metrics).layout.xaxis.ticktext)
        full = d.BarPlot('Band categories', 'category', 'quotes', max_categories=None)
        self.assertEqual(full.data(collision)['category'].to_list(), ['Young', 'Missing', None])
        self.assertTrue(d.BarPlot('Selected band', 'category', 'quotes', max_categories=1).data(collision)['is_other'].any())
        other = self.engine(d.Column('category', replace(BAND, labels=('Other', 'Missing'))))
        frame = other.one_way('category', 'quotes', levels=('Other',), show_other=True)
        self.assertCountEqual(frame.select('category', 'is_other').rows(), [('Other', False), ('Other', True)])
        self.assertTrue(to_html(snapshot('Bands', (full,), (full.name,), collision)))

    def test_text_metric_output_does_not_inherit_a_column_band(self):
        metric = d.Metric('category', 'MIN(channel)')
        baseline = self.engine(metrics=(metric,))
        collision = self.engine(d.Column('category', BAND), metrics=(metric,))
        spec = d.QuerySpec(('category',))
        assert_frame_equal(collision.query(spec), baseline.query(spec))
        assert_frame_equal(collision.query(spec), baseline.query(spec))

    def test_concurrent_inline_queries_restore_population_under_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event, current_thread

        ordinary = d.QuerySpec(('quotes',), group_by='channel')
        first = d.QuerySpec(('quotes',), group_by=BAND)
        another = replace(first, group_by=d.BinSpec(column='age', n=3))
        for second in (ordinary, another):
            for fail in (False, True):
                with self.subTest(second=second, fail=fail):
                    engine = self.engine()
                    expected_first = self.engine().query(first)
                    expected_second = self.engine().query(second)
                    active = Event()
                    waiting = Event()
                    release = Event()
                    original_compile = engine._compile
                    lock = engine._lock

                    class ObservedLock:
                        def __enter__(self):
                            if current_thread().name.startswith('second'):
                                waiting.set()
                            return lock.__enter__()

                        def __exit__(self, *args):
                            return lock.__exit__(*args)

                    def compile(spec):
                        if current_thread().name.startswith('first'):
                            self.assertEqual(engine._active_bands, (BAND,))
                            active.set()
                            if not release.wait(5):
                                raise AssertionError('First query was not released')
                            if fail:
                                raise RuntimeError('Controlled first-query failure')
                        return original_compile(spec)

                    with patch.object(engine, '_lock', ObservedLock()), patch.object(engine, '_compile', compile):
                        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='first') as pool1,                                 ThreadPoolExecutor(max_workers=1, thread_name_prefix='second') as pool2:
                            pending = pool1.submit(engine.query, first)
                            try:
                                self.assertTrue(active.wait(5))
                                following = pool2.submit(engine.query, second)
                                self.assertTrue(waiting.wait(5))
                            finally:
                                release.set()
                            if fail:
                                with self.assertRaisesRegex(RuntimeError, 'Controlled'):
                                    pending.result(timeout=5)
                            else:
                                assert_frame_equal(pending.result(timeout=5), expected_first)
                            assert_frame_equal(following.result(timeout=5), expected_second)
                    self.assertNotIn('age_band', engine.schema())
                    self.assertEqual(engine._report_source, 'prepared')
                    self.assertEqual(engine._population_depth, 0)
                    self.assertFalse(engine._active_bands)
                    self.assertIsNone(engine._inline_parent)
                    self.assertEqual(engine._connection.sql(
                        "SELECT view_name FROM duckdb_views() WHERE starts_with(view_name, '__de_band_')").fetchall(), [])
                    self.assertEqual(engine.query(d.QuerySpec(('quotes',)))['quotes'][0], self.frame.height)

    def test_post_filter_automatic_reference_segments_keep_primary_bands(self):
        pl.DataFrame({'age': [18, 20, 32, 35],
                      'day': [date(2026, 1, day) for day in (1, 2, 8, 9)]}).write_parquet(self.path)
        band = d.BinSpec(column='shift', n=2, lower_quantile=0, upper_quantile=1, show_tails=False)
        metrics = (d.Metric('quotes', 'COUNT(*)'),)
        post = (d.Column('shift', 'age+100'),)
        boundaries = ((date(2026, 1, 5), 'Later'),)
        for named in (False, True):
            with self.subTest(named=named):
                definitions = post + ((d.Column('shift_band', band),) if named else ())
                spec = d.QuerySpec(('quotes',), x='day', grain='daily',
                                   group_by='shift_band' if named else band)
                cold = self.engine(post=definitions, metrics=metrics)
                expected = cold.time_series_reference_periods(spec, modes='mean', boundaries=boundaries)
                warm = self.engine(post=definitions, metrics=metrics)
                primary = warm.query(spec)
                self.assertEqual(primary['shift_band'].to_list(), ['118-126', '118-126', '127-135', '127-135'])
                seen = []
                fetch = duckdb.DuckDBPyRelation.fetchall
                materialize = duckdb.DuckDBPyRelation.pl
                def capture(method):
                    def tracked(relation, *args, **kwargs):
                        seen.append(relation.explain().count('PARQUET_SCAN'))
                        return method(relation, *args, **kwargs)
                    return tracked
                with (patch.object(duckdb.DuckDBPyRelation, 'fetchall', capture(fetch)),
                      patch.object(duckdb.DuckDBPyRelation, 'pl', capture(materialize))):
                    actual = warm.time_series_reference_periods(spec, modes='mean', boundaries=boundaries)
                self.assertEqual(sum(seen), 0)
                self.assertEqual(len(warm._bin_metadata), 1)
                for index, ((_, _, _, a), (_, _, _, b)) in enumerate(zip(actual, expected, strict=True)):
                    assert_frame_equal(a, b)
                    self.assertEqual(a.schema['shift_band'], primary.schema['shift_band'])
                    self.assertEqual(a['quotes'].to_list(), [1.0, None] if index == 0 else [None, 1.0])
                plot = d.TimeSeriesPlot('Daily quotes', 'day', 'quotes', group_by=spec.group_by,
                                        average_lines='mean', reference_periods=dict(boundaries))
                figure = plot.figure(warm)
                refs = [trace for trace in figure.data if trace.meta['role'] == 'reference']
                self.assertEqual([trace.meta['group']['shift_band'] for trace in refs], ['118-126', '127-135'])
                self.assertEqual([shape.label.text for shape in figure.layout.shapes], ['1.0', '1.0'])
                report = snapshot('References', (plot,), (plot.name,), warm)
                exported = json.loads(report.sections[0].content)
                self.assertEqual([shape['label']['text'] for shape in exported['layout']['shapes']], ['1.0', '1.0'])

    def test_post_rank_band_assignments_use_original_reporting_population_and_scopes(self):
        frame = pl.DataFrame({
            'day': [date(2026, 1, n) for n in (1, 1, 2, 2, 3, 4, 5, 5, 8, 8, 9, 2)],
            'age': [18, 19, 20, 21, 25, 30, 32, 33, 35, None, 40, 10],
            'channel': ['A', 'B', 'A', 'B', 'A', 'B', 'A', 'B', 'A', 'A', 'A', 'A'],
            'sold': [1, 0, 1, 1, 0, 1, 1, 0, 1, 0, 1, 1],
            'market': ['keep'] * 11 + ['excluded'],
        })
        frame.write_parquet(self.path)
        rank = "CASE WHEN age IS NOT NULL THEN rank() OVER(ORDER BY age NULLS LAST) END"
        band = d.BinSpec('explicit', column='ranked', edges=(0, 7, 100),
                         labels=('Lower', 'Higher'), show_tails=False)
        metrics = (d.Metric('quotes', 'COUNT(*)', null_value=0, fill='all'),
                   d.Metric('sales', 'SUM(sold)', null_value=0, scope='selected'),
                   d.DerivedMetric('conversion', 'COALESCE(sales,0)/NULLIF(quotes,0)'))
        filters = (d.Predicate('market', 'eq', 'keep'),
                   d.Predicate('channel', 'eq', 'A', scope='selected'))
        boundaries = ((date(2026, 1, 5), 'Later'),)
        modes = {'quotes': 'mean', 'conversion': 'period'}
        end = date(2026, 1, 8)
        candidates = {}
        for named in (False, True):
            post = (d.Column('ranked', rank),) + ((d.Column('ranked_band', band),) if named else ())
            warm = self.engine(post=post, metrics=metrics)
            for start_day in (1, 2):
                start = date(2026, 1, start_day)
                spec = d.QuerySpec(('quotes', 'conversion'), x='day', grain='daily',
                                   group_by='ranked_band' if named else band, filters=filters, start=start, end=end)
                primary = warm.query(spec)
                scans = []
                execute = duckdb.DuckDBPyRelation.pl
                def record(relation, *args, **kwargs):
                    scans.append(relation.explain().count('PARQUET_SCAN'))
                    return execute(relation, *args, **kwargs)
                with patch.object(duckdb.DuckDBPyRelation, 'pl', record):
                    actual = warm.time_series_reference_periods(spec, modes=modes, boundaries=boundaries)
                self.assertEqual(sum(scans), 2)
                cold = self.engine(post=post, metrics=metrics)
                expected = cold.time_series_reference_periods(spec, modes=modes, boundaries=boundaries)
                for (_, _, _, a), (_, _, _, b) in zip(actual, expected, strict=True):
                    assert_frame_equal(a, b)
                    self.assertEqual(a.schema['ranked_band'], primary.schema['ranked_band'])
                # Independent SQL calculates rank and the CASE exactly once on
                # the shared parent population, then aggregates each segment.
                with duckdb.connect() as con:
                    con.register('facts', frame.to_arrow())
                    classified = con.sql(f"""
                        SELECT *, CASE WHEN ranked < 7 THEN 'Lower' WHEN ranked >= 7 THEN 'Higher' END AS band
                        FROM (SELECT *, {rank} AS ranked FROM facts WHERE market='keep' AND day BETWEEN ? AND ?)
                    """, params=[start, end]).pl()
                    con.register('classified', classified.to_arrow())
                    for (_, _, _, result), (left, right) in zip(actual, (
                        (start, date(2026, 1, 4)), (date(2026, 1, 5), end)), strict=True):
                        expected_rows = con.sql("""
                            WITH totals AS (SELECT band, count(*) AS quotes,
                              SUM(CASE WHEN channel='A' THEN sold ELSE 0 END) AS sales
                              FROM classified WHERE day BETWEEN ? AND ? GROUP BY band)
                            SELECT g.band, coalesce(t.quotes, 0)::DOUBLE / ? AS quotes,
                                   t.sales / NULLIF(t.quotes,0) AS conversion
                            FROM (SELECT DISTINCT band FROM classified) g
                            LEFT JOIN totals t ON g.band IS NOT DISTINCT FROM t.band
                            ORDER BY band NULLS LAST
                        """, params=[left, right, (right-left).days + 1]).pl().rename({'band': 'ranked_band'})
                        assert_frame_equal(string_bands(result).sort('ranked_band', nulls_last=True), expected_rows)
                if named:
                    for (_, _, _, a), (_, _, _, b) in zip(actual, candidates[start_day], strict=True):
                        assert_frame_equal(a, b)
                else:
                    candidates[start_day] = actual
                # A full primary mean is reused for each eligible segment.
                with patch.object(warm, '_compile_time', side_effect=AssertionError('Cached means missed')):
                    warm.time_series_reference_periods(replace(spec, metrics=('quotes',)), modes='mean',
                                                       boundaries=boundaries)
                view = d.DataView('Ranked', spec)
                plot = d.TimeSeriesPlot.from_view('Ranked plot', view, y=spec.metrics,
                                                  average_lines=modes, reference_periods=dict(boundaries))
                chart = plot.figure(warm)
                refs = [trace for trace in chart.data if trace.meta['role'] == 'reference']
                for trace in refs:
                    group = trace.meta['group']['ranked_band']
                    index = int(trace.meta['reference_period'] == 'Later')
                    reference = actual[index][3]
                    match = reference.filter(pl.col('ranked_band').is_null() if group is None
                                             else pl.col('ranked_band') == group)
                    self.assertEqual(set(trace.y), {match[trace.meta['metric']][0]})
                self.assertEqual(len(refs), len(chart.layout.shapes))
                exported = json.loads(snapshot('Ranked', (plot,), (plot.name,), warm).sections[0].content)
                exported_refs = [trace for trace in exported['data'] if trace['meta']['role'] == 'reference']
                self.assertEqual([trace['y'] for trace in exported_refs], [list(trace.y) for trace in refs])
                self.assertEqual([shape['label']['text'] for shape in exported['layout']['shapes']],
                                 [shape.label.text for shape in chart.layout.shapes])
                self.assertEqual(len(refs), primary.select('ranked_band', (pl.col('day') >= date(2026, 1, 5)).alias('later')).unique().height * 2)
        # The same later segment under a different parent population has
        # different rank memberships and therefore different period ratios.
        self.assertFalse(candidates[1][1][3].equals(candidates[2][1][3]))

    def test_native_decimal_bounds_across_preparation_stages_and_axis(self):
        from decimal import Decimal

        D = Decimal
        metrics = (d.Metric('quotes', 'COUNT(*)'),)
        values = [
            D('9.000000000000000000'), D('9.999999999999999999'),
            D('10.000000000000000000'), D('10.000000000000000001'),
            D('11.000000000000000000'),
        ]
        band = d.BinSpec('explicit', column='premium', edges=(D('9'), D('10'), D('11')),
                         labels=('Under 10', '10 and above'), show_tails=False)
        # The original three-row reproduction.
        pl.DataFrame({'premium': pl.Series(values[1:4], dtype=pl.Decimal(24, 18))}).write_parquet(self.path)
        spec = d.QuerySpec(('quotes',), group_by=band)
        inline = self.engine(metrics=metrics)
        named = self.engine(d.Column('premium_band', band), metrics=metrics)
        post = self.engine(post=(d.Column('premium_band', band),), metrics=metrics)
        manual = self.engine(d.Column('premium_band', """CASE WHEN premium >= 9 AND premium < 10 THEN 'Under 10'
                              WHEN premium >= 10 AND premium <= 11 THEN '10 and above' END"""), metrics=metrics)
        actual = inline.query(spec)
        self.assertEqual(actual['quotes'].to_list(), [1, 2])
        for other in (named, post):
            assert_frame_equal(actual, other.query(spec))
        assert_frame_equal(string_bands(actual).sort('premium_band'),
                           manual.query(replace(spec, group_by='premium_band')).sort('premium_band'))
        axis = inline.one_way('premium', 'quotes', bins=band)
        self.assertEqual(axis['quotes'].to_list(), [1, 2])
        self.assertEqual(inline.histogram('premium', bins=band)['count'].to_list(), [1, 2])
        self.assertEqual(inline.bin_edges('premium', band), band.edges)
        self.assertTrue(all(isinstance(edge, D) for edge in inline.bin_edges('premium', band)))

        # Endpoints, fractional boundaries, unclassified values and open tails.
        extended = [D('8.999999999999999999'), *values, D('11.000000000000000001'), None]
        pl.DataFrame({'premium': pl.Series(extended, dtype=pl.Decimal(24,18))}).write_parquet(self.path)
        with_tails = replace(band, show_tails=True)
        result = inline.query(replace(spec, group_by=with_tails))
        self.assertEqual(result['quotes'].to_list(), [1, 2, 3, 1, 1])
        self.assertEqual(result['quotes'].sum(), len(extended))
        self.assertEqual(inline.query(spec)['quotes'].to_list(), [2, 3, 3])
        open_edges = replace(band, edges=(float('-inf'), D('10.000000000000000001'), float('inf')))
        self.assertEqual(inline.query(replace(spec, group_by=open_edges))['quotes'].to_list(), [4, 3, 1])
        inline_axis = inline.one_way('premium', 'quotes', bins=open_edges)
        self.assertEqual(inline_axis['quotes'].to_list(), [4, 3, 1])
        # Numerically equal float and decimal edges require different cache
        # identities because DOUBLE comparison can round source decimals.
        float_edges = replace(band, edges=(9., 10., 11.))
        self.assertNotEqual(float_edges, band)
        inline.one_way('premium', 'quotes', bins=float_edges)
        self.assertEqual(inline.one_way('premium', 'quotes', bins=band)['quotes'].to_list(), [2, 3, 1])

    def test_wide_integer_and_decimal_automatic_edges(self):
        from decimal import Decimal

        D = Decimal
        metrics = (d.Metric('quotes', 'COUNT(*)'),)
        base = 2**53 + 1
        frame = pl.DataFrame({'amount': [base-1, base, base+1, base+2, base+3, None]})
        with d.DuckDBEngine.from_frame(frame, metrics) as engine:
            band = d.BinSpec('explicit', column='amount', edges=(base, base+1, base+2),
                             labels=('First', 'Second'), show_tails=True)
            result = engine.query(d.QuerySpec(('quotes',), group_by=band))
            self.assertEqual(result['amount_band'].to_list(), [f'Under {base}', 'First', 'Second', f'Above {base+2}', None])
            self.assertEqual(result['quotes'].to_list(), [1, 1, 2, 1, 1])
            self.assertEqual(engine.one_way('amount', 'quotes', bins=band)['quotes'].to_list(), [1, 1, 2, 1, 1])
            for mode in ('equal_width', 'quantile'):
                automatic = d.BinSpec(mode, column='amount', n=4, lower_quantile=0,
                                      upper_quantile=1, show_tails=False)
                edges = engine.bin_edges('amount', automatic)
                self.assertEqual(edges, tuple(range(base-1, base+4)))
                self.assertTrue(all(isinstance(edge, (int, D)) for edge in edges))
                counts = [1, 1, 1, 2, 1]
                self.assertEqual(engine.query(d.QuerySpec(('quotes',), group_by=automatic))['quotes'].to_list(), counts)
                self.assertEqual(engine.one_way('amount', 'quotes', bins=automatic)['quotes'].to_list(), counts)
        decimal = pl.DataFrame({'amount': pl.Series([D('9.999999999999999999'), D('10'),
                    D('10.000000000000000001'), None], dtype=pl.Decimal(24,18))})
        with d.DuckDBEngine.from_frame(decimal, metrics) as engine:
            for mode in ('equal_width', 'quantile'):
                automatic = d.BinSpec(mode, column='amount', n=2, lower_quantile=0,
                                      upper_quantile=1, show_tails=False)
                edges = engine.bin_edges('amount', automatic)
                self.assertEqual(edges, (D('9.999999999999999999'), D('10'), D('10.000000000000000001')))
                self.assertTrue(all(isinstance(edge, D) for edge in edges))
                self.assertEqual(engine.query(d.QuerySpec(('quotes',), group_by=automatic))['quotes'].to_list(), [1, 2, 1])
                self.assertEqual(engine.one_way('amount', 'quotes', bins=automatic)['quotes'].to_list(), [1, 2, 1])
                self.assertEqual(engine.histogram('amount', bins=automatic)['count'].to_list(), [1, 2])
                chart = d.HistogramPlot('Decimal bins', 'amount', bins=automatic, marginal='box')
                self.assertEqual(len(chart.figure(engine).data), 2)
            self.assertTrue(all(isinstance(edge, D) for edges in engine._bin_metadata.values() for edge in edges))
        # A logical midpoint may be finer than the maximum native DECIMAL
        # scale. Its left and right comparisons still identify separate rows.
        adjacent = pl.DataFrame({'amount': pl.Series([D('9.999999999999999999'), D('10')],
                                                    dtype=pl.Decimal(38, 18))})
        with d.DuckDBEngine.from_frame(adjacent, metrics) as engine:
            automatic = d.BinSpec(column='amount', n=2, lower_quantile=0, upper_quantile=1)
            self.assertEqual(engine.bin_edges('amount', automatic)[1], D('9.9999999999999999995'))
            self.assertEqual(engine.query(d.QuerySpec(('quotes',), group_by=automatic))['quotes'].to_list(), [1, 1])
            self.assertEqual(engine.one_way('amount', 'quotes', bins=automatic)['quotes'].to_list(), [1, 1])
        point = pl.DataFrame({'amount': pl.Series([D('9.999999999999999999')]*2, dtype=pl.Decimal(24,18))})
        with d.DuckDBEngine.from_frame(point, metrics) as engine:
            automatic = d.BinSpec(column='amount', mode='quantile')
            self.assertEqual(engine.bin_edges('amount', automatic), (D('9.999999999999999999'),))
            self.assertEqual(engine.query(d.QuerySpec(('quotes',), group_by=automatic))['quotes'].to_list(), [2])

    def test_float_axis_infinity_behavior_is_preserved(self):
        values = [-float('inf'), -1., 0., 1., 2., float('inf'), float('nan'), None]
        metrics = (d.Metric('quotes', 'COUNT(*)'),)
        with d.DuckDBEngine.from_frame(pl.DataFrame({'amount': values}), metrics) as engine:
            band = d.BinSpec('explicit', column='amount', edges=(0., 1.), show_tails=True)
            grouped = engine.query(d.QuerySpec(('quotes',), group_by=band))
            self.assertEqual(grouped['quotes'].to_list(), [1, 2, 1, 4])
            axis = engine.one_way('amount', 'quotes', bins=band)
            self.assertEqual(axis['quotes'].to_list(), [1, 2, 2, 1])
            whole = replace(band, edges=(float('-inf'), float('inf')), show_tails=False)
            self.assertEqual(engine.query(d.QuerySpec(('quotes',), group_by=whole))['quotes'].to_list(), [4, 4])
            self.assertEqual(engine.one_way('amount', 'quotes', bins=whole)['quotes'].to_list(), [6, 1])

    def test_named_and_inline_sql_parity_order_filters_and_nulls(self):
        inline, named, manual = self.engine(), self.engine(d.Column('age_band', BAND)), self.engine(MANUAL)
        spec = d.QuerySpec(('quotes', 'sales', 'conversion'), group_by=[BAND])
        result = inline.query(spec)
        assert_frame_equal(result, named.query(replace(spec, group_by='age_band')))
        self.assertEqual(result['age_band'].to_list(), ['Young', 'Missing', None])
        self.assertEqual(result['quotes'].to_list(), [4, 4, 12])
        self.assertEqual(result['quotes'].sum(), inline.query(d.QuerySpec(('quotes',)))['quotes'][0])
        assert_frame_equal(string_bands(result).sort('age_band'),
                           manual.query(replace(spec, group_by='age_band')).sort('age_band'))
        self.assertEqual(named.schema()['age_band'], 'VARCHAR')
        self.assertEqual(named.filter_options('age_band'), ('Young', 'Missing'))
        selection = (d.Predicate('age_band', 'eq', 'Missing'),)
        self.assertEqual(named.query(d.QuerySpec(('quotes',), filters=selection))['quotes'][0], 4)
        with patch.object(named, '_compile', side_effect=AssertionError('Matching named band missed cache')):
            assert_frame_equal(result, named.query(spec))

    def test_explicit_tails_and_safe_custom_labels(self):
        band = replace(BAND, labels=("New 'driver'", 'Missing'), show_tails=True)
        engine = self.engine()
        frame = engine.query(d.QuerySpec(('quotes',), group_by=band))
        self.assertEqual(frame['age_band'].to_list(), ['Under 0', "New 'driver'", 'Missing', 'Above 40', None])
        self.assertEqual(frame['quotes'].to_list(), [2, 4, 4, 2, 8])
        rows = engine.rows(('value', 'sold'), group_by=(group for group in (band,)))
        self.assertEqual(rows.columns, ['value', 'sold', 'age_band'])
        self.assertEqual(rows.height, self.frame.height)
        with self.assertRaisesRegex(ValueError, 'unique'):
            engine.query(d.QuerySpec(('quotes',), group_by=replace(band, labels=('Under 0', 'Missing'))))

    def test_named_filter_choices_and_apply(self):
        script = f"""
import duckndash as d
band = d.BinSpec('explicit', column='age', edges=(0,20,40), labels=('Young','Missing'), show_tails=False)
d.Dashboard('Filter bands', d.Dataset({str(self.path)!r}, columns=(d.Column('age_band',band),)),
    (d.Metric('quotes','COUNT(*)'),),
    filters=d.FilterGroup('Age',d.Filter('age_band')),
    plots=(d.KPICard('Count','quotes'),)).render()
"""
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.addCleanup(app.session_state['dashboard:Filter bands:engine'][1].close)
        choice = app.multiselect(key='Filter bands:filter:Age:0')
        self.assertEqual(choice.options, ['Young', 'Missing'])
        choice.set_value(['Missing'])
        app.button(key='FormSubmitter:Filter bands:filter:Age:form-Apply filters').click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value, '4')

    def test_edges_empty_constant_refresh_and_declaration_order(self):
        for mode in ('equal_width', 'quantile'):
            band = d.BinSpec(mode, column='age', n=3, lower_quantile=0, upper_quantile=1)
            engine = self.engine(d.Column('age_band', band))
            spec = d.QuerySpec(('quotes',), group_by=band)
            before = engine.query(spec)
            self.assertEqual(before['quotes'].sum(), self.frame.height)
            self.frame.with_columns(pl.when(pl.col('age').is_finite()).then(pl.col('age') + 100)
                                    .otherwise(pl.col('age')).alias('age')).write_parquet(self.path)
            changed = engine.query(spec)
            self.assertNotEqual(before['age_band'].to_list(), changed['age_band'].to_list())
            engine.refresh()
            assert_frame_equal(changed, engine.query(spec))
            self.frame.write_parquet(self.path)
        for values in ([], [None, float('nan'), float('inf')], [5., 5.]):
            frame = pl.DataFrame({'age': pl.Series(values, dtype=pl.Float64)})
            with d.DuckDBEngine.from_frame(frame, METRICS) as e:
                result = e.query(d.QuerySpec(('quotes',), group_by=d.BinSpec(column='age')))
                self.assertEqual(result['quotes'].sum() or 0, len(values))
        e = self.engine(d.Column('double_age', 'age * 2'),
                        d.Column('double_band', d.BinSpec(column='double_age', n=2)),
                        d.Column('band_copy', 'double_band'))
        self.assertEqual(e.schema()['band_copy'], 'VARCHAR')
        with self.assertRaisesRegex(ValueError, 'Unknown bin source'):
            self.engine(d.Column('band', d.BinSpec(column='later')), d.Column('later', 'age * 2'))

    def test_validation_and_independent_shapes(self):
        e = self.engine()
        auto = d.BinSpec(column='age', n=2)
        for grouping in (d.BinSpec(), d.BinSpec(column='unknown'), d.BinSpec(column='channel'),
                         (BAND, auto), (BAND, 'AGE_BAND'), '__de_output'):
            with self.subTest(grouping=grouping), self.assertRaises(ValueError):
                e.query(d.QuerySpec(('quotes',), group_by=grouping))
        with self.assertRaises(ValueError):
            e.query(d.QuerySpec(('quotes',), x='age_band', group_by=BAND))
        with self.assertRaises(ValueError):
            e.histogram('value', bins=BAND)
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            self.engine(d.Column('age_band', 'CAST(age AS VARCHAR)')).query(d.QuerySpec(('quotes',), group_by=BAND))
        mixed = d.QuerySpec(('quotes',), group_by=(g for g in ('channel', BAND)))
        self.assertEqual(mixed.group_by, ('channel', BAND))
        first = e.query(mixed)
        e.query(replace(mixed, group_by=('channel', auto)))
        assert_frame_equal(first, e.query(mixed))
        self.assertNotIn('age_band', e.schema())
        both = self.engine(d.Column('age_band', BAND), d.Column('automatic', auto))
        self.assertEqual(both.query(d.QuerySpec(('quotes',), group_by=('age_band', 'automatic')))['quotes'].sum(), 20)

    def test_scopes_and_group_exclusions_match_manual_sql(self):
        metrics = METRICS + (d.Metric('scoped', 'SUM(sold)', scope='customer'),
                             d.Metric('total', 'COUNT(*)', exclude_group_by=('age_band',)),
                             d.DerivedMetric('share', 'quotes / NULLIF(total,0)'))
        inline, manual = self.engine(metrics=metrics), self.engine(MANUAL, metrics=metrics)
        filters = (d.Predicate('channel', 'eq', 'A', scope='customer'),
                   d.Predicate('value', 'range', (1, 8)))
        spec = d.QuerySpec(('quotes', 'sales', 'conversion', 'scoped', 'share'),
                           group_by=(BAND, 'channel'), filters=filters)
        assert_frame_equal(string_bands(inline.query(spec)).sort('age_band', 'channel'),
                           manual.query(replace(spec, group_by=('age_band', 'channel')))
                           .sort('age_band', 'channel'))

    def test_matching_metadata_and_refresh_of_changed_definitions(self):
        band = d.BinSpec(column='age', n=2)
        engine = self.engine(d.Column('age_band', band), d.Column('another', band))
        self.assertEqual(len(engine._bin_metadata), 1)
        before = engine.query(d.QuerySpec(('quotes',), group_by='age_band'))
        engine.dataset = replace(engine.dataset, columns=(d.Column('age_band', BAND),))
        after = engine.query(d.QuerySpec(('quotes',), group_by='age_band'))
        self.assertNotEqual(before['age_band'].to_list(), after['age_band'].to_list())
        self.assertEqual(after['age_band'].to_list(), ['Young', 'Missing', None])

    def test_combined_oom_and_population_restore(self):
        engine = self.engine()
        band = d.BinSpec(column='age', n=2)
        a = d.TimeSeriesPlot('A', 'day', 'quotes', group_by=band)
        b = d.TimeSeriesPlot('B', 'day', 'sales', group_by=band)
        resolver = ViewResults(engine)
        resolver.plan((a, b), ())
        compile = engine._compile
        def fail_combined(spec):
            if len(spec.metrics) > 1:
                raise duckdb.OutOfMemoryException('test combined query')
            return compile(spec)
        with patch.object(engine, '_compile', side_effect=fail_combined):
            self.assertEqual(resolver.prepare(a)[0]['quotes'].sum(), 20)
            self.assertEqual(resolver.prepare(b)[0]['sales'].sum(), self.frame['sold'].sum())
        self.assertEqual(len(resolver.failures), 1)
        self.assertNotIn('age_band', engine.schema())
        self.assertEqual(engine._report_source, 'prepared')
        self.assertEqual(len(engine._bin_metadata), 1)
        self.assertEqual(engine.query(d.QuerySpec(('quotes',)))['quotes'][0], 20)
        # Nested analytical calls can choose a different local definition,
        # even when it has the same generated output name.
        outer = engine._canonical_query(d.QuerySpec(('quotes',), group_by=band))
        with engine._lock, engine._population((), outer):
            report_source = engine._report_source
            inner = engine.query(d.QuerySpec(('quotes',), group_by=BAND))
            self.assertEqual(inner['age_band'].to_list(), ['Young', 'Missing', None])
            self.assertEqual(engine._report_source, report_source)
            self.assertEqual(engine._active_bands, (band,))
        self.assertNotIn('age_band', engine.schema())


    def test_every_display_and_engine_operation(self):
        named = self.engine(d.Column('age_band', BAND))
        inline = self.engine()
        for factory in (
            lambda g: d.TimeSeriesPlot('trend', 'day', ('quotes', 'conversion'), group_by=g, average_lines='mean'),
            lambda g: d.XYPlot('xy', 'value', 'quotes', group_by=g),
            lambda g: d.OneWayPlot('one', 'channel', 'quotes', y='conversion', group_by=g, max_categories=1, shared_bars=True),
            lambda g: d.BarPlot('bars', 'channel', 'quotes', group_by=g, max_categories=1),
            lambda g: d.HistogramPlot('hist', 'value', group_by=g, marginal='box'),
            lambda g: d.BoxPlot('box', 'value', group_by=g),
            lambda g: d.ScatterPlot('scatter', 'value', 'sold', group_by=g, max_rows=6, hover_columns='channel'),
            lambda g: d.LinePlot('lines', 'value', 'sold', group_by=g),
            lambda g: d.ScenarioTable('scenario', 'channel', 'A', ('quotes',), group_by=g),
        ):
            p, q = factory(BAND), factory('age_band')
            with self.subTest(display=p.name):
                assert_frame_equal(p.data(inline), q.data(named))
                if isinstance(p, d.BasePlot):
                    self.assertEqual(json.loads(p.figure(inline).to_json()), json.loads(q.figure(named).to_json()))
                    assert_frame_equal(d.DataTable.from_plot('Table', p).data(inline), p.data(inline))
        spec = d.BootstrapSpec(('quotes', 'conversion'), group_by=BAND, draws=10, seed=12)
        first = inline.bayesian_bootstrap(spec)
        second = named.bayesian_bootstrap(replace(spec, group_by='age_band'))
        assert_frame_equal(first.draws, second.draws)
        assert_frame_equal(first.observed, second.observed)
        self.assertEqual(first.group_by, ('age_band',))
        manual = self.engine(MANUAL).bayesian_bootstrap(replace(spec, group_by='age_band'))
        assert_frame_equal(string_bands(first.draws).sort('draw', 'age_band'),
                           manual.draws.sort('draw', 'age_band'))
        child = d.HistogramPlot('Histogram', 'conversion', group_by='age_band')
        bootstrap_display = d.BootstrapDisplay('Bootstrap', spec, child)
        self.assertTrue(snapshot('Bootstrap', (bootstrap_display,), ('Bootstrap',), inline).sections)
        view = d.DataView('Overall', d.QuerySpec(('quotes',), group_by=BAND))
        chart = d.BarPlot.from_view('Band axis', view, y='quotes')
        self.assertEqual(chart.figure(inline).layout.xaxis.ticktext, ('Young', 'Missing', 'Missing'))
        report = to_html(snapshot('Bands', (chart, d.DataTable.from_view('Table', view)), ('Band axis', 'Table'), inline))
        self.assertIn('Young', report)

    def test_rolling_and_segment_references_match_warm_cold_named_inline(self):
        named = self.engine(d.Column('age_band', BAND))
        inline = self.engine()
        spec = d.QuerySpec(('quotes', 'sales'), x='day', grain='daily', group_by=BAND)
        named.query(spec)
        inline.query(spec)
        derived = replace(spec, metrics=('conversion', 'moving'))
        with patch.object(inline, '_compile', side_effect=AssertionError('Compatible cached input missed')):
            assert_frame_equal(inline.query(derived), named.query(derived))
        references = replace(spec, metrics=('quotes', 'conversion'))
        bounds = ((date(2026, 1, 5), 'later'),)
        for modes in ('mean', 'period'):
            first = inline.time_series_reference_periods(references, modes=modes, boundaries=bounds)
            cold = self.engine()
            second = cold.time_series_reference_periods(references, modes=modes, boundaries=bounds)
            for (start, stop, label, a), (_, _, _, b) in zip(first, second, strict=True):
                assert_frame_equal(a.sort('age_band'), b.sort('age_band'))

    def test_segment_absent_bands_fill_zero_warm_vs_cold(self):
        band = d.BinSpec(column='age', mode='explicit', edges=(0, 20, 40), show_tails=False)
        frame = pl.DataFrame({'age': [10, 30], 'day': [date(2026, 1, 1), date(2026, 1, 8)]})
        spec = d.QuerySpec(('quotes',), x='day', grain='daily', group_by=band)
        boundaries = ((date(2026, 1, 5), 'New'),)
        with d.DuckDBEngine.from_frame(frame, METRICS) as cold, d.DuckDBEngine.from_frame(frame, METRICS) as warm:
            warm.query(spec)
            expected = cold.time_series_reference_periods(spec, modes='mean', boundaries=boundaries)
            actual = warm.time_series_reference_periods(spec, modes='mean', boundaries=boundaries)
            for (_, _, _, a), (_, _, _, b) in zip(actual, expected, strict=True):
                assert_frame_equal(a.sort('age_band'), b.sort('age_band'))
                self.assertIn(0, a['quotes'].to_list())

    def test_post_filter_sources_and_rolling_restrictions(self):
        band = d.BinSpec(column='shift', n=2, lower_quantile=0, upper_quantile=1)
        post = (d.Column('shift', 'age + 100'), d.Column('shift_band', band),
                d.Column('copy', 'shift_band'), d.Column('upfront_band', BAND))
        e = self.engine(post=post)
        inline = self.engine(post=(post[0],))
        for channel in ('A', 'B'):
            spec = d.QuerySpec(('quotes',), group_by=band, filters=(d.Predicate('channel', 'eq', channel),))
            assert_frame_equal(e.query(spec), inline.query(spec))
        with self.assertRaisesRegex(ValueError, 'Post-filter'):
            e.query(d.QuerySpec(('quotes',), filters=(d.Predicate('shift_band', 'eq', 'foo'),)))
        with self.assertRaisesRegex(ValueError, 'Post-filter'):
            inline.query(d.QuerySpec(('moving',), x='day', grain='daily', group_by=band))
        self.assertNotIn('shift_band', inline.schema())
        stable = self.engine(post=(d.Column('stable', d.BinSpec(column='age', n=2)),))
        categories = []
        for channel in ('A', 'B'):
            frame = stable.query(d.QuerySpec(('quotes',), group_by='stable',
                                             filters=(d.Predicate('channel', 'eq', channel),)))
            categories.append(frame.schema['stable'].categories.to_list())
        self.assertEqual(categories[0], categories[1])

    def test_batch_cache_filter_return_export_and_hidden_inline(self):
        band = "d.BinSpec(column='age', n=2, lower_quantile=0, upper_quantile=1)"
        script = f"""
import duckndash as d
band = {band}
named = d.Column('age_band', band)
metrics = (d.Metric('quotes', 'COUNT(*)'), d.Metric('sales', 'SUM(sold)'),
           d.DerivedMetric('conversion', 'sales/NULLIF(quotes,0)'))
d.Dashboard('Bands', d.Dataset({str(self.path)!r}, columns=(named,)), metrics,
    filters=d.FilterGroup('Channel', d.Filter('channel', options=('A','B'))),
    plots=(d.TimeSeriesPlot('Q','day','quotes',group_by=band),
           d.TimeSeriesPlot('S','day','sales',group_by='age_band'),
           d.TimeSeriesPlot.from_view('C', d.DataView('Conversion',
                d.QuerySpec(('conversion',), x='day', grain='daily', group_by=band)), y='conversion'),
           d.DataTable('Table',query=d.QuerySpec(('quotes','conversion'),x='day',grain='daily',group_by=band)),
           d.TimeSeriesPlot('Hidden','day','quotes',group_by=d.BinSpec(column='value')))).render()
"""
        app = AppTest.from_string(script)
        app.session_state['Bands:plots'] = ['Q', 'S', 'C', 'Table']
        main, edges = [], []
        compile = d.DuckDBEngine._compile
        discover = d.DuckDBEngine._discover_edges
        def track_compile(engine, spec):
            main.append(spec)
            return compile(engine, spec)
        def track_edges(engine, column, spec, source, population=None, **options):
            if spec.mode != 'explicit' and not engine._bin_metadata:
                edges.append(column)
            return discover(engine, column, spec, source, population, **options)
        with (patch.object(d.DuckDBEngine, '_compile', track_compile),
              patch.object(d.DuckDBEngine, '_discover_edges', track_edges)):
            app.run()
            self.assertFalse(app.exception)
            self.assertEqual((len(edges), len(main)), (1, 1))
            self.assertEqual(list(app.dataframe[0].value.columns), ['day', 'age_band', 'quotes', 'conversion'])
            engine = app.session_state['dashboard:Bands:engine'][1]
            self.addCleanup(engine.close)
            app.multiselect(key='Bands:filter:Channel:0').set_value(['A'])
            apply = app.button(key='FormSubmitter:Bands:filter:Channel:form-Apply filters')
            apply.click().run()
            self.assertEqual((len(edges), len(main)), (1, 2))
            app.multiselect(key='Bands:filter:Channel:0').set_value([])
            apply.click().run()
            app.button(key='Bands:generate_report').click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertEqual((len(edges), len(main)), (1, 2))
            self.assertEqual({key[0] for key in engine._bin_metadata}, {'age'})
            html = app.session_state['dashboard:Bands:engine:report'][1]
            self.assertIn(b'Age Band', html)
            self.assertIn(b'Table', html)


if __name__ == '__main__':
    unittest.main()

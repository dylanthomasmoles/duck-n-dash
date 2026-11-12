"""Repeatable local smoke benchmark; not a production capacity guarantee.

uv run python scripts/benchmark.py --rows 1000000
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
import resource
import sys
import tempfile
from time import perf_counter

import duckdb
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard_engine import Dataset, DuckDBEngine, Metric, QuerySpec, RollingMetric, CalendarWindow, Control, BinSpec, HistogramPlot, BoxPlot, HeatmapPlot, DoubleLiftPlot
from dashboard_engine.models import resolve_controls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=1_000_000)
    args = parser.parse_args()
    if args.rows < 1:
        parser.error('--rows must be positive')
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'benchmark.parquet'
        with duckdb.connect(config={'memory_limit': '512MB', 'threads': 2}) as con:
            con.execute(f"""COPY (SELECT DATE '2025-01-01' + CAST(i % 365 AS INTEGER) AS day,
                'segment-' || CAST(i % 7 AS VARCHAR) AS segment,
                1::BIGINT AS quotes, CAST(hash(i) % 10000 AS DOUBLE) / 100 AS income,
                hash(i + 1) AS payload1, hash(i + 2) AS payload2,
                hash(i + 3) AS payload3, hash(i + 4) AS payload4
                FROM range({args.rows}) t(i)) TO '{path}' (FORMAT PARQUET)""")
        dataset = Dataset(str(path), time_column='day', missing_dates='no_activity',
                          preparation_sql='''SELECT *, 10.0::DOUBLE AS current_prediction,
                              8.0 + CAST(payload1 % 41 AS DOUBLE)/10 AS candidate_prediction,
                              CAST(payload2 % 5 + 1 AS DOUBLE) AS exposure FROM source''')
        metrics = (Metric('quotes', 'SUM(quotes)', additive=True),
                   Metric('nipq', 'SUM(income)/NULLIF(SUM(quotes),0)'),
                   RollingMetric('quotes', CalendarWindow(periods=28)),
                   RollingMetric('nipq', CalendarWindow(periods=28)))
        query = QuerySpec(('quotes_28d', 'nipq_28d'), grain='weekly', group_by=('segment',),
                          start=date(2025, 6, 1), end=date(2025, 8, 31))

        def session(_=None):
            with DuckDBEngine(dataset, metrics) as engine:
                start = perf_counter()
                result = engine.query(query)
                cold = perf_counter() - start
                start = perf_counter()
                engine.query(query)
                warm = perf_counter() - start
                return dict(query_seconds=round(cold, 4), cached_seconds=round(warm, 4), result_rows=result.height)

        period = Control('period', 'number', 28)
        configurable = metrics[:2] + (
            RollingMetric('quotes', CalendarWindow(periods=period), name='quotes_28d'),
            RollingMetric('nipq', CalendarWindow(periods=period), name='nipq_28d'),
        )
        with DuckDBEngine(dataset, metrics) as engine:
            start = perf_counter()
            fixed_result = engine.query(query)
            fixed_seconds = perf_counter() - start
        with DuckDBEngine(dataset, resolve_controls(configurable, {'period': 28})) as engine:
            start = perf_counter()
            configurable_result = engine.query(query)
            configurable_seconds = perf_counter() - start
            assert_frame_equal(fixed_result, configurable_result, rel_tol=1e-10, abs_tol=1e-10)
            connection = engine._connection
            start = perf_counter()
            engine.set_metrics(resolve_controls(configurable, {'period': 14}))
            update_seconds = perf_counter() - start
            start = perf_counter()
            engine.query(query)
            changed_seconds = perf_counter() - start
            start = perf_counter()
            engine.set_metrics(resolve_controls(configurable, {'period': 28}))
            assert_frame_equal(engine.query(query), fixed_result, rel_tol=1e-10, abs_tol=1e-10)
            switch_back_seconds = perf_counter() - start
            assert engine._connection is connection
        control_comparison = dict(
            fixed_seconds=round(fixed_seconds, 6),
            configurable_seconds=round(configurable_seconds, 6),
            definition_update_seconds=round(update_seconds, 6),
            changed_window_query_seconds=round(changed_seconds, 6),
            switch_back_cached_seconds=round(switch_back_seconds, 6),
        )

        with DuckDBEngine(dataset, metrics) as engine:
            start = perf_counter()
            histogram = engine.histogram('income', group_by='segment', bins=BinSpec(n=10))
            histogram_seconds = perf_counter() - start
            start = perf_counter()
            boxes = engine.box_summary('income', group_by='segment')
            box_seconds = perf_counter() - start
            groups = min(args.rows, 7)
            assert histogram['count'].sum() == args.rows
            assert boxes['count'].sum() == args.rows
            assert histogram.height <= groups * 12
            assert boxes.height == groups
            plot = HistogramPlot('Income distribution', 'income', group_by='segment', marginal='box')
            figure = plot.figure_from_data(histogram, box_frame=boxes)
            assert all(trace.type in ('bar', 'box') for trace in figure.data)
            assert all(trace.x is None and trace.boxpoints is False for trace in figure.data if trace.type == 'box')
            assert sum(len(trace.x) for trace in figure.data if trace.type == 'bar') == histogram.height
            standalone = BoxPlot('Income boxes', 'income', group_by='segment').figure_from_data(boxes)
            assert sum(len(trace.q1) for trace in standalone.data) == boxes.height
            start = perf_counter()
            assert_frame_equal(engine.histogram('income', group_by='segment', bins=BinSpec(n=10)), histogram)
            assert_frame_equal(engine.box_summary('income', group_by='segment'), boxes)
            cached_distribution_seconds = perf_counter() - start
            distributions = dict(histogram_seconds=round(histogram_seconds, 6),
                                 box_seconds=round(box_seconds, 6),
                                 cached_seconds=round(cached_distribution_seconds, 6),
                                 histogram_rows=histogram.height, box_rows=boxes.height,
                                 marginal_figure_json_bytes=len(figure.to_json().encode('utf-8')))

        with DuckDBEngine(dataset, metrics) as engine:
            heatmap = HeatmapPlot('Income by segment', 'income', 'segment', 'nipq',
                                  x_bins=BinSpec(n=10), rank_by='quotes', hover_metrics=('quotes',))
            start = perf_counter()
            cells = heatmap.data(engine)
            heatmap_seconds = perf_counter() - start
            assert cells['quotes'].sum() == args.rows
            assert cells.height <= 12 * min(args.rows, 7)
            heat_figure = heatmap.figure_from_data(cells, engine.metrics)
            lift = DoubleLiftPlot('Paired predictions', 'income', 'current_prediction', 'candidate_prediction',
                                  exposure='exposure', buckets=10)
            start = perf_counter()
            result = engine.double_lift('income', 'current_prediction', 'candidate_prediction', exposure='exposure')
            lift_seconds = perf_counter() - start
            assert result.diagnostics['eligible_rows'] == args.rows
            assert result.diagnostics['excluded_rows'] == 0
            assert result.buckets['row_count'].sum() == args.rows
            assert result.buckets.height <= 10
            totals = engine._connection.sql('''SELECT sum(exposure) AS exposure,
                sum(income*exposure)/sum(exposure) AS actual,
                sum(current_prediction*exposure)/sum(exposure) AS base_prediction,
                sum(candidate_prediction*exposure)/sum(exposure) AS candidate_prediction FROM prepared''').pl().row(0, named=True)
            from math import isclose
            assert isclose(result.buckets['exposure'].sum(), totals['exposure'], rel_tol=1e-10)
            for column in ('actual', 'base_prediction', 'candidate_prediction'):
                mean = sum(row[column] * row['exposure'] for row in result.buckets.to_dicts()) / totals['exposure']
                assert isclose(mean, totals[column], rel_tol=1e-10)
            lift_figure = lift.figure_from_data(result.buckets, diagnostics=result.diagnostics)
            assert sum(len(trace.x) for trace in lift_figure.data) <= 40
            assert list(lift_figure.data[0].y) == result.buckets['exposure'].to_list()
            start = perf_counter()
            assert_frame_equal(heatmap.data(engine), cells)
            assert_frame_equal(lift.data(engine), result.buckets)
            analytical_displays = dict(heatmap_seconds=round(heatmap_seconds, 6),
                                       double_lift_seconds=round(lift_seconds, 6),
                                       cached_seconds=round(perf_counter()-start, 6),
                                       heatmap_cells=cells.height, double_lift_buckets=result.buckets.height,
                                       heatmap_json_bytes=len(heat_figure.to_json().encode('utf-8')),
                                       double_lift_json_bytes=len(lift_figure.to_json().encode('utf-8')))

        single = session()
        start = perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            concurrent = list(pool.map(session, range(3)))
        print(json.dumps(dict(source_rows=args.rows, parquet_bytes=path.stat().st_size,
                              single_session=single, control_comparison=control_comparison, distributions=distributions,
                              analytical_displays=analytical_displays,
                              concurrent_sessions=concurrent,
                              concurrent_elapsed_seconds=round(perf_counter()-start, 4),
                              process_peak_rss_native_units=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss), indent=2))


if __name__ == '__main__':
    main()

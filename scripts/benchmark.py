"""Repeatable local smoke benchmark; not a production capacity guarantee.

uv run python scripts/benchmark.py --rows 1000000
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta
import json
from math import isclose
from pathlib import Path
import resource
import sys
import tempfile
from time import perf_counter

import duckdb
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duckndash import Dataset, DuckDBEngine, Metric, QuerySpec, RollingMetric, CalendarWindow, Control, BinSpec, HistogramPlot, BoxPlot, HeatmapPlot, DoubleLiftPlot, DurationWindow, DerivedMetric, Column, Predicate, ScatterPlot, metrics as metric_helpers
from duckndash.models import resolve_controls, time_bound_ns


def assert_optional_mean(observed, expected):
    if expected is None:
        assert observed is None
    else:
        assert observed is not None and isclose(observed, expected, rel_tol=1e-10)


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
        dataset = Dataset(str(path),
                          preparation_sql='''SELECT *, 10.0::DOUBLE AS current_prediction,
                              8.0 + CAST(payload1 % 41 AS DOUBLE)/10 AS candidate_prediction,
                              CAST(payload2 % 5 + 1 AS DOUBLE) AS exposure FROM source''')
        metrics = (Metric('quotes', 'SUM(quotes)', null_value=0),
                   Metric('nipq', 'SUM(income)/NULLIF(SUM(quotes),0)'),
                   RollingMetric('quotes', CalendarWindow(periods=28)),
                   RollingMetric('nipq', CalendarWindow(periods=28)))
        query = QuerySpec(('quotes_28d', 'nipq_28d'), grain='weekly', group_by=('segment',),
                          start=date(2025, 6, 1), end=date(2025, 8, 31), x='day')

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
            engine.set_metrics(metrics + (RollingMetric('quotes', CalendarWindow(periods=28),
                name='quotes_mean'),))
            mean_result = engine.query(replace(query,metrics=('quotes_mean',)))
            # Independent daily-period oracle for the first reporting endpoint.
            first = mean_result.row(0,named=True)
            endpoint = min(first['day'] + timedelta(days=6), query.end)
            expected = engine._connection.sql("""WITH daily AS (
                SELECT day, SUM(quotes) v FROM prepared WHERE segment=? GROUP BY day),
                activity AS (
                    SELECT min(date_trunc('week', day)) AS first_week,
                           max(date_trunc('week', day)) AS last_week
                    FROM daily WHERE day BETWEEN ? AND ?)
                SELECT CASE WHEN ? BETWEEN first_week AND last_week
                    THEN AVG(coalesce(v,0)) END
                FROM generate_series(?::DATE-INTERVAL '27 days',
                    ?::DATE, INTERVAL '1 day') periods(p) LEFT JOIN daily ON day=p
                CROSS JOIN activity GROUP BY first_week, last_week""",
                params=[first['segment'], query.start, query.end, first['day'], endpoint, endpoint]).fetchall()[0][0]
            assert_optional_mean(first['quotes_mean'], expected)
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

        traffic_path = Path(directory) / 'traffic.parquet'
        origin = datetime(2026, 11, 13, 12)
        origin_ns = time_bound_ns(origin)
        with duckdb.connect(config={'memory_limit': '512MB', 'threads': 2}) as con:
            con.execute(f"""COPY (SELECT make_timestamp_ns({origin_ns} + (i % 120) * 1000000000 + (i % 1000) * 1000000) AS ts,
                1::BIGINT AS requests, (i % 5 = 0)::INTEGER AS failures
                FROM range({args.rows}) t(i)) TO '{traffic_path}' (FORMAT PARQUET)""")
        traffic_metrics = (Metric('requests', 'SUM(requests)', null_value=0),
                           Metric('failures', 'SUM(failures)', null_value=0),
                           DerivedMetric('failure_rate', 'failures/NULLIF(requests,0)'),
                           RollingMetric('failures', DurationWindow(seconds=5), name='failures_5s'))
        traffic_query = QuerySpec(('requests', 'failure_rate', 'failures_5s'), grain='second',
                                  start=origin, end=origin + timedelta(seconds=119, microseconds=999999), x='ts')
        with DuckDBEngine(Dataset(str(traffic_path)), traffic_metrics) as engine:
            start = perf_counter()
            traffic = engine.query(traffic_query)
            intraday_seconds = perf_counter() - start
            assert traffic.height == 120
            assert traffic['requests'].sum() == args.rows
            reference = engine.time_series_averages(traffic_query)
            assert isclose(reference['requests'][0], args.rows / 120)
            assert isclose(reference['failure_rate'][0], ((args.rows+4)//5)/args.rows, rel_tol=1e-10)
            last = time_bound_ns(traffic_query.end, upper=True)
            def failure_window_mean(endpoint):
                # Independent AVG over a completed unit grid, including explicit zeros.
                return engine._connection.sql("""WITH bounds AS (SELECT ?::BIGINT lo, ?::BIGINT hi),
                    values AS (SELECT date_trunc('second',ts) AS k, SUM(failures) v
                        FROM prepared, bounds WHERE epoch_ns(ts)>lo AND epoch_ns(ts)<=hi GROUP BY 1),
                    extent AS (SELECT date_trunc('second',min(ts)) first,
                        date_trunc('second',max(ts)) last FROM prepared)
                    SELECT AVG(CASE WHEN p BETWEEN first AND last THEN coalesce(v,0) ELSE v END)
                    FROM bounds, extent, LATERAL generate_series(date_trunc('second',make_timestamp_ns(lo+1)),
                        date_trunc('second',make_timestamp_ns(hi)),INTERVAL '1 second') series(p)
                    LEFT JOIN values ON k=p""",params=[endpoint-5_000_000_000,endpoint]).fetchall()[0][0]
            expected = failure_window_mean(last)
            assert_optional_mean(traffic['failures_5s'][-1], expected)
            start = perf_counter()
            assert_frame_equal(engine.query(traffic_query), traffic)
            minute_query = replace(traffic_query, grain='minute')
            assert_frame_equal(engine.time_series_averages(minute_query,modes={'failure_rate':'period'}), reference.select('failure_rate'))
            intraday = dict(source_rows=args.rows, display_points=traffic.height,
                            query_seconds=round(intraday_seconds,6), cached_seconds=round(perf_counter()-start,6))

            extended=replace(traffic_query,start=origin-timedelta(seconds=1),end=traffic_query.end+timedelta(seconds=1))
            start=perf_counter()
            extended_frame=engine.query(extended)
            assert_frame_equal(extended_frame.drop('failures_5s'), traffic.drop('failures_5s'))
            assert_frame_equal(extended_frame.select('failures_5s').head(119), traffic.select('failures_5s').head(119))
            # Extending the exact upper instant restores the last bucket's full endpoint.
            full_last = time_bound_ns(origin + timedelta(seconds=120)) - 1
            assert_optional_mean(extended_frame['failures_5s'][-1], failure_window_mean(full_last))
            axis_buckets = int((extended.end - extended.start).total_seconds()) + 1
            active=engine._connection.sql("SELECT date_diff('second',min(ts),max(ts))+1 FROM prepared").fetchall()[0][0]
            source_failures=engine._connection.sql('SELECT SUM(failures) FROM prepared').fetchall()[0][0]
            means=engine.time_series_averages(extended,modes={'requests':'mean','failures_5s':'mean','failure_rate':'period'})
            assert isclose(means['requests'][0],args.rows/active,rel_tol=1e-10)
            assert isclose(means['failures_5s'][0],source_failures/active,rel_tol=1e-10)
            engine.set_metrics(tuple(replace(m,fill='all') if m.name in ('requests','failures_5s') else m for m in traffic_metrics))
            all_frame=engine.query(extended)
            assert_frame_equal(all_frame.select('ts', 'requests'), traffic.select('ts', 'requests'))
            expected_tail=failure_window_mean(full_last)
            assert_optional_mean(all_frame['failures_5s'][-1], expected_tail)
            all_mean=engine.time_series_averages(extended,modes={'requests':'mean'})['requests'][0]
            assert isclose(all_mean,args.rows/axis_buckets,rel_tol=1e-10)
            fill_references=dict(seconds=round(perf_counter()-start,6),activity_buckets=active,
                axis_buckets=axis_buckets, observed_buckets=extended_frame.height,activity_mean=means['requests'][0],all_axis_mean=all_mean)

        filtered_dataset = replace(dataset, post_filter_columns=(Column('relative_income',
            'income / NULLIF(AVG(income) OVER (), 0)'),))
        with DuckDBEngine(filtered_dataset, (metric_helpers.Mean('relative_mean', 'relative_income'),)) as engine:
            filtered_query = QuerySpec(('relative_mean',), group_by=('segment',),
                filters=(Predicate('income', 'range', (25.,75.)),))
            start = perf_counter()
            filtered = engine.query(filtered_query)
            filtered_seconds = perf_counter()-start
            expected = engine._connection.sql('''WITH filtered AS (SELECT *, income/AVG(income) OVER () AS relative
                FROM prepared WHERE income BETWEEN 25 AND 75)
                SELECT segment, AVG(relative) AS relative_mean FROM filtered GROUP BY segment ORDER BY segment''').pl()
            assert_frame_equal(filtered, expected, check_exact=False)
            start = perf_counter()
            assert_frame_equal(engine.query(filtered_query),filtered)
            filtered_statistics = dict(query_seconds=round(filtered_seconds,6),
                cached_seconds=round(perf_counter()-start,6), output_rows=filtered.height)

        with DuckDBEngine(dataset) as engine:
            raw_plot=ScatterPlot('Individual rows','income','current_prediction',
                filters=(Predicate('day','eq',date(2025,1,1)),))
            start=perf_counter()
            raw=raw_plot.data(engine)
            expected_count=engine._connection.sql("SELECT count(*) FROM prepared WHERE day=DATE '2025-01-01'").fetchall()[0][0]
            assert raw.height==expected_count
            assert raw.columns==['income','current_prediction']
            raw_payload=dict(query_seconds=round(perf_counter()-start,6),rows=raw.height,
                json_bytes=len(raw_plot.figure_from_data(raw).to_json().encode('utf-8')))

        roc_dataset=replace(dataset, columns=(Column('binary_actual','CAST(income >= 50 AS INTEGER)'),
            Column('probability','FLOOR(income)/100.0')))
        with DuckDBEngine(roc_dataset) as engine:
            start=perf_counter()
            roc_result=engine.roc('binary_actual','probability',weight='exposure')
            roc_seconds=perf_counter()-start
            assert roc_result.diagnostics['probability']['eligible_rows']==args.rows
            defined=roc_result.auc['auc'][0] is not None
            if defined:
                assert isclose(roc_result.auc['auc'][0],1.,abs_tol=1e-12)
            expected_thresholds=engine._connection.sql('SELECT COUNT(DISTINCT probability) FROM prepared').fetchall()[0][0]
            assert roc_result.curves.height==(expected_thresholds+1 if defined else 0)
            start=perf_counter()
            assert_frame_equal(engine.roc('binary_actual','probability',weight='exposure').curves,roc_result.curves)
            roc_benchmark=dict(query_seconds=round(roc_seconds,6),cached_seconds=round(perf_counter()-start,6),
                thresholds=roc_result.curves.height,eligible_rows=args.rows,auc=roc_result.auc['auc'][0])

        single = session()
        start = perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            concurrent = list(pool.map(session, range(3)))
        print(json.dumps(dict(source_rows=args.rows, parquet_bytes=path.stat().st_size,
                              single_session=single, control_comparison=control_comparison, distributions=distributions,
                              analytical_displays=analytical_displays, intraday=intraday, fill_references=fill_references,
                              filtered_statistics=filtered_statistics, raw_payload=raw_payload, roc=roc_benchmark,
                              concurrent_sessions=concurrent,
                              concurrent_elapsed_seconds=round(perf_counter()-start, 4),
                              process_peak_rss_native_units=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss), indent=2))


if __name__ == '__main__':
    main()

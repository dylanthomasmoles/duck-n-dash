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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard_engine import Dataset, DuckDBEngine, Metric, QuerySpec, RollingMetric, CalendarWindow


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
        dataset = Dataset(str(path), time_column='day', missing_dates='no_activity')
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

        single = session()
        start = perf_counter()
        with ThreadPoolExecutor(max_workers=3) as pool:
            concurrent = list(pool.map(session, range(3)))
        print(json.dumps(dict(source_rows=args.rows, parquet_bytes=path.stat().st_size,
                              single_session=single, concurrent_sessions=concurrent,
                              concurrent_elapsed_seconds=round(perf_counter()-start, 4),
                              process_peak_rss_native_units=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss), indent=2))


if __name__ == '__main__':
    main()

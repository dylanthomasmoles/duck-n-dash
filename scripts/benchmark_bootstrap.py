"""Bootstrap smoke benchmark: python scripts/benchmark_bootstrap.py --draws 1000.

RSS includes DuckDB, input preparation, cached contributions and retained draws;
the working-memory budget applies only to batched simulation arrays.
"""
import argparse
import json
from pathlib import Path
import resource
import sys
from time import perf_counter

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duckndash import BootstrapSpec, Dataset, DerivedMetric, DuckDBEngine, Metric


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', choices=('synthetic', 'trading'), default='synthetic')
    parser.add_argument('--rows', type=int, default=1_000_000)
    parser.add_argument('--draws', type=int, default=1_000)
    parser.add_argument('--working-memory-mb', type=float, default=64)
    args = parser.parse_args()
    if args.rows < 1:
        parser.error('--rows must be positive')
    metrics = (Metric('quotes', 'COUNT(*)'), Metric('sales', 'SUM(CAST(sold AS INTEGER))'),
               Metric('premium', 'SUM(written_premium)'),
               DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
               DerivedMetric('average_premium', 'premium / NULLIF(sales, 0)'),
               DerivedMetric('premium_per_quote', 'premium / NULLIF(quotes, 0)'))
    if args.dataset == 'trading':
        engine = DuckDBEngine(Dataset(str(Path(__file__).resolve().parents[1] / 'data/duck_and_cover/trading.parquet')), metrics)
    else:
        with duckdb.connect() as connection:
            frame = connection.sql(f'''SELECT 'group-' || CAST(i % 4 AS VARCHAR) AS pricing_model,
                (hash(i) % 100 < 2) AS sold,
                CASE WHEN hash(i) % 100 < 2 THEN 100. + i * 0.01 ELSE 0. END AS written_premium
                FROM range({args.rows}) t(i)''').pl()
        engine = DuckDBEngine.from_frame(frame, metrics)
    with engine:
        spec = BootstrapSpec(('conversion', 'average_premium', 'premium_per_quote'),
                             group_by='pricing_model', draws=args.draws,
                             working_memory_mb=args.working_memory_mb)
        start = perf_counter()
        result = engine.bayesian_bootstrap(spec)
        cold = perf_counter()-start
        start = perf_counter()
        engine.bayesian_bootstrap(spec)
        warm = perf_counter()-start
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss_bytes = rss if sys.platform == 'darwin' else rss*1024
        print(json.dumps(dict(dataset=args.dataset, seconds=round(cold, 3), cached_seconds=round(warm, 4),
                              result_rows=result.draws.height, peak_rss_mb=round(rss_bytes/1024**2, 1),
                              **result.diagnostics), indent=2))


if __name__ == '__main__':
    main()

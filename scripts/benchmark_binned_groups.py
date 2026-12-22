"""Measure grouped dashboard cache reuse. Run from the repository root."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
import json
from pathlib import Path
import resource
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import duckdb
from streamlit.testing.v1 import AppTest

from duckndash import DuckDBEngine
from scripts.benchmark_dashboard import track_cache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--rows', type=int, default=1_000_000)
    parser.add_argument('--variant', choices=('inline', 'named-inline', 'explicit'), default='inline')
    parser.add_argument('--inspect-plans', action='store_true')
    args = parser.parse_args()
    if args.runs < 1 or args.rows < 1:
        parser.error("runs and rows must be positive")
    samples = defaultdict(list)
    counts = defaultdict(int)
    boundary_depth = 0

    def discovery(engine, *arguments, **options):
        nonlocal boundary_depth
        boundary_depth += 1
        try:
            return original_discovery(engine, *arguments, **options)
        finally:
            boundary_depth -= 1

    def inspect(method):
        def measured(relation, *arguments, **options):
            if args.inspect_plans:
                plan = relation.explain()
                field = 'boundary_parquet_scans' if boundary_depth else 'other_parquet_scans'
                counts[field] += plan.count('PARQUET_SCAN')
            return method(relation, *arguments, **options)
        return measured

    def measure(app, action, phase):
        counts.clear()
        start = perf_counter()
        action()
        elapsed = perf_counter() - start
        if app.exception or app.error:
            raise RuntimeError((app.exception or app.error)[0].value)
        fields = ('query_source', 'query_augmented', 'query_exact_hit', 'query_superset_hit')
        if args.inspect_plans:
            fields += ('boundary_parquet_scans', 'other_parquet_scans')
        samples[phase].append(dict(seconds=elapsed, **{name: counts[name] for name in fields}))

    with TemporaryDirectory() as directory, ExitStack() as stack:
        path = str(Path(directory) / 'quotes.parquet')
        with duckdb.connect(config={'threads': 2, 'memory_limit': '512MB'}) as con:
            con.execute(f"""COPY (SELECT DATE '2026-01-01'+CAST(i%45 AS INTEGER) AS day,
                CAST(hash(i)%65 AS INTEGER)+18 AS age, hash(i+1)%4 AS channel,
                CAST(hash(i+2)%10=0 AS INTEGER) AS sold
                FROM range({args.rows}) r(i)) TO '{path}' (FORMAT parquet)""")
        band = ("d.BinSpec(column='age',mode='explicit',edges=(18,30,45,60,83))"
                if args.variant == 'explicit' else "d.BinSpec(column='age',n=10)")
        named = args.variant == 'named-inline'
        alternative = ("d.BinSpec(column='age',mode='explicit',edges=(18,40,83))" if args.variant == 'explicit'
                       else "d.BinSpec(column='sold',mode='explicit',edges=(0,1))" if named
                       else "d.BinSpec(column='age',n=5)")
        script = f"""
import duckndash as d
band = {band}
columns = (d.Column('age_band',band),) if {named!r} else ()
metrics = (d.Metric('quotes','COUNT(*)'), d.Metric('sales','SUM(sold)'),
           d.DerivedMetric('conversion','sales/NULLIF(quotes,0)'),
           d.RollingMetric('conversion',name='moving'))
d.Dashboard('Bands',d.Dataset({path!r},columns=columns),metrics,
    filters=d.FilterGroup('Channel',d.Filter('channel',options=(0,1,2,3))),
    plots=(d.TimeSeriesPlot('Quotes','day','quotes',group_by=band),
           d.TimeSeriesPlot('Sales','day','sales',group_by='age_band' if columns else band),
           d.TimeSeriesPlot('Conversion','day','conversion',group_by=band),
           d.TimeSeriesPlot('Rolling','day','moving',group_by=band),
           d.TimeSeriesPlot('Alternative','day','quotes',group_by={alternative}))).render()
"""
        track_cache(stack, counts)
        original_discovery = DuckDBEngine._discover_edges
        stack.enter_context(patch.object(DuckDBEngine, '_discover_edges', discovery))
        for name in ('pl', 'fetchall'):
            stack.enter_context(patch.object(duckdb.DuckDBPyRelation, name,
                                            inspect(getattr(duckdb.DuckDBPyRelation, name))))
        base = ['Quotes', 'Sales', 'Conversion']
        for _ in range(args.runs):
            app = AppTest.from_string(script, default_timeout=120)
            app.session_state['Bands:plots'] = base
            measure(app, app.run, 'cold')
            app.multiselect(key='Bands:filter:Channel:0').set_value([0])
            apply_key = 'FormSubmitter:Bands:filter:Channel:form-Apply filters'
            measure(app, lambda: app.button(key=apply_key).click().run(), 'apply_new')
            app.multiselect(key='Bands:filter:Channel:0').set_value([])
            measure(app, lambda: app.button(key=apply_key).click().run(), 'return_cached')
            measure(app, lambda: app.multiselect(key='Bands:plots').set_value(base + ['Rolling']).run(), 'add_rolling')
            measure(app, lambda: app.button(key='Bands:generate_report').click().run(), 'export')
            measure(app, lambda: app.multiselect(key='Bands:plots').set_value(base + ['Alternative']).run(), 'different_band')
            app.session_state['dashboard:Bands:engine'][1].close()
    print(json.dumps(dict(variant=args.variant, rows=args.rows, runs=args.runs, inspect_plans=args.inspect_plans,
                          peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss *
                          (1 if sys.platform == 'darwin' else 1024),
                          phases={phase: {key: round(median(row[key] for row in results), 6)
                                          for key in results[0]} for phase, results in samples.items()}), indent=2))


if __name__ == '__main__':
    main()

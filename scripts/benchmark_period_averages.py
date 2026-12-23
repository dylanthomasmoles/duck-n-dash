"""Measure six daily charts. Run with PYTHONPATH=. python scripts/benchmark_period_averages.py."""
import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import date, timedelta
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import duckdb
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.plots.base import BasePlot
from duckndash.views import ViewResults
from scripts.benchmark_performance_experiments import peak_bytes, profile
from scripts.benchmark_reference_cards import digest


def dashboard(path, case, mode):
    import streamlit as st
    enabled = st.checkbox('References', value=mode != 'off', key='refs')
    metrics = (
        d.Metric('quotes', 'COUNT(*)'), d.Metric('sales', 'SUM(sold)'),
        d.Metric('premium', 'SUM(amount)'), d.Metric('customers', 'COUNT(DISTINCT customer)'),
        d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'),
        d.DerivedMetric('price', 'premium / NULLIF(sales, 0)'),
        d.DerivedMetric('rate', 'premium / NULLIF(quotes, 0)'),
        d.DerivedMetric('frequency', 'quotes / NULLIF(customers, 0)'),
        d.DerivedMetric('spend', 'premium / NULLIF(customers, 0)'),
    )
    names = ['conversion', 'price', 'rate']
    if case == 'six':
        names = ['quotes', 'sales', 'premium', *names]
    if case == 'mixed':
        names = ['conversion', 'frequency', 'spend']
    periods = {date(2026, 1, 1) + timedelta(days=i): str(i) for i in range(36, 180, 36)}
    plots = tuple(d.TimeSeriesPlot(name, 'day', name, group_by='channel',
                                  average_lines=('mean' if mode == 'mean' else 'period') if enabled else False,
                                  reference_periods=periods if mode == 'segments' else None) for name in names)
    d.Dashboard('Period', d.Dataset(str(path)), metrics, plots=plots,
                filters=d.FilterGroup('Band', d.Filter('band', options=('A', 'B')))).render()


def run(path, case, mode, profiling):
    script = f'from scripts.benchmark_period_averages import dashboard\ndashboard({str(path)!r},{case!r},{mode!r})'
    app = AppTest.from_string(script, default_timeout=180)
    results = {}
    counts = Counter()
    ends = []
    sql = duckdb.DuckDBPyConnection.sql

    def capture(connection, query, *args, **kwargs):
        if query.startswith("EXPLAIN"):
            return sql(connection, query, *args, **kwargs)
        if 'WITH raw AS' in query or 'SELECT min(epoch_ns' in query or ' AND epoch_ns(CAST(' in query:
            kind = 'primary' if 'WITH raw AS' in query else 'bounds' if 'SELECT min(' in query else 'reference'
            counts[kind] += 1
            plan = profile(connection, query, kwargs.get('params'))
            counts['scans'] += plan['operators']['PARQUET_SCAN']
        return sql(connection, query, *args, **kwargs)

    def timer(method, name):
        def timed(*args, **kwargs):
            start = perf_counter()
            result = method(*args, **kwargs)
            end = perf_counter()
            if name == 'render':
                ends.append(end)
            counts[name] += (end - start) * 1000
            return result
        return timed

    def measure(phase):
        counts.clear()
        ends.clear()
        start = perf_counter()
        app.run()
        elapsed = perf_counter() - start
        if app.exception or app.error:
            raise RuntimeError((app.exception or app.error)[0].value)
        engine = app.session_state['dashboard:Period:engine'][1]
        sizes = sum(v.frame.estimated_size() for k, v in engine._cache.items() if k[0] == 'query')
        results[phase] = dict(counts, elapsed=elapsed * 1000, first=(ends[0] - start) * 1000,
                              last=(ends[-1] - start) * 1000, primary_bytes=sizes,
                              gaps=[(b-a)*1000 for a, b in zip(ends, ends[1:])],
                              digest=digest([chart.proto.spec for chart in app.get('plotly_chart')]))

    with ExitStack() as stack:
        if profiling:
            stack.enter_context(patch.object(duckdb.DuckDBPyConnection, 'sql', capture))
        for cls, method, name in ((d.DuckDBEngine, 'query', 'primary_ms'), (ViewResults, '_execute', 'refs_ms'),
                                  (BasePlot, 'render_from_results', 'render')):
            stack.enter_context(patch.object(cls, method, timer(getattr(cls, method), name)))
        measure('cold')
        for phase, values in [('apply', ['A']), ('cached', [])]:
            app.multiselect(key='Period:filter:Band:0').set_value(values)
            app.button(key='FormSubmitter:Period:filter:Band:form-Apply filters').click()
            measure(phase)
        if mode == 'off':
            app.checkbox(key='refs').check()
            measure('toggle')
        app.session_state['dashboard:Period:engine'][1].close()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=5_000_000)
    parser.add_argument('--runs', type=int, default=5)
    args = parser.parse_args()
    output = {}
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'facts.parquet'
        duckdb.sql(f"""COPY (SELECT DATE '2026-01-01' + (i%180)::INT AS day,
            'G'||((i//180)%5) AS channel, IF((i//900)%2=0,'A','B') AS band,
            (i%7=0)::INT AS sold, IF(i%7=0,100+i%500,0) AS amount, i%123457 AS customer
            FROM range({args.rows}) t(i)) TO '{path}' (FORMAT PARQUET)""")
        for case in ('six', 'ratios', 'mixed'):
            for mode in ('off', 'mean', 'period', 'segments'):
                baseline = run(path, case, mode, True)  # warm-up and separate runtime plans
                runs = [run(path, case, mode, False) for _ in range(args.runs)]
                for phase, row in baseline.items():
                    values = [r[phase] for r in runs]
                    assert all(v['digest'] == row['digest'] for v in values)
                    for name in values[0]:
                        if name == 'gaps':
                            row[name] = [round(median(g), 2) for g in zip(*(v[name] for v in values))]
                        elif name != 'digest':
                            row[name] = round(median(v[name] for v in values), 2)
                output[case + '_' + mode] = baseline
    print(json.dumps(dict(results=output, peak_bytes=peak_bytes()), indent=2))


if __name__ == '__main__':
    main()

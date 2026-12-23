"""Benchmark prepared reference-card figures separately from dashboard reruns.

Run from the checkout root with PYTHONPATH=. and the locked environment.
"""
import argparse
from collections import defaultdict
from contextlib import ExitStack
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.plots.base import BasePlot
from duckndash.views import ViewResults
from scripts.benchmark_dashboard import track_cache


METRICS = (
    d.Metric('quotes', 'SUM(q)', format=',.0f'),
    d.Metric('sales', 'SUM(s)', format=',.0f'),
    d.Metric('premium', 'SUM(p)', format=',.0f'),
)
START = date(2026, 1, 1)
PERIODS = {START + timedelta(days=day): f'Period {day}' for day in (40, 80, 100, 140)}


def fixture(path, groups):
    pl.DataFrame({
        'day': [START + timedelta(days=day) for day in range(180) for _ in range(groups * 2)],
        'group': [f'Group {group:03d}' for _ in range(180) for group in range(groups) for _ in range(2)],
        'channel': ['A', 'B'] * (180 * groups),
        'q': [100 + group * 3 + day % 10 + channel for day in range(180)
              for group in range(groups) for channel in range(2)],
        's': [10 + group + day % 5 + channel for day in range(180)
              for group in range(groups) for channel in range(2)],
        'p': [1000 + group * 17 + day % 20 + channel for day in range(180)
              for group in range(groups) for channel in range(2)],
    }).write_parquet(path)


def digest(figures, *, ignore_direction=False):
    figures = [json.loads(figure) for figure in figures]
    if ignore_direction:
        for figure in figures:
            for shape in figure['layout'].get('shapes', ()):
                if shape.get('name') == 'Reference value':
                    shape.pop('path')
    return sha256(json.dumps(figures, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def figures_benchmark(path, groups, mode, runs):
    plots = tuple(d.TimeSeriesPlot(metric.name, 'day', metric.name, group_by='group',
                                   average_lines=mode != 'off',
                                   reference_periods=PERIODS if mode == 'segmented' else None)
                  for metric in METRICS)
    with d.DuckDBEngine(d.Dataset(str(path)), METRICS) as engine:
        resolved = ViewResults(engine)
        resolved.plan(plots, ())
        prepared = [resolved.prepare(plot) for plot in plots]
        timings, serialization = [], []
        # Warm Plotly validators and render once before measuring.
        for plot, result in zip(plots, prepared):
            plot.figure_from_results(*result)
        for _ in range(runs):
            start = perf_counter()
            figures = [plot.figure_from_results(*result) for plot, result in zip(plots, prepared)]
            timings.append(perf_counter() - start)
            start = perf_counter()
            payloads = [figure.to_json() for figure in figures]
            serialization.append(perf_counter() - start)
        return dict(groups=groups, mode=mode, cards=sum(len(figure.layout.shapes) for figure in figures),
                    construction_ms=round(median(timings) * 1000, 2),
                    serialization_ms=round(median(serialization) * 1000, 2),
                    digest=digest(payloads), geometry_independent_digest=digest(payloads, ignore_direction=True))


def dashboard_benchmark(path, averages, runs):
    script = f"""
import duckndash as d
metrics = (d.Metric('quotes', 'SUM(q)', format=',.0f'),
           d.Metric('sales', 'SUM(s)', format=',.0f'),
           d.Metric('premium', 'SUM(p)', format=',.0f'))
plots = tuple(d.TimeSeriesPlot(metric.name, 'day', metric.name, group_by='group',
                              average_lines={averages!r}) for metric in metrics)
d.Dashboard('Cards', d.Dataset({str(path)!r}), metrics,
            filters=d.FilterGroup('Channel', d.Filter('channel', options=('A', 'B'))),
            plots=plots).render()
"""
    counts = defaultdict(int)
    samples = defaultdict(list)
    render_times = []
    original_render = BasePlot.render_from_results

    def timed_render(plot, *args, **kwargs):
        start = perf_counter()
        result = original_render(plot, *args, **kwargs)
        render_times.append((start, perf_counter()))
        return result

    def measure(app, action, phase):
        counts.clear()
        render_times.clear()
        start = perf_counter()
        action()
        elapsed = perf_counter() - start
        if app.exception or app.error:
            raise RuntimeError((app.exception or app.error)[0].value)
        assert len(render_times) == 3
        payloads = [chart.proto.spec for chart in app.get('plotly_chart')]
        samples[phase].append(dict(
            elapsed_ms=elapsed * 1000,
            render_ms=sum(end - start for start, end in render_times) * 1000,
            first_to_last_ms=(render_times[-1][1] - render_times[0][1]) * 1000,
            source_queries=counts['query_source'],
            digest=digest(payloads),
            geometry_independent_digest=digest(payloads, ignore_direction=True),
        ))

    with ExitStack() as stack:
        track_cache(stack, counts)
        stack.enter_context(patch.object(BasePlot, 'render_from_results', timed_render))
        for _ in range(runs):
            app = AppTest.from_string(script, default_timeout=120)
            measure(app, app.run, 'cold')
            key = 'FormSubmitter:Cards:filter:Channel:form-Apply filters'
            app.multiselect(key='Cards:filter:Channel:0').set_value(['A'])
            measure(app, lambda: app.button(key=key).click().run(), 'apply')
            app.multiselect(key='Cards:filter:Channel:0').set_value([])
            measure(app, lambda: app.button(key=key).click().run(), 'cached')
            app.session_state['dashboard:Cards:engine'][1].close()
    results = {}
    for phase, rows in samples.items():
        results[phase] = {key: round(median(row[key] for row in rows), 2)
                          for key in ('elapsed_ms', 'render_ms', 'first_to_last_ms', 'source_queries')}
        for key in ('digest', 'geometry_independent_digest'):
            assert len({row[key] for row in rows}) == 1, (phase, key)
            results[phase][key] = rows[0][key]
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=5)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error('runs must be positive')
    prepared = []
    with TemporaryDirectory() as directory:
        for groups in (4, 20, 50, 100):
            path = Path(directory) / f'{groups}.parquet'
            fixture(path, groups)
            for mode in ('off', 'mean', 'segmented') if groups == 20 else ('off', 'mean'):
                prepared.append(figures_benchmark(path, groups, mode, args.runs))
                print(f'Measured {groups} groups, {mode}', flush=True, file=sys.stderr)
        path = Path(directory) / '50.parquet'
        dashboard = {mode: dashboard_benchmark(path, mode == 'mean', args.runs) for mode in ('off', 'mean')}
    print(json.dumps(dict(runs=args.runs, days=180, charts=3, prepared=prepared, dashboard=dashboard), indent=2))


if __name__ == '__main__':
    main()

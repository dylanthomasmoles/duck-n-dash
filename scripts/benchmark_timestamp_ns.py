"""Compare native and wrapped TIMESTAMP_NS predicates on Trading quotes."""
import argparse
from dataclasses import replace
from datetime import date, timedelta
import json
from pathlib import Path
import shlex
import sys
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import duckdb
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d
from scripts.benchmark_performance_experiments import profile
from trading_dashboard import DATA_DIR

AXIS = 'quote_datetime'
DAY = date(2026, 2, 2)


def fixture(source, target, *, ordered):
    with duckdb.connect(config={'threads': 2, 'memory_limit': '512MB'}) as conn:
        order = ' ORDER BY quote_datetime, quote_id' if ordered else ' ORDER BY hash(quote_id), quote_id'
        conn.execute(f"""COPY (
            SELECT * REPLACE (make_timestamp_ns(epoch_ns(quote_datetime)
                + row_number() OVER () % 997) AS quote_datetime)
            FROM read_parquet(?){order}
        ) TO ? (FORMAT PARQUET, ROW_GROUP_SIZE 8192)""", [str(source), str(target)])


class WrappedEngine(d.DuckDBEngine):
    def _where(self, filters, *, native_time_axis=None):
        return super()._where(filters)


def analytics(dataset, metrics):
    predicate = d.Predicate(AXIS, 'range', (DAY, DAY + timedelta(days=6)))
    daily = d.QuerySpec(('quotes', 'premium'), x=AXIS, grain='daily',
                        group_by=('pricing_model',), filters=(predicate,))
    cases = {
        'week': daily,
        'nanosecond_boundary': daily,
        'inclusive_day': replace(daily, filters=(replace(predicate, value=(DAY, DAY)),)),
        'broad': replace(daily, filters=(replace(predicate, value=(date(2025, 1, 5), DAY)),)),
        'open': replace(daily, filters=(replace(predicate, value=(None, DAY)),)),
        'scoped': replace(daily, metrics=('quotes', 'direct'),
                          filters=(predicate, d.Predicate('channel', 'eq', 'Direct', scope='direct'),
                                   d.Predicate(AXIS, 'range', (DAY, DAY), scope='direct'))),
        'rolling': replace(daily, metrics=('moving',)),
    }
    results = {}
    for label, spec in cases.items():
        samples = {}
        frames = []
        for mode, kind in (('wrapped', WrappedEngine), ('native', d.DuckDBEngine)):
            with kind(dataset, metrics) as engine, engine._population(spec.filters, spec):
                sql, params = engine._bind(*engine._compile(spec))
                if label == 'nanosecond_boundary':
                    instant = engine._connection.sql(f'SELECT min(epoch_ns({AXIS})) FROM prepared '
                                                      f"WHERE {AXIS} >= TIMESTAMP '{DAY}'").fetchall()[0][0]
                    # The fixture has actual sub-microsecond values. Shift past
                    # the first exact observation, in both raw and report bounds.
                    lower = params[0]
                    params = [instant + 1 if value == lower else value for value in params]
                frame = engine._connection.sql(sql, params=params).pl()
                frames.append(frame.select(spec.x, *spec.group_by, *spec.metrics))
                samples[mode] = profile(engine._connection, sql, params)
        assert_frame_equal(*frames, rel_tol=1e-12, abs_tol=1e-9)
        results[label] = samples
    return results


def latency(path, runs):
    source = f"""
import duckndash as d
data = d.Dataset({str(path)!r}, columns=(d.Column('adjusted', 'coalesce(written_premium, 0)'),))
metrics = (d.Metric('quotes','COUNT(*)'), d.Metric('premium','SUM(adjusted)'),
           d.RollingMetric('quotes', d.CalendarWindow('days', 7), name='moving'))
d.Dashboard('Trading dates',data,metrics,
    filters=d.FilterGroup('Dates', d.Filter('{AXIS}', widget='date_range')),
    plots=(d.TimeSeriesPlot('Quotes','{AXIS}',('quotes','moving'),group_by='pricing_model'),
           d.TimeSeriesPlot('Premium','{AXIS}','premium',group_by='pricing_model'))).render()
"""
    samples = {'wrapped': [], 'native': []}
    # Use the same date ranges in both modes. New sessions keep Apply cold.
    for trial in range(runs):
        for mode in (('wrapped', 'native') if trial % 2 == 0 else ('native', 'wrapped')):
            if mode == 'wrapped':
                original = d.DuckDBEngine._where

                def where(engine, filters, *, native_time_axis=None):
                    return original(engine, filters)
                context = patch.object(d.DuckDBEngine, '_where', where)
            else:
                from contextlib import nullcontext
                context = nullcontext()
            with context:
                app = AppTest.from_string(source).run()
                try:
                    widget = app.date_input[0]
                    start = DAY + timedelta(days=trial % 7)
                    widget.set_value((start, start + timedelta(days=6)))
                    button = next(b for b in app.button if b.label == 'Apply filters')
                    started = perf_counter()
                    button.click().run()
                    samples[mode].append(perf_counter() - started)
                    assert not app.exception and not app.error
                finally:
                    app.session_state['dashboard:Trading dates:engine'][1].close()
    return {key: dict(samples_seconds=values, median_seconds=median(values))
            for key, values in samples.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trading', type=Path, default=DATA_DIR / 'trading.parquet')
    parser.add_argument('--runs', type=int, default=12)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    metrics = (d.Metric('quotes', 'COUNT(*)'), d.Metric('premium', 'SUM(adjusted)'),
               d.Metric('direct', 'COUNT(*)', scope='direct'),
               d.RollingMetric('quotes', d.CalendarWindow('days', 7), name='moving'))
    with TemporaryDirectory() as folder:
        paths = {'original': args.trading}
        for name in ('ordered', 'shuffled'):
            path = Path(folder) / f'{name}.parquet'
            fixture(args.trading, path, ordered=name == 'ordered')
            paths[name] = path
        results = {}
        for name, path in paths.items():
            dataset = d.Dataset(str(path), columns=(d.Column('adjusted', 'coalesce(written_premium, 0)'),))
            results[name] = analytics(dataset, metrics)
        for name in ('ordered', 'shuffled'):
            results[name]['apply'] = latency(paths[name], args.runs)
        print(json.dumps({
            'command': shlex.join([sys.executable, *sys.argv]),
            'duckdb': duckdb.__version__,
            'fixture': str(args.trading),
            'row_group_size_ns_copies': 8192,
            'apply_pairs': args.runs,
            'results': results,
        }, indent=2))


if __name__ == '__main__':
    main()

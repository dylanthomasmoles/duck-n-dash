"""Standalone performance prototypes. Nothing here is part of the DuckNDash API."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, is_dataclass, replace
from datetime import date, datetime
import json
from pathlib import Path
import resource
import re
import shlex
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import duckdb
import polars as pl

import duckndash as d
from duckndash.engine import quote


def peak_bytes():
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == 'darwin' else rss * 1024


def timed(fn):
    start = perf_counter()
    result = fn()
    return result, perf_counter() - start


def profile(connection, sql, params):
    plan = json.loads(connection.sql('EXPLAIN (ANALYZE, FORMAT JSON) ' + sql,
                                     params=params).fetchall()[0][1])
    pending = list(plan.get('operator', ()))
    operators = Counter()
    scan_rows = []
    while pending:
        operator = pending.pop()
        pending.extend(operator.get('children', ()))
        name = operator.get('extra_info', {}).get('Function', operator.get('type'))
        operators[name] += 1
        if operator.get('type') == 'TABLE_SCAN':
            scan_rows.append(operator.get('intermediate_rows'))
    query = plan.get('query', {})
    return dict(operators=dict(operators), scan_output_rows=scan_rows,
                scanned_rows=query.get('total_rows_scanned'),
                row_groups_scanned=query.get('total_row_groups_scanned'),
                row_groups_available=query.get('total_row_groups_to_scan'),
                peak_buffer_bytes=plan.get('system', {}).get('peak_buffer_memory'))


DEMAND_SCATTER = 'GBM residuals versus prediction'
CAP = 20_000
SEED = 42


def scatter_sql(engine, plot, filters):
    columns = tuple(dict.fromkeys((plot.x, *plot.y, *plot.group_by, *plot.hover_columns)))
    expressions = ', '.join(map(quote, columns))
    condition, params = engine._where(filters)
    full = f'SELECT {expressions} FROM {engine._report_source} WHERE {condition} AND {quote(plot.x)} IS NOT NULL'
    sample = f'{full} ORDER BY hash({SEED}, {expressions}), {expressions} LIMIT {CAP}'
    return columns, full, sample, params


def sampled_data(view, plot, filters):
    engine = view.engine
    with engine._lock:
        engine._refresh()
        with engine._population(filters):
            columns, _, sample, params = scatter_sql(engine, plot, filters)
            key = ('experimental_scatter', columns, repr(filters), CAP, SEED)
            return engine._cached(key, lambda: engine._connection.sql(sample, params=params).pl())


def sampled_figure(plot, frame, metrics=None):
    figure = plot.figure_from_data(frame, metrics)
    return figure.update_layout(title=f'{plot.name} · Sample capped at {CAP:,} rows')


def install_sampled_demand(stack):
    """Benchmark-only hooks. Standalone and table preparation still use raw rows."""
    from duckndash.views import ViewResults
    prepare = ViewResults.prepare
    figure = d.ScatterPlot.figure_from_results

    def prepare_chart(view, plot, filters=(), *, chart=True, **options):
        if chart and isinstance(plot, d.ScatterPlot) and plot.name == DEMAND_SCATTER:
            return sampled_data(view, plot, tuple(filters)), {}, view.metrics
        return prepare(view, plot, filters, chart=chart, **options)

    def present(plot, frame, results, metrics):
        if plot.name == DEMAND_SCATTER:
            return sampled_figure(plot, frame, metrics)
        return figure(plot, frame, results, metrics)

    stack.enter_context(patch.object(ViewResults, 'prepare', prepare_chart))
    stack.enter_context(patch.object(d.ScatterPlot, 'figure_from_results', present))


def scatter(args):
    from demand_dashboard import build_dashboard

    dashboard = build_dashboard()
    plot = next(p for p in dashboard.leaf_plots if p.name == DEMAND_SCATTER)
    columns = (plot.x, *plot.y, *plot.group_by, *plot.hover_columns)
    filters = (d.Predicate('evaluation_split', 'eq', 'out_of_time_test'),)
    if args.filtered:
        filters += (d.Predicate('cover_level', 'eq', 'Silver'),)
    with d.DuckDBEngine(dashboard.dataset, dashboard.metrics) as engine:
        # Reproduce rows() through the same prepared population, then cap before Arrow transfer.
        engine._refresh()
        with engine._population(filters):
            columns, sql, sample, params = scatter_sql(engine, plot, filters)
            by_config = {'baseline': sql, 'candidate': sample}
            selected_sql = by_config[args.configuration]
            timings = []
            cold = []
            warm = []
            payload = None
            key = ('experimental_scatter', columns, filters, 20_000, 42, args.configuration)
            for _ in range(args.runs):
                engine._cache.pop(key, None)

                def resolve():
                    return engine._cached(key, lambda: engine._connection.sql(selected_sql, params=params).pl())

                frame, elapsed = timed(resolve)
                cold.append(elapsed)
                cached, elapsed = timed(resolve)
                warm.append(elapsed)
                assert frame.equals(cached)
                def build():
                    return (sampled_figure(plot, frame) if args.configuration == 'candidate'
                            else plot.figure_from_data(frame))

                figure, figure_time = timed(build)
                payload, json_time = timed(figure.to_json)
                timings.append((figure_time, json_time))
            rss = peak_bytes()
            plans = {name: profile(engine._connection, query, params) for name, query in by_config.items()}
            full = engine._connection.sql(sql, params=params).pl()
            sample_frame = engine._connection.sql(sample, params=params).pl()
            expected_rows = full.sort(columns)
            assert expected_rows.equals(plot.data(engine, filters=filters).sort(columns))
            assert sample_frame.equals(engine._connection.sql(sample, params=params).pl())
            assert sample_frame.join(full, on=list(columns), how='anti', nulls_equal=True).is_empty()
            assert len(sample_frame) == min(len(full), 20_000)
            if args.configuration == 'candidate':
                from duckndash.reports import snapshot
                from duckndash.views import ViewResults

                view = ViewResults(engine)
                from contextlib import ExitStack
                with ExitStack() as stack:
                    install_sampled_demand(stack)
                    stack.enter_context(patch.object(engine, 'rows',
                        side_effect=AssertionError('full rows requested by chart')))
                    prepared = view.prepare(plot, filters)
                    on_screen = plot.figure_from_results(*prepared).to_json()
                    exported = snapshot('Sample', (plot,), (plot.name,), engine, filters, view_results=view)
                    assert json.loads(exported.sections[0].content) == json.loads(on_screen) == json.loads(payload)
                table = d.DataTable.from_plot('Uncapped rows', plot)
                assert expected_rows.equals(table.data(engine, filters=filters).sort(columns))
            if args.html:
                Path(args.html).write_text(figure.to_html(include_plotlyjs=True))
    return dict(cold_seconds=median(cold), cached_seconds=median(warm),
                figure_seconds=median(row[0] for row in timings),
                json_seconds=median(row[1] for row in timings), chart_bytes=len(payload.encode()),
                rows=len(frame), full_rows=len(full), measurement_peak_rss_bytes=rss, profiles=plans,
                parity='full standalone data and filtered sample membership, alignment and repeatability checked')


def temporal_fixture(folder, ordered, *, files=1, precision="TIMESTAMP"):
    path = folder / ('source/*.parquet' if files > 1 else 'source.parquet')
    if files > 1:
        path.parent.mkdir()
    rows = 131_072
    with duckdb.connect(config={'threads': 2, 'memory_limit': '512MB'}) as connection:
        seq = 'i' if ordered else 'hash(i)'
        for part in range(files):
            output = str(path.parent / f'{part}.parquet' if files > 1 else path).replace("'", "''")
            connection.execute(f"""COPY (
                SELECT CAST(make_timestamp_ns(1767225600000000000 + i * 1000000000 + i % 13)
                            AS {'TIMESTAMP' if precision == 'TIMESTAMP_S' else precision}) AS ts,
                       i % 11 AS amount, i % 4 AS channel
                FROM range({rows * part // files}, {rows * (part + 1) // files}) t(i)
                ORDER BY {seq}
            ) TO '{output}' (FORMAT parquet, ROW_GROUP_SIZE 2048)""")
    return str(path)


def native(args):
    with TemporaryDirectory() as temp:
        path = temporal_fixture(Path(temp), args.ordered, precision=args.precision)
        preparation = (f'SELECT * REPLACE (CAST(ts AS {args.precision}) AS ts) FROM source'
                       if args.precision in ('TIMESTAMP_S', 'TIMESTAMP_MS') else 'SELECT * FROM source')
        dataset = d.Dataset(path, preparation_sql=preparation)
        metrics = (d.Metric('sales', 'SUM(amount)'), d.Metric('scoped', 'SUM(amount)', scope='cohort'),
                   d.RollingMetric('sales', d.CalendarWindow('days', 2), name='rolling'))
        with d.DuckDBEngine(dataset, metrics) as engine:
            start, stop = datetime(2026, 1, 1, 0, 1), datetime(2026, 1, 1, 0, 10)
            if args.broad or args.precision == 'DATE':
                start, stop = date(2026, 1, 1), date(2026, 1, 2)
            base = d.QuerySpec(('sales',), x='ts', grain='daily' if args.precision == 'DATE' else 'minute')
            bound = d.Predicate('ts', 'range', (start, stop))
            specs = {
                'bounded': replace(base, filters=(bound,)),
                'nanosecond_endpoint': replace(base, filters=(bound,)),
                'open_left': replace(base, filters=(replace(bound, value=(None, stop)),)),
                'open_right': replace(base, filters=(replace(bound, value=(start, None)),)),
                'inclusive_day': replace(base, filters=(replace(bound, value=(date(2026, 1, 1), date(2026, 1, 1))),)),
                'scoped': replace(base, metrics=('sales', 'scoped'),
                                  filters=(bound, replace(bound, scope='cohort'))),
                'rolling_history': replace(base, metrics=('rolling',), filters=(bound,)),
            }
            results = {'axis_type': engine.schema()['ts']}
            for case, spec in specs.items():
                with engine._population(spec.filters, spec):
                    wrapped, params = engine._bind(*engine._compile(spec))
                    if case == 'nanosecond_endpoint':
                        # Python datetimes have microsecond resolution; shift the
                        # bound parameters themselves to probe sub-microsecond comparisons.
                        first_bound = params[0]
                        params = [value + 7 if value == first_bound else value for value in params]
                    native_sql, replacements = re.subn(r'epoch_ns\(CAST\(([\w."]+) AS TIMESTAMP_NS\)\) ([<>]=) (\$\d+)',
                                                       r'\1 \2 make_timestamp_ns(\3)', wrapped)
                    baseline = engine._connection.sql(wrapped, params=params).pl()
                    candidate = engine._connection.sql(native_sql, params=params).pl()
                    result = dict(parity=baseline.equals(candidate), rows=baseline.height,
                                  replaced_predicates=replacements)
                    if replacements:
                        for label, sql in (('baseline', wrapped), ('candidate', native_sql)):
                            result[label] = dict(
                                seconds=median(timed(lambda: engine._connection.sql(sql, params=params).pl())[1]
                                               for _ in range(args.runs)),
                                profile=profile(engine._connection, sql, params))
                    results[case] = result
            return results


def logical_bytes(value, seen=None):
    """Logical byte estimate. Deduplicate Python objects, not distinct Arrow views."""
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    if isinstance(value, pl.DataFrame):
        return value.estimated_size()
    if isinstance(getattr(value, 'nbytes', None), int):
        return value.nbytes
    if isinstance(value, dict):
        return sum(logical_bytes(item, seen) for item in value.values())
    if is_dataclass(value) and not isinstance(value, type):
        return sum(logical_bytes(getattr(value, field.name), seen) for field in fields(value))
    if isinstance(value, (list, tuple)):
        return sum(logical_bytes(item, seen) for item in value)
    return 0


class BudgetEngine(d.DuckDBEngine):
    # A local experiment. Keep the public engine's tested entry limit too.
    budget = 2 * 1024**2

    def _cached(self, key, compute):
        with self._lock:
            self._refresh()
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            value = compute()
            size = logical_bytes(value)
            if size <= self.budget:
                while self._cache and (len(self._cache) >= self.cache_entries or
                                       sum(map(logical_bytes, self._cache.values())) + size > self.budget):
                    self._cache.popitem(last=False)
                self._cache[key] = value
            return value


def retention(args):
    with TemporaryDirectory() as temp:
        path = temporal_fixture(Path(temp), ordered=True)
        dataset = d.Dataset(path)
        kind = BudgetEngine if args.configuration == 'candidate' else d.DuckDBEngine
        metric = d.Metric('total', 'SUM(amount)', null_value=0)
        bootstrap = d.BootstrapSpec('total', group_by='channel', draws=1_000)
        specs = [tuple([d.Predicate('amount', 'range', (i, i + 2))]) for i in range(9)]
        retained = []

        def session():
            with kind(dataset, (metric,)) as engine:
                oldest = None
                for filters in specs:
                    raw = engine.rows(('ts', 'amount', 'channel'), filters=filters)
                    if oldest is None:
                        oldest = raw
                    aggregate = d.QuerySpec(('total',), x='ts', grain='minute', filters=filters)
                    engine.query(aggregate)
                    engine.bayesian_bootstrap(bootstrap, filters)
                    assert len(raw)
                by_kind = Counter()
                for key, value in engine._cache.items():
                    by_kind[key[0]] += logical_bytes(value)
                before = tuple(engine._cache)
                fresh = engine.rows(('ts', 'amount', 'channel'), filters=specs[-1])
                assert fresh.equals(raw)
                result = dict(entries=len(before), by_kind=dict(by_kind),
                              first_rows_retained=any(k[0] == 'rows' and repr(specs[0]) in k for k in before),
                              last_rows_retained=any(k[0] == 'rows' and repr(specs[-1]) in k for k in before))
                retained.append(engine._cache.copy())
                assert engine.rows(('ts', 'amount', 'channel'), filters=specs[0]).equals(oldest)
                engine.refresh()
                assert not engine._cache
                assert engine.rows(('ts', 'amount', 'channel'), filters=specs[-1]).equals(raw)
                if isinstance(engine, BudgetEngine):
                    oversized = engine.rows(('ts', 'amount', 'channel'))
                    assert logical_bytes(oversized) > engine.budget
                    assert not any(key[0] == 'rows' and repr(()) in key for key in engine._cache)
                return result
        started = perf_counter()
        with ThreadPoolExecutor(max_workers=args.sessions) as executor:
            results = list(executor.map(lambda _: session(), range(args.sessions)))
        return dict(sessions=results, session_wall_seconds=perf_counter() - started,
                    logical_total_bytes=logical_bytes(retained), budget_bytes=BudgetEngine.budget,
                    parity='eviction/reuse, refresh invalidation and oversized result checked')


def storage(args):
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        source, write_time = timed(lambda: temporal_fixture(folder, ordered=args.ordered))
        dataset = d.Dataset(source, columns=(d.Column('prepared_value', 'amount * 3 + 1'),),
                            post_filter_columns=(d.Column('dynamic_value', 'prepared_value - AVG(prepared_value) OVER ()'),))
        spec = d.QuerySpec(('total', 'dynamic'), x='ts', grain='minute', group_by=('channel',),
                           filters=(d.Predicate('ts', 'range', (datetime(2026, 1, 1), datetime(2026, 1, 1, 4))),))
        metrics = (d.Metric('total', 'SUM(prepared_value)'), d.Metric('dynamic', 'SUM(dynamic_value)'))
        expected = []
        with d.DuckDBEngine(dataset, metrics) as reference:
            for hour in range(1, 10):
                query = replace(spec, filters=(d.Predicate('ts', 'range',
                                (datetime(2026, 1, 1, hour), datetime(2026, 1, 1, hour + 4))),))
                expected.append((query, reference.query(query).sort('ts', 'channel')))
        def session(index):
            from polars.testing import assert_frame_equal

            materialized = folder / f'prepared-{index}.duckdb'
            timings = []
            files = []
            engine, init_time = timed(lambda: d.DuckDBEngine(dataset, metrics))
            with engine:
                def build():
                    engine._connection.execute(f"ATTACH '{materialized}' AS materialized")
                    engine._connection.execute('CREATE OR REPLACE TABLE materialized.snapshot AS SELECT * FROM prepared ORDER BY ts')
                    engine._connection.execute('CREATE OR REPLACE VIEW prepared AS SELECT * FROM materialized.snapshot')

                import_time = 0
                if args.configuration == 'candidate':
                    _, import_time = timed(build)
                for query, result in expected:
                    actual, latency = timed(lambda: engine.query(query))
                    timings.append(latency)
                    assert_frame_equal(result, actual.sort('ts', 'channel'), rel_tol=1e-8, abs_tol=1e-8)
                with engine._population(expected[0][0].filters, expected[0][0]):
                    sql, params = engine._bind(*engine._compile(expected[0][0]))
                    runtime = profile(engine._connection, sql, params)
                def refresh():
                    engine.refresh()
                    if args.configuration == 'candidate':
                        engine._connection.execute('DETACH materialized')
                        build()

                _, refresh_time = timed(refresh)
                assert_frame_equal(expected[0][1], engine.query(expected[0][0]).sort('ts', 'channel'),
                                   rel_tol=1e-8, abs_tol=1e-8)
            files = list(folder.glob(f'prepared-{index}.duckdb*'))
            return dict(init_seconds=init_time, sort_and_import_seconds=import_time,
                        refresh_seconds=refresh_time, median_uncached_seconds=median(timings),
                        native_disk_bytes=sum(path.stat().st_size for path in files), profile=runtime)

        with ThreadPoolExecutor(max_workers=args.sessions) as executor:
            results = list(executor.map(session, range(args.sessions)))

        def schema_refresh():
            from polars.testing import assert_frame_equal

            source_dir = folder / 'schema'
            source_dir.mkdir()
            frame = pl.read_parquet(source).head(50)
            frame.write_parquet(source_dir / 'original.parquet')
            evolving = replace(dataset, paths=str(source_dir / '*.parquet'))
            query = replace(spec, x=None, grain='overall', filters=(), group_by=())
            with d.DuckDBEngine(evolving, metrics) as engine:
                def build():
                    engine._connection.execute('CREATE OR REPLACE TABLE prepared_snapshot AS SELECT * FROM prepared ORDER BY ts')
                    engine._connection.execute('CREATE OR REPLACE VIEW prepared AS SELECT * FROM prepared_snapshot')

                if args.configuration == 'candidate':
                    build()
                first = engine.query(query)
                frame.with_columns(amount=pl.col('amount') + 9, added=pl.lit(True)).write_parquet(
                    source_dir / 'added.parquet')
                engine.refresh()
                if args.configuration == 'candidate':
                    build()
                assert 'added' in engine.schema()
                expanded = engine.query(query)
                assert first['total'][0] < expanded['total'][0]
                with d.DuckDBEngine(evolving, metrics) as reference:
                    assert_frame_equal(expanded, reference.query(query), abs_tol=1e-8)

        schema_refresh()
        return dict(results=results, parquet_bytes=Path(source).stat().st_size,
                    parquet_sort_and_write_seconds=write_time,
                    parity='uncached aggregates, dynamic post-filter expressions and expanded manifest/schema checked')

def browser(args):
    from itertools import count
    from urllib.request import urlopen
    from websockets.sync.client import connect

    target = json.load(urlopen(f'http://127.0.0.1:{args.debug_port}/json/list'))[0]
    sequence = count(1)
    samples = []
    if not args.html:
        raise ValueError('browser requires --html generated by the scatter experiment')
    html_path = Path(args.html).resolve()
    html = html_path.read_text()
    # Capture the actual Plotly.newPlot promise before its first call in the exported figure.
    needle = 'Plotly.newPlot('
    updated = html.rsplit(needle, 1)
    updated = ('window.plotStart=performance.now(); window.plotPromise=Plotly.newPlot(').join(updated)
    html_path.with_suffix('.timed.html').write_text(updated)
    url = html_path.with_suffix('.timed.html').as_uri()
    with connect(target['webSocketDebuggerUrl'], max_size=2**20) as socket:
        def cdp(method, **params):
            identifier = next(sequence)
            socket.send(json.dumps(dict(id=identifier, method=method, params=params)))
            while True:
                result = json.loads(socket.recv(timeout=90))
                if result.get('id') == identifier:
                    if 'error' in result:
                        raise RuntimeError(result['error'])
                    return result['result']

        for sample in range(args.runs):
            cdp('Page.navigate', url=f'{url}?trial={sample}')
            deadline = perf_counter() + 60
            while True:
                result = cdp('Runtime.evaluate', expression='Boolean(window.plotPromise)', returnByValue=True)
                if result.get('result', {}).get('value'):
                    break
                if perf_counter() > deadline:
                    raise TimeoutError('Plotly figure failed to start')
                from time import sleep
                sleep(.02)
            result = cdp('Runtime.evaluate', expression="""(async () => {
                const graph = await window.plotPromise;
                const initial = performance.now();
                const [low, high] = graph._fullLayout.xaxis.range;
                const start = performance.now();
                await Plotly.relayout(graph, {'xaxis.range': [low + (high-low)*.15, high - (high-low)*.15]});
                await new Promise(requestAnimationFrame);
                return {first_plot_ms: initial-window.plotStart,
                        zoom_ms: performance.now()-start, points: graph._fullData[0]._length};
            })()""", awaitPromise=True, returnByValue=True)
            samples.append(result['result']['value'])
    return dict(samples=samples, medians={key: median(sample[key] for sample in samples) for key in samples[0]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment', choices=('scatter', 'native', 'retention', 'storage', 'browser'))
    parser.add_argument('--configuration', choices=('baseline', 'candidate'), default='baseline')
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--sessions', type=int, default=1)
    parser.add_argument('--debug-port', type=int, default=9777)
    parser.add_argument('--filtered', action='store_true')
    parser.add_argument('--ordered', action='store_true')
    parser.add_argument('--broad', action='store_true')
    parser.add_argument('--precision', choices=('DATE', 'TIMESTAMP_S', 'TIMESTAMP_MS', 'TIMESTAMP', 'TIMESTAMP_NS'), default='TIMESTAMP')
    parser.add_argument('--html', help='Write the scatter figure for a separate browser run')
    args = parser.parse_args()
    results = {'scatter': scatter, 'native': native, 'retention': retention, 'storage': storage, 'browser': browser}[args.experiment](args)
    print(json.dumps(dict(command=shlex.join([sys.executable, *sys.argv]), options=vars(args),
                          duckdb=duckdb.__version__, peak_rss_bytes=peak_bytes(), **results), indent=2))


if __name__ == '__main__':
    main()

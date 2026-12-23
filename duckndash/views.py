"""Display requests and their render-local results."""
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Callable

from duckdb import OutOfMemoryException

from .models import BinSpec, DataView, QuerySpec, reference_modes, time_bound_ns


@dataclass(frozen=True)
class Aggregate:
    query: QuerySpec
    columns: tuple[str, ...] | None = None
    view_name: str | None = None

    def projection(self, query):
        if self.columns is None:
            return query
        missing = set(self.columns).difference(query.metrics)
        if missing:
            raise ValueError(f"DataView {self.view_name!r} does not return: {', '.join(sorted(missing))}")
        return replace(query, metrics=self.columns)


@dataclass(frozen=True)
class Operation:
    method: str
    args: tuple
    options: dict


@dataclass(frozen=True)
class DisplayData:
    display: object


@dataclass(frozen=True)
class NestedPopulation:
    build: Callable


class ResolvedResults(dict):
    """Named results plus the effective specifications of aggregate requests."""

    def __init__(self):
        super().__init__()
        self.queries = {}


def operation(method, *args, **options):
    return Operation(method, args, options)


def aggregate(query, view, columns):
    return Aggregate(view.query, columns, view.name) if view is not None else Aggregate(query)


def display_filters(display, filters):
    return filters if getattr(display, 'supports_scopes', True) else tuple(p for p in filters if p.scope is None)


def _reference_intervals(boundaries):
    if boundaries is not None:
        return tuple((time_bound_ns(at), label) for at, label in boundaries)


class ViewResults:
    def __init__(self, engine, failures=None):
        self.engine = engine
        self.frames = {}
        self.prepared = {}
        self.planned = {}
        self.reference_plans = {}
        self._reference_mode_cache = {}
        self._inline_schema_ready = False
        self.failures = failures if failures is not None else OrderedDict()

    @property
    def metrics(self):
        return self.engine.metrics

    def effective(self, query, filters):
        if not self._inline_schema_ready and any(isinstance(group, BinSpec) for group in query.group_by):
            self.engine.schema()
            self._inline_schema_ready = True
        return self.engine._canonical_query(replace(query, filters=tuple(filters) + query.filters))

    def _aggregates(self, requests):
        for request in requests.values():
            if isinstance(request, Aggregate):
                yield request
            elif isinstance(request, DisplayData):
                yield from self._aggregates(request.display.data_requests(chart=False))

    def plan(self, displays, filters):
        declarations = [(display.data_requests(), display_filters(display, filters)) for display in displays]
        self._plan(declarations)
        for requests, applied in declarations:
            for request in requests.values():
                if not isinstance(request, Operation) or request.method not in (
                        'time_series_averages', 'time_series_reference_periods'):
                    continue
                spec = self.effective(request.args[0], applied)
                for name, mode in self._reference_modes(spec, request.options.get('modes', 'period')).items():
                    key = (repr(replace(spec, metrics=())), mode,
                           _reference_intervals(request.options.get('boundaries')))
                    self.reference_plans.setdefault(key, {})[name] = None

    def _plan(self, declarations):
        batches = {}
        for requests, filters in declarations:
            for request in self._aggregates(requests):
                query = self.effective(request.query, filters)
                key = repr(query)
                if key in self.planned or not query.metrics or len(set(query.metrics)) != len(query.metrics):
                    continue
                shape = self.engine._query_shape(query)
                batches.setdefault(shape, {})[key] = query
        for members in batches.values():
            queries = tuple(members.values())
            names = tuple(dict.fromkeys(name for query in queries for name in query.metrics))
            combined = replace(queries[0], metrics=names)
            # An existing superset is a required request in its own right.
            superset = next((q for q in queries if set(q.metrics) == set(names)), None)
            if superset is not None:
                combined = superset
            for key in members:
                self.planned[key] = (combined, superset is None)

    def _frame(self, request, query, projection):
        key = repr(query)
        combined, optional = self.planned.get(key, (query, False))
        combined_key = repr(combined)
        failure = (combined_key, repr(self.metrics), getattr(self.engine, '_version', None))
        if combined_key not in self.frames:
            if optional and failure in self.failures:
                self.failures.move_to_end(failure)
            else:
                try:
                    self.frames[combined_key] = self.engine.query(combined)
                except OutOfMemoryException as error:
                    if not optional:
                        if request.view_name is not None and combined_key == key:
                            self._view_memory_error(request, error)
                        raise
                    self._remember_failure(failure)
        if combined_key in self.frames:
            frame = self.frames[combined_key]
        else:
            if key not in self.frames:
                try:
                    self.frames[key] = self.engine.query(query)
                except OutOfMemoryException as error:
                    if request.view_name is not None:
                        self._view_memory_error(request, error)
                    raise
            frame = self.frames[key]
        dimensions = (projection.x,) if projection.x is not None else ()
        return frame.select(*dimensions, *projection.group_by, *projection.metrics)

    def _remember_failure(self, key):
        self.failures[key] = None
        while len(self.failures) > self.engine.cache_entries:
            self.failures.popitem(last=False)

    @staticmethod
    def _view_memory_error(request, error):
        raise OutOfMemoryException(
            f"DataView {request.view_name!r} exceeded the memory limit. "
            f"Narrow its metrics, date range, or grouping. {error}"
        ) from error

    def _reference_modes(self, spec, modes):
        key = (spec.metrics, repr(modes))
        if key not in self._reference_mode_cache:
            self._reference_mode_cache[key] = reference_modes(modes, spec.metrics, self.metrics)
        return self._reference_mode_cache[key]

    def _reference_batch(self, spec, names, mode, boundaries):
        intervals = _reference_intervals(boundaries)
        plan = self.reference_plans.get((repr(replace(spec, metrics=())), mode, intervals), {})
        combined = tuple(dict.fromkeys((*plan, *names)))

        def resolve(request, key):
            if key not in self.frames:
                if boundaries is None:
                    self.frames[key] = self.engine.time_series_averages(request, modes=mode)
                else:
                    self.frames[key] = self.engine.time_series_reference_periods(
                        request, modes=mode, boundaries=boundaries)
            return self.frames[key]

        request = replace(spec, metrics=combined)
        key = ('references', repr(request), mode, intervals)
        failure = (key, repr(self.metrics), getattr(self.engine, '_version', None))
        if set(combined) == set(names):
            return resolve(request, key)
        if failure in self.failures:
            self.failures.move_to_end(failure)
        else:
            try:
                return resolve(request, key)
            except OutOfMemoryException:
                self._remember_failure(failure)
        request = replace(spec, metrics=names)
        return resolve(request, ('references', repr(request), mode, intervals))

    def _references(self, spec, selected, boundaries=None):
        # Date and midnight datetime requests share work but keep their authored endpoints.
        endpoints = {time_bound_ns(at): at for at, _ in boundaries or ()}

        def endpoint(value):
            return endpoints[time_bound_ns(value)] if value is not None else None

        frames = {}
        for mode in ('mean', 'period'):
            names = tuple(name for name in selected if selected[name] == mode)
            if not names:
                continue
            result = self._reference_batch(spec, names, mode, boundaries)
            if boundaries is None:
                result = ((None, None, None, result),)
            for start, stop, label, frame in result:
                interval = (endpoint(start), endpoint(stop), label)
                frames.setdefault(interval, []).append(frame.select(*spec.group_by, *names))
        projection = replace(spec, metrics=tuple(selected))
        if boundaries is None:
            return self.engine._merge_references(projection, frames[None, None, None])
        # A primary can be evicted between modes. In that case only the
        # resident pass knew which empty intervals to omit.
        if len(set(selected.values())) == 1:
            return tuple((*interval, parts[0]) for interval, parts in frames.items())
        return tuple((*interval, self.engine._merge_references(projection, parts))
                     for interval, parts in frames.items() if len(parts) == 2)

    def _execute(self, request, filters):
        options = request.options.copy()
        args = request.args
        if args and isinstance(args[0], QuerySpec):
            args = (self.effective(args[0], filters), *args[1:])
        else:
            options['filters'] = tuple(filters) + tuple(options.get('filters', ()))
        if request.method in ('time_series_averages', 'time_series_reference_periods'):
            modes = self._reference_modes(args[0], options.get('modes', 'period'))
            if modes:
                return self._references(args[0], modes, options.get('boundaries'))
            options['modes'] = modes
        key = (request.method, repr(args), repr(sorted(options.items())))
        if key not in self.frames:
            self.frames[key] = getattr(self.engine, request.method)(*args, **options)
        return self.frames[key]

    def resolve(self, requests, filters=()):
        filters = tuple(filters)
        results = ResolvedResults()
        for name, request in requests.items():
            if isinstance(request, Aggregate):
                query = self.effective(request.query, filters)
                projection = request.projection(query)
                results[name] = self._frame(request, query, projection)
                results.queries[name] = projection
            elif isinstance(request, Operation):
                results[name] = self._execute(request, filters)
            elif isinstance(request, DisplayData):
                results[name], _, _ = self.prepare(request.display, filters, chart=False)
            else:
                raise TypeError(f'Unsupported data request {name!r}: {type(request).__name__}')
        return results

    def prepare(self, display, filters=(), *, chart=True, **options):
        filters = tuple(filters)
        key = (id(display), repr(filters), repr(sorted(options.items())), chart)
        if key not in self.prepared:
            requests = display.data_requests(chart=chart, **options)
            self._plan(((requests, filters),))
            if chart and not display.chart_uses_own_primary:
                frame, primary, _ = self.prepare(display, filters, chart=False, **options)
                results = self._presentation_results(requests, primary, frame, filters)
            else:
                results = self.resolve(requests, filters)
                frame = display.prepare_data(results, self.metrics)
            self.prepared[key] = (display, frame, results)
        _, frame, results = self.prepared[key]
        return frame, results, self.metrics

    def _presentation_results(self, requests, primary, frame, filters):
        # Presentation-only dependencies cannot influence data preparation.
        extra = {name: request for name, request in requests.items() if name not in primary}
        results = self.resolve({name: request for name, request in extra.items()
                                if not isinstance(request, NestedPopulation)}, filters)
        results.update(primary)
        results.queries.update(primary.queries)
        for name, request in extra.items():
            if isinstance(request, NestedPopulation):
                from .engine import DuckDBEngine
                child, metrics = request.build(frame, self.metrics)
                with DuckDBEngine.from_frame(frame, metrics) as engine:
                    results[name] = (child, ViewResults(engine).prepare(child))
        return results


def check_view_binding(view, options=(), query_options=()):
    if not isinstance(view, DataView):
        raise TypeError("Expected a DataView object")
    conflicts = sorted(set(options).intersection(query_options))
    if conflicts:
        raise TypeError(f"Unsupported options for a view-backed display: {', '.join(conflicts)}")

"""Query-local derived-column stages, under the engine's session lock."""
from contextlib import contextmanager
from functools import wraps
from inspect import signature

from .models import Predicate, QuerySpec


def population_query(method):
    """Apply the same shared population to every analytical entry point."""
    parameters = signature(method)
    @wraps(method)
    def execute(self, *args, **kwargs):
        bound = parameters.bind(self, *args, **kwargs)
        spec = bound.arguments.get('spec')
        filters = spec.filters if isinstance(spec, QuerySpec) else bound.arguments.get('filters', ())
        # Materialize iterables once; generators must not disappear during staging.
        filters = tuple(filters)
        if 'filters' in bound.arguments:
            bound.arguments['filters'] = filters
        with self._lock:
            self._refresh()
            with self._population(filters, spec):
                return method(*bound.args, **bound.kwargs)
    return execute


class PopulationStages:
    def _append_columns(self, sql, definitions, available):
        from .engine import quote
        import duckdb
        names = {name.lower() for name in available}
        for column in definitions:
            if column.name.lower() in names:
                raise ValueError(f'Column collides with an existing source/derived column: {column.name}')
            sql = f'SELECT *, ({column.expression}) AS {quote(column.name)} FROM ({sql}) AS __de_stage'
            try:
                schema = self._connection.sql(sql).columns
            except duckdb.Error as error:
                raise ValueError(f'Invalid Column {column.name}: unresolved reference or expression: {error}') from error
            names = {name.lower() for name in schema}
        return sql

    def _check_filter_column(self, column):
        if isinstance(column, str) and column.lower() in self._post_names:
            raise ValueError(f'Post-filter column cannot be used as a filter: {column}')

    @contextmanager
    def _population(self, filters, spec=None):
        from .engine import quote
        for predicate in filters:
            self._check_filter_column(predicate.column)
        if not self.dataset.post_filter_columns:
            yield
            return
        shared = tuple(f for f in filters if f.scope is None)
        history_filters = shared
        if spec is not None:
            axis = spec.x or self.dataset.time_column
            if spec.grain != 'overall' or (spec.x and any(self._has_rolling(n) for n in spec.metrics)):
                history_filters = tuple(f for f in shared if not (f.column == axis and f.operator == 'range'))
            if spec.start is not None or spec.end is not None:
                axis = axis or self.dataset.time_column
                if axis is None:
                    raise ValueError('Reporting bounds require a time column')
                shared += (Predicate(axis, 'range', (spec.start, spec.end)),)
        where, params = self._where(shared)
        history_where, history_params = self._where(history_filters)
        depth = self._population_depth
        name, history = f'__de_population_{depth}', f'__de_history_{depth}'
        old = self._report_source, self._history_source, self._population_key
        # Binding via a relation persists values as literals in the query-local view.
        self._connection.sql(f'SELECT * FROM prepared WHERE {where}', params=params).create_view(name, replace=True)
        sql = self._append_columns(f'SELECT * FROM {name}', self.dataset.post_filter_columns, self._upfront_columns)
        derived = name + '_columns'
        self._connection.sql(sql).create_view(derived, replace=True)
        self._connection.sql(f'SELECT * FROM prepared WHERE {history_where}', params=history_params).create_view(history, replace=True)
        self._report_source, self._history_source = derived, history
        self._population_key = repr(shared)
        self._population_depth += 1
        try:
            yield
        finally:
            self._population_depth -= 1
            self._report_source, self._history_source, self._population_key = old
            for view in (derived, history, name):
                self._connection.execute(f'DROP VIEW IF EXISTS {quote(view)}')

"""Query-local derived-column stages, under the engine's session lock."""
from contextlib import contextmanager
from functools import wraps
from inspect import signature

from dataclasses import replace
from .models import BinSpec, Predicate, QuerySpec, group_name, group_names, normalize_groups


def independent_query(method):
    """Nested analytical calls start from their own population and band schema."""
    @wraps(method)
    def execute(self, *args, **kwargs):
        with self._lock:
            if not self._active_bands:
                return method(self, *args, **kwargs)
            with self._without_inline_population():
                return method(self, *args, **kwargs)
    return execute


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
            bands = ()
            if isinstance(spec, QuerySpec):
                spec = self._canonical_query(spec)
                bound.arguments['spec'] = spec
                bands = spec._bands
            elif 'group_by' in parameters.parameters:
                groups, bands = self._resolve_groups(bound.arguments.get('group_by', ()))
                bound.arguments['group_by'] = groups
            elif method.__name__ == 'bayesian_bootstrap':
                groups, bands = self._resolve_groups(spec.group_by)
                bound.arguments['spec'] = replace(spec, group_by=groups)
            options = {'bands': bands} if bands and not isinstance(spec, QuerySpec) else {}
            with self._population(filters, spec if isinstance(spec, QuerySpec) else None, **options):
                return method(*bound.args, **bound.kwargs)
    return independent_query(execute)


class PopulationStages:
    def _resolve_groups(self, value):
        groups = normalize_groups(value)
        if all(isinstance(group, str) for group in groups):
            return groups, ()
        named = {column.name.lower(): column for column in self.dataset.columns + self.dataset.post_filter_columns}
        types = self._inline_parent[2] if self._inline_parent is not None else self._columns
        available = {name.lower(): name for name in types}
        bands = []
        for group in groups:
            if not isinstance(group, BinSpec):
                continue
            name = group_name(group)
            if name.lower() in available:
                declared = named.get(name.lower())
                if declared is None or declared.name != name or declared.expression != group:
                    raise ValueError(f'Inline band {name!r} conflicts with an existing column; declare a distinct named band')
            else:
                self._validate_bin_source(group.column, group, types)
                bands.append(group)
        return group_names(groups), tuple(bands)

    def _canonical_query(self, spec):
        with self._lock:
            if spec._bands:
                names, bands = spec.group_by, spec._bands
            else:
                names, bands = self._resolve_groups(spec.group_by)
            dimensions = names + ((spec.x,) if spec.x else ()) + spec.metrics
            if len(set(name.lower() for name in dimensions)) != len(dimensions):
                raise ValueError('Grouping, axis and metric output names must be distinct')
            return replace(spec, group_by=names, _bands=bands) if names != spec.group_by else spec


    def _band_state(self):
        return (self._report_source, self._history_source, self._columns, self._upfront_columns,
                self._post_names, self._band_orders, self._active_bands)

    def _restore_band_state(self, state):
        (self._report_source, self._history_source, self._columns, self._upfront_columns,
         self._post_names, self._band_orders, self._active_bands) = state

    @contextmanager
    def _without_inline_population(self):
        parent = self._inline_parent
        current = self._band_state()
        self._restore_band_state(parent)
        self._inline_parent = None
        try:
            yield
        finally:
            self._restore_band_state(current)
            self._inline_parent = parent

    @contextmanager
    def _inline_population(self, bands):
        if not bands:
            yield
            return
        from .engine import quote
        old = self._band_state()
        parent = self._inline_parent
        self._inline_parent = old
        self._columns = dict(self._columns)
        self._upfront_columns = dict(self._upfront_columns)
        self._post_names = set(self._post_names)
        self._band_orders = dict(self._band_orders)
        self._active_bands = bands
        report, history = f'__de_band_report_{self._population_depth}', f'__de_band_history_{self._population_depth}'
        report_sql = f'SELECT * FROM {self._report_source}'
        history_sql = f'SELECT * FROM {self._history_source}' if self._history_source else None
        try:
            for band in bands:
                name = group_name(band)
                post = band.column.lower() in self._post_names
                source = report_sql if post else 'SELECT * FROM prepared'
                expression = self._band_expression(name, band, source, self._columns,
                                                   population=self._population_key if post else None)
                report_sql = f'SELECT *, ({expression}) AS {quote(name)} FROM ({report_sql}) AS __de_stage'
                if post:
                    self._post_names.add(name.lower())
                else:
                    self._upfront_columns[name] = 'VARCHAR'
                    if history_sql:
                        history_sql = f'SELECT *, ({expression}) AS {quote(name)} FROM ({history_sql}) AS __de_stage'
                self._columns[name] = 'VARCHAR'
            self._connection.sql(report_sql).create_view(report, replace=True)
            self._report_source = report
            if history_sql:
                self._connection.sql(history_sql).create_view(history, replace=True)
                self._history_source = history
            self._population_depth += 1
            try:
                yield
            finally:
                self._population_depth -= 1
        finally:
            self._restore_band_state(old)
            self._inline_parent = parent
            for view in (report, history):
                self._connection.execute(f'DROP VIEW IF EXISTS {quote(view)}')

    @contextmanager
    def _population(self, filters, spec=None, *, bands=()):
        bands = spec._bands if spec is not None else bands
        with self._base_population(filters, spec), self._inline_population(bands):
            yield

    def _append_columns(self, sql, definitions, available, *, population=None, schema_only=False):
        from .engine import quote
        import duckdb
        names = {name.lower() for name in available}
        for column in definitions:
            if column.name.lower() in names:
                raise ValueError(f'Column collides with an existing source/derived column: {column.name}')
            expression = column.expression
            if isinstance(expression, BinSpec):
                types = {name: str(dtype) for name, dtype, *_ in self._connection.sql(sql).description}
                upfront = population is not None and expression.column in self._upfront_columns
                source = 'SELECT * FROM prepared' if upfront else sql
                expression = self._band_expression(column.name, expression, source, types,
                                                   population=None if upfront else population, schema_only=schema_only)
            sql = f'SELECT *, ({expression}) AS {quote(column.name)} FROM ({sql}) AS __de_stage'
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
    def _base_population(self, filters, spec=None):
        from .engine import quote
        for predicate in filters:
            self._check_filter_column(predicate.column)
        if not self.dataset.post_filter_columns:
            yield
            return
        shared = tuple(f for f in filters if f.scope is None)
        history_filters = shared
        if spec is not None:
            axis = spec.x
            if spec.grain == 'overall' and spec.x and any(self._has_rolling(n) for n in spec.metrics):
                history_filters = tuple(f for f in shared if not (f.column == axis and f.operator == 'range'))
            if spec.start is not None or spec.end is not None:
                if axis is None:
                    raise ValueError('Reporting bounds require an explicit x column')
                shared += (Predicate(axis, 'range', (spec.start, spec.end)),)
        where, params = self._where(shared)
        history_where, history_params = self._where(history_filters)
        depth = self._population_depth
        name, history = f'__de_population_{depth}', f'__de_history_{depth}'
        old = self._report_source, self._history_source, self._population_key
        old_orders = self._band_orders
        self._band_orders = dict(old_orders)
        derived = name + '_columns'
        try:
            # Binding via a relation persists values as literals in the query-local view.
            self._connection.sql(f'SELECT * FROM prepared WHERE {where}', params=params).create_view(name, replace=True)
            sql = self._append_columns(f'SELECT * FROM {name}', self.dataset.post_filter_columns,
                                       self._upfront_columns, population=repr(shared))
            self._connection.sql(sql).create_view(derived, replace=True)
            self._connection.sql(f'SELECT * FROM prepared WHERE {history_where}', params=history_params).create_view(history, replace=True)
            self._report_source, self._history_source = derived, history
            self._population_key = repr(shared)
            self._population_depth += 1
            try:
                yield
            finally:
                self._population_depth -= 1
        finally:
            self._report_source, self._history_source, self._population_key = old
            self._band_orders = old_orders
            for view in (derived, history, name):
                self._connection.execute(f'DROP VIEW IF EXISTS {quote(view)}')

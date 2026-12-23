"""Evaluate additional metrics against compatible in-memory query results."""
from dataclasses import dataclass
import re

import duckdb
import polars as pl
from pyarrow import ArrowException
import sqlglot
from sqlglot import exp

from .models import CalendarWindow, DerivedMetric, Metric


ACTIVE = '__de_active'
GROUP_COUNT = '__de_reference_groups'


def input_name(name):
    return '__de_cached_input_' + name


@dataclass
class CachedQuery:
    frame: pl.DataFrame
    types: dict
    registry: dict
    group_count: int | None = None

    @classmethod
    def from_relation(cls, relation, registry):
        types = dict(zip(relation.columns, map(str, relation.types)))
        frame = relation.pl()
        count = None
        if GROUP_COUNT in types:
            count = frame[GROUP_COUNT][0] if frame.height else None
            frame = frame.drop(GROUP_COUNT)
            del types[GROUP_COUNT]
        return cls(frame, types, dict(registry), count)


class _Unavailable(Exception):
    """The cached results do not prove equivalent inputs for this query."""


# Arrow may represent HUGEINT as DECIMAL(38,0). Restore the DuckDB SQL
# type before evaluating formulas, including integer and decimal arithmetic.
_RESTORABLE = re.compile(
    r'(?:U?(?:TINYINT|SMALLINT|INTEGER|BIGINT)|HUGEINT|FLOAT|DOUBLE|BOOLEAN|DECIMAL\(\d+,\d+\))'
)


class _CachedCompiler:
    def __init__(self, engine, spec, candidates, dimensions):
        self.engine, self.spec = engine, spec
        self.candidates, self.dimensions = candidates, dimensions
        self.temporal = spec.grain != 'overall'
        self.inputs = {}
        self.fill_calendar = False

    def displayed(self, name):
        # An existing output can be carried across registries only when it is
        # a base metric with an unchanged definition. For calculations we
        # resolve derived graphs anew from their current definitions.
        metric = self.engine.metrics.get(name)
        for candidate, names in self.candidates:
            if name in names and (candidate.registry == self.engine.metrics or
                                  isinstance(metric, Metric) and not isinstance(metric, DerivedMetric)
                                  and metric == candidate.registry.get(name)):
                return candidate
        return None

    def base(self, name, metric):
        from .engine import _has_group_aggregate, quote

        if metric.exclude_group_by:
            raise _Unavailable
        if name not in self.inputs:
            # Plain row-level operands may have different cardinality when
            # queried on their own and alongside a grouped aggregate.
            if not _has_group_aggregate(sqlglot.parse_one(metric.formula, read="duckdb")):
                raise _Unavailable
            for candidate, names in self.candidates:
                if name not in names or candidate.registry.get(name) != metric:
                    continue
                column = input_name(name) if metric.null_value is not None else name
                sql_type = candidate.types.get(column, '')
                if _RESTORABLE.fullmatch(sql_type):
                    self.inputs[name] = (candidate.frame[column], sql_type)
                    break
            else:
                raise _Unavailable
        return f'grid.{quote(input_name(name))}'

    def value(self, name, window):
        from .engine import quote

        spec = self.spec
        # Explicit reporting bounds may have clipped input buckets or left
        # qualifying history outside the cached grid. Shared predicates
        # restrict the source population itself and are already in the key.
        if (spec.grain != 'daily' or spec.start is not None or spec.end is not None
                or self.engine.dataset.post_filter_columns or not isinstance(window, CalendarWindow)
                or window.grain != 'days' or window.periods != 7 or window.column not in (None, spec.x)):
            raise _Unavailable
        tree = self.engine._metric_ast(name, allow_exclusions=True)
        aggregates = tuple(tree.find_all(exp.AggFunc))
        if (not aggregates or tree.find(exp.Query, exp.Window, exp.Rand)
                or any(not isinstance(node, (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max))
                       for node in aggregates)):
            raise _Unavailable
        metric = self.engine.metrics[name]
        value = self.base(name, metric)
        if metric.null_value is not None:
            self.fill_calendar = True
            filled = f'coalesce({value}, {float(metric.null_value)!r})'
            if metric.fill == 'all':
                value = filled
            else:
                value = f'CASE WHEN grid.{ACTIVE} THEN {filled} ELSE {value} END'
        partition = 'PARTITION BY ' + ', '.join(map(quote, spec.group_by)) + ' ' if spec.group_by else ''
        return (f'AVG({value}) OVER ({partition}ORDER BY grid.{quote(spec.x)} '
                "RANGE BETWEEN INTERVAL '6 days' PRECEDING AND CURRENT ROW)")

    def expression(self, name):
        engine = self.engine
        metric = engine.metrics.get(name)
        rolling = engine._has_rolling(name)
        if not isinstance(metric, DerivedMetric) and not rolling:
            raise _Unavailable
        if rolling:
            if not self.temporal:
                raise _Unavailable
            expression = engine._ordered_metric(name, axis=self.spec.x, temporal=True,
                                                compiler=self, base_reference=self.base)
        else:
            def reference(name, metric):
                self.base(name, metric)
                return exp.column(input_name(name), table='grid', quoted=True)

            def derived_reference(name, metric):
                # A filled intermediate is a presentation value. Expand its
                # formula unless its cached value is already unmasked and raw.
                if metric.null_value is not None or (self.temporal and metric.fill != 'all'):
                    return None
                entry = self.displayed(name)
                if entry is None or not _RESTORABLE.fullmatch(entry.types.get(name, '')):
                    return None
                self.inputs[name] = (entry.frame[name], entry.types[name])
                return exp.column(input_name(name), table='grid', quoted=True)

            expression = engine._metric_ast(name, base_reference=reference,
                                            derived_reference=derived_reference).sql(dialect='duckdb')
        return engine._fill_metric(name, expression, temporal=self.temporal)

    def evaluate(self, anchor, expressions):
        from .engine import quote

        frame = anchor.frame.with_row_index('__de_row').select(
            '__de_row', *self.dimensions, *([ACTIVE] if self.temporal else []))
        frame = frame.with_columns(series.rename(input_name(name)) for name, (series, _) in self.inputs.items())
        source = '__de_cached_buckets'
        prefix = ''
        if self.fill_calendar:
            # Generate only days within a requested endpoint's lookback.
            # Real observations set each group's activity span.
            groups = tuple(map(quote, self.spec.group_by))
            keys = ''.join(f'{g}, ' for g in groups)
            match = ''.join(f'b.{g} IS NOT DISTINCT FROM p.{g} AND ' for g in groups)
            partition = 'PARTITION BY ' + ', '.join(f'p.{g}' for g in groups) if groups else ''
            axis = quote(self.spec.x)
            inputs = ''.join(f', b.{quote(input_name(n))}' for n in self.inputs)
            prefix = f"""WITH __de_inputs AS MATERIALIZED (SELECT * FROM {source}), __de_days AS (
                SELECT DISTINCT {keys}CAST({axis} AS TIMESTAMP) - i * INTERVAL '1 day' AS {axis}
                FROM __de_inputs CROSS JOIN range(7) t(i)
            ), __de_padded AS (
                SELECT p.*, coalesce(b.__de_row, -1::BIGINT) AS __de_row,
                    p.{axis} >= min(b.{axis}) OVER ({partition}) AS {ACTIVE}{inputs}
                FROM __de_days p LEFT JOIN __de_inputs b ON {match} p.{axis}=b.{axis}
            ) """
            source = '__de_padded'
        cast_inputs = ''.join(f', CAST({quote(input_name(n))} AS {kind}) AS {quote(input_name(n))}'
                              for n, (_, kind) in self.inputs.items())
        grid_columns = ', '.join(map(quote, [*self.dimensions, *([ACTIVE] if self.temporal else []), '__de_row']))
        outputs = ', '.join(f'{expr} AS {quote(name)}' for name, expr in expressions.items())
        sql = (f'{prefix}SELECT * EXCLUDE (__de_row) FROM (SELECT __de_row, {outputs} '
               f'FROM (SELECT {grid_columns}{cast_inputs} FROM {source}) grid) '
               'WHERE __de_row >= 0 ORDER BY __de_row')
        connection = self.engine._connection
        # Read cached Arrow buckets through DuckDB to preserve SQL types and
        # NULL handling in the formulas.
        connection.register('__de_cached_buckets', frame.to_arrow())
        try:
            return CachedQuery.from_relation(connection.sql(sql), self.engine.metrics)
        finally:
            connection.unregister('__de_cached_buckets')


def augment(engine, spec, shape, dimensions):
    """Try the bounded query cache before compiling a source query."""
    _, numeric_rolling = shape
    if numeric_rolling:
        return None
    if set(spec.metrics).intersection(dimensions) or len(set(dimensions)) != len(dimensions):
        return None
    temporal = spec.grain != 'overall'
    candidates = []
    identity = None
    for cached_key, entry in reversed(engine._cache.items()):
        if cached_key[:2] != ("query", shape):
            continue
        if temporal and ACTIVE not in entry.frame.columns:
            continue
        if identity is None:
            identity = entry.frame.select(dimensions)
        elif dimensions and not identity.equals(entry.frame.select(dimensions)):
            continue
        candidates.append((entry, cached_key[3]))
    if not candidates:
        return None

    compiler = _CachedCompiler(engine, spec, candidates, dimensions)
    carried, expressions, sidecars, types = {}, {}, {}, {}
    anchor = candidates[0][0]
    try:
        engine._set_scopes(spec.filters)
        for name in spec.metrics:
            entry = compiler.displayed(name)
            if entry is None:
                expressions[name] = compiler.expression(name)
            else:
                carried[name] = entry.frame[name]
                types[name] = entry.types[name]
                raw = input_name(name)
                if raw in entry.types:
                    sidecars[raw] = entry.frame[raw]
                    types[raw] = entry.types[raw]
        if expressions:
            calculated = compiler.evaluate(anchor, expressions)
            carried.update((name, calculated.frame[name]) for name in expressions)
            types.update(calculated.types)
    except (_Unavailable, duckdb.Error, ArrowException, pl.exceptions.PolarsError,
            sqlglot.errors.SqlglotError, ValueError):
        return None
    if temporal:
        sidecars[ACTIVE] = anchor.frame[ACTIVE]
        types[ACTIVE] = anchor.types[ACTIVE]
    frame = anchor.frame.select(dimensions)
    outputs = [carried[name] for name in spec.metrics] + list(sidecars.values())
    # A zero-dimension aggregate has a row but no identity columns.
    frame = frame.hstack(outputs) if dimensions else pl.DataFrame(outputs)
    return CachedQuery(frame, types, dict(engine.metrics), anchor.group_count)


def additive_input(tree):
    """Only a bare aggregate can be added across disjoint buckets."""
    if isinstance(tree, exp.Count):
        return not tree.expressions and (
            isinstance(tree.this, exp.Column) or isinstance(tree.this, exp.Star) and not any(tree.this.args.values()))
    return isinstance(tree, exp.Sum) and isinstance(tree.this, exp.Column)


# Substituting totals into an arbitrary scalar function could change the
# evaluation of volatile or context-dependent expressions. Opt in by node.
_PERIOD_NODES = {
    exp.Column, exp.Identifier, exp.Paren, exp.Literal, exp.Null, exp.Neg,
    exp.Add, exp.Sub, exp.Mul, exp.Div, exp.IntDiv, exp.Mod,
    exp.Nullif, exp.Coalesce, exp.Cast, exp.DataType, exp.DataTypeParam,
}


def _period_expressions(engine, spec, entry):
    """Build formulas against raw inputs from one matching daily frame."""
    from .engine import quote

    totals, outputs = {}, {}

    def operand(name, metric):
        if metric.scope is not None or metric.exclude_group_by:
            raise _Unavailable
        raw = input_name(name)
        if raw not in entry.types:
            if metric.null_value is not None or name in (spec.x, *spec.group_by):
                raise _Unavailable
            raw = name
        kind = entry.types.get(raw, '')
        if not _RESTORABLE.fullmatch(kind):
            raise _Unavailable
        tree = sqlglot.parse_one(metric.formula, read='duckdb')
        if not additive_input(tree):
            raise _Unavailable
        # Restore Arrow HUGEINTs and undo SUM's widening of BIGINT counts.
        value = f'SUM(CAST({quote(raw)} AS {kind}))'
        if isinstance(tree, exp.Count):
            value = f'coalesce({value}, 0)'
        alias = input_name(name)
        inputs[alias] = f'CAST({value} AS {kind}) AS {quote(alias)}'
        return exp.column(alias, quoted=True)

    for name in spec.metrics:
        inputs = {}
        try:
            tree = engine._metric_ast(name, unwindowed=True, base_reference=operand)
        except _Unavailable:
            continue
        if all(type(node) in _PERIOD_NODES for node in tree.walk()):
            totals.update(inputs)
            value = engine._fill_metric(name, tree.sql(dialect='duckdb'), unwindowed=True)
            outputs[name] = f'{value} AS {quote(name)}'
    return totals, outputs


def period_totals(engine, spec, dates=()):
    """Evaluate all populated intervals together, leaving missing metrics to source."""
    from .engine import quote
    from .models import time_bound_ns

    if (spec.grain != 'daily' or engine.dataset.post_filter_columns
            or any(f.scope is not None for f in spec.filters)):
        return {}
    shape = ('query', engine._query_shape(spec), engine._metric_registry_key())
    best = None
    for key, entry in reversed(engine._cache.items()):
        if key[:3] != shape:
            continue
        totals, outputs = _period_expressions(engine, spec, entry)
        if outputs and (best is None or len(outputs) > len(best[2])):
            best = entry, totals, outputs
            if len(outputs) == len(spec.metrics):
                break
    if best is None:
        return {}

    entry, totals, outputs = best
    frame = entry.frame
    groups = list(spec.group_by)
    segment = '__de_interval'
    if dates and frame.height:
        starts = pl.Series([time_bound_ns(d) for d in dates])
        buckets = frame[spec.x].cast(pl.Datetime('ns')).cast(pl.Int64)
        frame = frame.with_columns(starts.search_sorted(buckets, side='right').alias(segment))
        groups.insert(0, segment)
    keys = list(map(quote, groups))
    grouping = ' GROUP BY ' + ', '.join(keys) if keys else ''
    sql = (f'SELECT {", ".join(keys + list(outputs.values()))} FROM ('
           f'SELECT {", ".join(keys + list(totals.values()))} FROM __de_daily{grouping})')
    connection = engine._connection
    connection.register('__de_daily', frame.to_arrow())
    try:
        result = connection.sql(sql).pl()
    finally:
        connection.unregister('__de_daily')
    result = engine._order_bands(result, spec.group_by, source=entry.frame)
    if groups:
        result = result.sort(groups, nulls_last=True)
    if segment in groups:
        return {key[0]: part for key, part in result.partition_by(segment, as_dict=True, include_key=False).items()}
    return {i: result for i in range(len(dates) + 1)}

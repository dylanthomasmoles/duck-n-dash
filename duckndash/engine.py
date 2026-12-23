"""DuckDB analytical execution; no Streamlit state and no pandas."""
from collections import OrderedDict
from contextlib import nullcontext
from functools import lru_cache
from threading import RLock

import duckdb

from .models import BinSpec, Dataset, DerivedMetric, Metric, QuerySpec, RollingMetric, CalendarWindow, NumericWindow, DurationWindow, _NanosecondBound, reference_grain, time_bound_ns, validate_reference_boundaries, group_names, normalize_groups, validate_bin_axis
from dataclasses import replace
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from math import isfinite
from numbers import Integral
import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType
from .populations import PopulationStages, population_query, independent_query
from .cached_metrics import ACTIVE, GROUP_COUNT, CachedQuery, additive_input, augment, input_name, period_totals


_CALENDAR_UNITS = {'second': 'second', 'minute': 'minute', 'hourly': 'hour', 'daily': 'day',
                   'weekly': 'week', 'monthly': 'month', 'annually': 'year'}


# DuckDB accepts INT64_MIN as finite. INT64_MIN + 1 and INT64_MAX
# represent infinities and cannot be passed to make_timestamp_ns.
_TIMESTAMP_NS_MIN = -(2**63)
_TIMESTAMP_NS_MAX = 2**63 - 2


class _FrameDataset:
    """An owned, immutable snapshot used by result displays."""
    columns = ()
    post_filter_columns = ()
    preparation_sql = 'SELECT * FROM source'

    def __init__(self, frame):
        self.frame = frame.clone()

    def version(self):
        return id(self)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


@lru_cache(maxsize=1)
def _duckdb_aggregate_names():
    # Some DuckDB aggregates are parsed as anonymous functions by sqlglot.
    with duckdb.connect(config={"threads": 1}) as connection:
        rows = connection.sql("SELECT DISTINCT function_name FROM duckdb_functions() "
                              "WHERE function_type = 'aggregate'").fetchall()
    return frozenset(name.casefold() for name, in rows)


def _has_group_aggregate(tree):
    # Aggregates inside subqueries or window expressions do not reduce the
    # rows produced by the outer metric query.
    anonymous = set()
    for node in tree.walk(prune=lambda node: isinstance(node, (exp.Query, exp.Window))):
        if isinstance(node, exp.AggFunc):
            return True
        if isinstance(node, exp.Anonymous):
            anonymous.add(node.name.casefold())
    return bool(anonymous and anonymous.intersection(_duckdb_aggregate_names()))


def _time_sql(ns):
    # DuckDB temporal overloads can round TIMESTAMP_NS to microseconds. Floor
    # explicitly before calendar/date operations so the last ns stays in its bucket.
    return f'make_timestamp((({ns}) // 1000) - CASE WHEN ({ns}) % 1000 < 0 THEN 1 ELSE 0 END)'


def _binary_roc(engine, actual, predictions, weight, filters):
    import polars as pl
    from .models import ROCResult
    if any(f.scope is not None for f in filters):
        raise ValueError('ROC queries do not support scoped predicates')
    for column in (actual,) + predictions + ((weight,) if weight is not None else ()):
        engine._column(column)
        if not engine._numeric_column(column) and engine._columns[column] != 'BOOLEAN':
            raise ValueError(f'ROC input must be numeric/binary: {column}')
    where, params = engine._where(filters)
    weight_sql = f'CAST({quote(weight)} AS DOUBLE)' if weight is not None else '1.0::DOUBLE'
    frames, summaries, diagnostics = [], [], {}
    for prediction in predictions:
        inputs = f'''WITH inputs AS (SELECT CAST({quote(actual)} AS DOUBLE) AS actual,
            CAST({quote(prediction)} AS DOUBLE) AS score, {weight_sql} AS weight
            FROM {engine._report_source} WHERE {where})'''
        stats = engine._connection.sql(inputs + '''SELECT count(*) AS total_rows,
            count(*) FILTER (WHERE actual IS NOT NULL AND (NOT isfinite(actual) OR actual NOT IN (0,1))) AS invalid_actual,
            count(*) FILTER (WHERE score IS NOT NULL AND (NOT isfinite(score) OR score<0 OR score>1)) AS invalid_prediction,
            count(*) FILTER (WHERE weight IS NOT NULL AND (NOT isfinite(weight) OR weight<0)) AS invalid_weight,
            count(*) FILTER (WHERE actual IS NULL OR score IS NULL OR weight IS NULL) AS null_pair_rows,
            count(*) FILTER (WHERE actual IS NOT NULL AND score IS NOT NULL AND weight=0) AS zero_weight_rows,
            count(*) FILTER (WHERE actual IS NOT NULL AND score IS NOT NULL AND weight>0) AS eligible_rows,
            coalesce(sum(weight),0) AS total_known_weight,
            coalesce(sum(weight) FILTER (WHERE actual IS NULL OR score IS NULL OR weight=0),0) AS excluded_known_weight,
            count(*) FILTER (WHERE weight IS NULL) AS unknown_weight_rows,
            coalesce(sum(weight) FILTER (WHERE actual IS NOT NULL AND score IS NOT NULL AND weight>0),0) AS eligible_weight,
            coalesce(sum(weight) FILTER (WHERE actual=1 AND score IS NOT NULL AND weight>0),0) AS positive_weight,
            coalesce(sum(weight) FILTER (WHERE actual=0 AND score IS NOT NULL AND weight>0),0) AS negative_weight
            FROM inputs''', params=params).pl().row(0,named=True)
        for field, message in (('invalid_actual','finite binary 0/1 targets'),
                               ('invalid_prediction','finite probabilities in [0, 1]'),
                               ('invalid_weight','finite nonnegative weights')):
            if stats[field]:
                raise ValueError(f'ROC {prediction}: requires {message}; {stats[field]} invalid rows')
        stats['excluded_rows'] = stats['total_rows'] - stats['eligible_rows']
        from math import isfinite
        if not all(isfinite(stats[name]) for name in ('total_known_weight','eligible_weight','positive_weight','negative_weight')):
            raise ValueError(f'ROC {prediction}: weight totals overflow; use smaller finite weights')
        stats['reason'] = None
        area = None
        if stats['positive_weight'] == 0 or stats['negative_weight'] == 0:
            stats['reason'] = 'AUC undefined: eligible population must contain positive and negative weight.'
        else:
            sql = inputs + ''', eligible AS (
                SELECT * FROM inputs WHERE actual IS NOT NULL AND score IS NOT NULL AND weight>0),
                blocks AS (SELECT score,
                    sum(CASE WHEN actual=1 THEN weight ELSE 0 END) AS positive,
                    sum(CASE WHEN actual=0 THEN weight ELSE 0 END) AS negative
                    FROM eligible GROUP BY score),
                cumulative AS (SELECT score AS threshold,
                    sum(positive) OVER (ORDER BY score DESC ROWS UNBOUNDED PRECEDING) AS true_positive_weight,
                    sum(negative) OVER (ORDER BY score DESC ROWS UNBOUNDED PRECEDING) AS false_positive_weight,
                    sum(positive) OVER () AS total_positive, sum(negative) OVER () AS total_negative FROM blocks),
                curve AS (SELECT 'Infinity'::DOUBLE AS threshold,0.0 AS true_positive_weight,
                    0.0 AS false_positive_weight,0.0 AS tpr,0.0 AS fpr
                    UNION ALL SELECT threshold,true_positive_weight,false_positive_weight,
                        true_positive_weight/total_positive,false_positive_weight/total_negative FROM cumulative),
                trapezoids AS (SELECT *, lag(fpr) OVER (ORDER BY threshold DESC) AS previous_fpr,
                    lag(tpr) OVER (ORDER BY threshold DESC) AS previous_tpr FROM curve)
                SELECT *, sum((fpr-previous_fpr)*(tpr+previous_tpr)/2) OVER () AS auc
                FROM trapezoids ORDER BY threshold DESC'''
            frame = engine._connection.sql(sql,params=params).pl()
            area = frame['auc'][0]
            frames.append(frame.select('threshold','fpr','tpr','true_positive_weight','false_positive_weight')
                          .with_columns(pl.lit(prediction).alias('model')).select('model',pl.all().exclude('model')))
        summaries.append(dict(model=prediction,auc=area))
        diagnostics[prediction] = stats
    curves = pl.concat(frames) if frames else pl.DataFrame(schema={
        'model':pl.String,'threshold':pl.Float64,'fpr':pl.Float64,'tpr':pl.Float64,
        'true_positive_weight':pl.Float64,'false_positive_weight':pl.Float64})
    return ROCResult(curves,pl.DataFrame(summaries,schema={'model':pl.String,'auc':pl.Float64}),diagnostics)



class DuckDBEngine(PopulationStages):
    @classmethod
    def from_frame(cls, frame, metrics=(), **kwargs):
        """Query an owned Polars frame snapshot without temporary files."""
        return cls(_FrameDataset(frame), metrics, **kwargs)

    @population_query
    def bayesian_bootstrap(self, spec, filters=()):
        """Joint metric draws, with one weight per declared sampling unit."""
        from .bootstrap import bootstrap
        return bootstrap(self, spec, tuple(filters))

    def __init__(self, dataset: Dataset, metrics=(), *, cache_entries=64, threads=2,
                 memory_limit="512MB"):
        self.dataset = dataset
        self._lock = RLock()
        self.set_metrics(metrics)
        self.cache_entries = cache_entries
        if cache_entries < 1:
            raise ValueError("cache_entries must be positive")
        self._cache = OrderedDict()
        self._bin_metadata = OrderedDict()
        self._band_orders = {}
        self._active_bands = ()
        self._inline_parent = None
        self._connection = duckdb.connect(config={"threads": threads, "memory_limit": memory_limit})
        self._version = None
        self._scope_params = {}
        self._scoped_filters = ()
        self._report_source = 'prepared'
        self._history_source = None
        self._population_key = None
        self._population_depth = 0
        try:
            self._refresh()
        except Exception:
            self._connection.close()
            raise

    def set_metrics(self, metrics):
        """Replace definitions while retaining connection, metadata and cached results."""
        with self._lock:
            registry = self._normalise_metrics(metrics)
            if registry != getattr(self, "metrics", None):
                self._validate_metric_dependencies(registry)
                self.metrics = registry
                self._validated_metric_key = repr(registry)

    def _metric_registry_key(self):
        key = repr(self.metrics)
        if key != self._validated_metric_key:
            self._validate_metric_dependencies(self.metrics)
            self._validated_metric_key = key
        return key

    @staticmethod
    def _validate_metric_dependencies(registry):
        resolved = {}

        def visit(name, path=()):
            if name in resolved:
                return resolved[name]
            if name in path:
                raise ValueError(f"Cyclic metric dependencies: {' -> '.join((*path, name))}")
            if name not in registry:
                raise ValueError(f"Unknown metric: {name}")
            metric = registry[name]
            path = (*path, name)
            if isinstance(metric, DerivedMetric):
                tree = sqlglot.parse_one(metric.formula, read="duckdb")
                if tree.find(exp.AggFunc, exp.Query, exp.Window):
                    raise ValueError("Derived metrics must be scalar expressions of metric names")
                dependencies = tuple(tree.find_all(exp.Column))
                aggregates = []
                for dependency in dependencies:
                    if dependency.table:
                        raise ValueError("Derived metric references cannot be qualified")
                    aggregates.append(visit(dependency.name, path))
                if not any(aggregates):
                    raise ValueError(
                        f"DerivedMetric {name!r} must depend on an aggregate or rolling metric "
                        f"(dependency path: {' -> '.join(path)})"
                    )
                resolved[name] = True
            elif isinstance(metric, RollingMetric):
                source = metric.metric
                visit(source.name if isinstance(source, Metric) else source, path)
                resolved[name] = True
            else:
                tree = sqlglot.parse_one(metric.formula, read="duckdb")
                resolved[name] = _has_group_aggregate(tree)
            return resolved[name]

        for name, metric in registry.items():
            if isinstance(metric, (DerivedMetric, RollingMetric)):
                visit(name)

    @staticmethod
    def _normalise_metrics(metrics):
        metrics = tuple(metrics)
        if len({m.name for m in metrics}) != len(metrics):
            raise ValueError("Metric names must be unique")
        registry = {}
        def register(metric):
            existing = registry.get(metric.name)
            if existing is not None:
                if existing != metric:
                    raise ValueError(f"Conflicting metric definitions: {metric.name}")
                return
            registry[metric.name] = metric
            if isinstance(metric, RollingMetric) and isinstance(metric.metric, Metric):
                register(metric.metric)
        for metric in metrics:
            register(metric)
        for name, metric in list(registry.items()):
            if isinstance(metric, RollingMetric):
                source_name = metric.metric.name if isinstance(metric.metric, Metric) else metric.metric
                source = registry.get(source_name)
                if source is None:
                    raise ValueError(f"Unknown rolling source metric: {source_name}")
                if isinstance(source, RollingMetric):
                    raise ValueError("Rolling a rolling metric is not supported")
                window = metric.window
                description = (f"{window.periods}-{window.grain[:-1]} rolling" if isinstance(window, CalendarWindow)
                               else (f"{window.periods}-{window.unit[:-1]} rolling" if isinstance(window, DurationWindow) else f"{window.width:g}-unit rolling"))
                description += ' average'
                registry[name] = replace(metric, metric=source_name,
                    alias=metric.alias or f"{source.label} · {description}",
                    format=metric.format if metric.format is not None else source.format,
                    fill=metric.fill if metric.fill is not None else source.fill)
        return registry

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        with self._lock:
            self._connection.close()

    def _refresh(self):
        frame_backed = isinstance(self.dataset, _FrameDataset)
        manifest = self.dataset.version() if frame_backed else self.dataset._manifest()
        version = (manifest, repr(self.dataset))
        if version != self._version:
            self._bin_metadata.clear()
            self._band_orders.clear()
            if frame_backed:
                import polars as pl
                self._band_orders.update({name: tuple(dtype.categories.to_list()) for name, dtype in self.dataset.frame.schema.items()
                                          if isinstance(dtype, pl.Enum)})
                self._connection.from_arrow(self.dataset.frame.to_arrow()).create_view("source", replace=True)
            else:
                self._connection.read_parquet([p for p, _, _ in manifest], union_by_name=True).create_view("source", replace=True)
            sql = self.dataset.preparation_sql
            available = self._connection.sql(sql).columns
            sql = self._append_columns(sql, self.dataset.columns, available)
            self._connection.sql(sql).create_view("prepared", replace=True)
            self._upfront_columns = {r[0]: r[1] for r in self._connection.execute("DESCRIBE prepared").fetchall()}
            self._post_names = {c.name.lower() for c in self.dataset.post_filter_columns}
            post_sql = self._append_columns('SELECT * FROM prepared', self.dataset.post_filter_columns, self._upfront_columns, schema_only=True)
            self._columns = {r[0]: str(r[1]) for r in self._connection.sql(post_sql).description}
            if any(c.lower().startswith("__de_") for c in self._columns):
                raise ValueError("Source columns beginning __de_ are reserved")
            self._cache.clear()
            self._version = version

    def refresh(self):
        with self._lock:
            if not isinstance(self.dataset, _FrameDataset):
                self.dataset._invalidate_render_manifest()
            self._version = None
            self._refresh()

    def schema(self):
        with self._lock:
            self._refresh()
            return dict(self._columns)

    def _column(self, name):
        if name not in self._columns:
            raise ValueError(f"Unknown column: {name}")
        return quote(name)

    def _order_bands(self, frame, columns, *, source=None):
        """Carry ordering only for fields projected from known band columns.

        A mapping specifies output aliases and their actual source columns.
        A source frame supplies metadata when its population has already closed.
        """
        if source is None and not self._band_orders:
            return frame
        import polars as pl
        if not isinstance(columns, dict):
            columns = {name: name for name in columns}
        types = {}
        for output, origin in columns.items():
            if source is not None:
                dtype = source.schema[origin]
                if isinstance(dtype, pl.Enum):
                    types[output] = dtype
            elif origin in self._band_orders:
                types[output] = pl.Enum(self._band_orders[origin])
        return frame.cast(types) if types else frame

    def _cached(self, key, compute):
        with self._lock:
            if self._active_bands and key[0] != 'query':
                key += (self._active_bands,)
            self._refresh()
            if key not in self._cache:
                value = compute()
                self._cache[key] = value
                while len(self._cache) > self.cache_entries:
                    self._cache.popitem(last=False)
            else:
                value = self._cache[key]
                self._cache.move_to_end(key)
            return value.clone() if hasattr(value, "clone") else value

    def filter_options(self, column, kind="values"):
        def compute():
            self._check_filter_column(column)
            c = self._column(column)
            if kind == 'datetime_range':
                from datetime import datetime, timedelta
                self._time_column(column, timestamp=True)
                low, high = self._connection.sql(f'SELECT min(epoch_ns({c})), max(epoch_ns({c})) FROM prepared').fetchall()[0]
                if low is None:
                    return None, None
                origin = datetime(1970, 1, 1)
                return origin + timedelta(microseconds=low//1000), origin + timedelta(microseconds=(high+999)//1000)
            if kind == "range":
                return self._connection.sql(f"SELECT min({c}), max({c}) FROM prepared").fetchall()[0]
            values = tuple(r[0] for r in self._connection.execute(
                f"SELECT DISTINCT {c} FROM prepared WHERE {c} IS NOT NULL ORDER BY 1").fetchall())
            if column in self._band_orders:
                observed = set(values)
                return tuple(label for label in self._band_orders[column] if label in observed)
            return values
        return self._cached(("options", column, kind), compute)

    def _where(self, filters, *, native_time_axis=None):
        clauses, params = [], []
        no_match = False
        for f in filters:
            self._check_filter_column(f.column)
            if f.scope is not None:
                continue
            c = self._column(f.column)
            if f.value is None:
                continue
            if f.operator == "eq":
                clauses.append(f"{c} = ?")
                params.append(f.value)
            elif f.operator == "in":
                values = list(f.value)
                clauses.append(f"{c} IN ({', '.join('?' for _ in values)})" if values else "FALSE")
                params.extend(values)
            elif f.operator == "range":
                low, high = f.value
                temporal = self._columns[f.column].startswith(('DATE', 'TIMESTAMP'))
                if temporal:
                    self._time_column(f.column)
                native = (f.column == native_time_axis and low is not None and high is not None)
                if native:
                    left = max(time_bound_ns(low), _TIMESTAMP_NS_MIN)
                    right = min(time_bound_ns(high, upper=True), _TIMESTAMP_NS_MAX)
                    if left > right:
                        no_match = True
                    else:
                        clauses.extend((f"{c} >= make_timestamp_ns(?)", f"{c} <= make_timestamp_ns(?)"))
                        params.extend((left, right))
                        if left == _TIMESTAMP_NS_MIN:
                            # The negative-infinity sentinel sorts just above INT64_MIN.
                            clauses.append(f"isfinite({c})")
                    continue
                expression = f'epoch_ns(CAST({c} AS TIMESTAMP_NS))' if temporal else c
                if low is not None:
                    clauses.append(f"{expression} >= ?")
                    params.append(time_bound_ns(low) if temporal else low)
                if high is not None:
                    clauses.append(f"{expression} <= ?")
                    params.append(time_bound_ns(high, upper=True) if temporal else high)
            else:
                raise ValueError(f"Unsupported predicate: {f.operator}")
        return ("FALSE", []) if no_match else (" AND ".join(clauses) or "TRUE", params)

    def _set_scopes(self, filters):
        self._scoped_filters = tuple(f for f in filters if f.scope is not None)
        self._scope_params = {}
        known = {m.scope for m in self.metrics.values() if m.scope is not None}
        for f in self._scoped_filters:
            self._check_filter_column(f.column)
            self._column(f.column)
            if f.scope not in known:
                raise ValueError(f"Unknown metric scope: {f.scope}")

    def _bind(self, sql, params):
        # Tokenise rather than replace strings: a literal '?' is not a parameter.
        tokens = sqlglot.tokenize(sql, read="duckdb")
        placeholders = [t for t in tokens if t.token_type == TokenType.PLACEHOLDER]
        if len(placeholders) != len(params):
            raise ValueError("Unexpected positional parameters in author SQL")
        values = list(params)
        edits = [(t.start, t.end + 1, f"${i}") for i, t in enumerate(placeholders, 1)]
        indices = {}
        for previous, token in zip(tokens, tokens[1:]):
            if previous.token_type == TokenType.PARAMETER and token.text in self._scope_params:
                if token.text not in indices:
                    values.append(self._scope_params[token.text])
                    indices[token.text] = len(values)
                edits.append((previous.start, token.end + 1, f"${indices[token.text]}"))
        for start, end, replacement in sorted(edits, reverse=True):
            sql = sql[:start] + replacement + sql[end:]
        return sql, values

    def _metric_ast(self, name, stack=(), *, unwindowed=False, base_reference=None,
                    allow_exclusions=False, derived_reference=None):
        if name not in self.metrics:
            raise ValueError(f"Unknown metric: {name}")
        if name in stack:
            raise ValueError(f"Cyclic metric dependencies: {' -> '.join(stack + (name,))}")
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric):
            if unwindowed:
                return self._metric_ast(metric.metric, stack + (name,), unwindowed=True,
                                        base_reference=base_reference, allow_exclusions=allow_exclusions,
                                        derived_reference=derived_reference)
            raise ValueError("RollingMetric requires an ordered XY query, not overall/one-way aggregation")
        tree = sqlglot.parse_one(metric.formula, read="duckdb")
        if isinstance(metric, DerivedMetric):
            if derived_reference is not None:
                cached = derived_reference(name, metric)
                if cached is not None:
                    return cached
            if tree.find(exp.AggFunc) or tree.find(exp.Select) or tree.find(exp.Window):
                raise ValueError("Derived metrics must be scalar expressions of metric names")
            def dependency(node):
                if isinstance(node, exp.Column):
                    if node.table:
                        raise ValueError("Derived metric references cannot be qualified")
                    return exp.Paren(this=self._metric_ast(
                        node.name, stack + (name,), unwindowed=unwindowed,
                        base_reference=base_reference, allow_exclusions=allow_exclusions,
                        derived_reference=derived_reference))
                return node
            return tree.transform(dependency)
        if base_reference is not None:
            return base_reference(name, metric)
        if metric.exclude_group_by and not allow_exclusions:
            raise ValueError("exclude_group_by requires an overall or categorical grouped query")
        if metric.scope is not None:
            if not tree.find(exp.AggFunc) or tree.find(exp.Select) or tree.find(exp.Window):
                raise ValueError("Scoped metrics require aggregates without subqueries or windows")
        selected = tuple(replace(f, scope=None) for f in self._scoped_filters if f.scope == metric.scope)
        if selected:
            if tree.find(exp.Select) or tree.find(exp.Window):
                raise ValueError("Scoped metrics cannot contain subqueries or windows")
            condition, values = self._where(selected)
            tokens = [t for t in sqlglot.tokenize(condition, read="duckdb") if t.token_type == TokenType.PLACEHOLDER]
            for token, value in reversed(list(zip(tokens, values))):
                key = f"__de_scope_{len(self._scope_params)}"
                self._scope_params[key] = value
                condition = condition[:token.start] + f"${key}" + condition[token.end + 1:]
            predicate = sqlglot.parse_one(condition, read="duckdb")
            for aggregate in list(tree.find_all(exp.AggFunc)):
                if isinstance(aggregate.parent, exp.Filter):
                    existing = aggregate.parent.expression.this
                    aggregate.parent.set("expression", exp.Where(this=exp.and_(existing, predicate.copy())))
                else:
                    filtered = exp.Filter(this=aggregate.copy(), expression=exp.Where(this=predicate.copy()))
                    if aggregate is tree:
                        tree = filtered
                    else:
                        aggregate.replace(filtered)
        return tree

    def _metric(self, name, *, fill=False, unwindowed=False, allow_exclusions=False):
        expression = "(" + self._metric_ast(name, unwindowed=unwindowed,
                                          allow_exclusions=allow_exclusions).sql(dialect="duckdb") + ")"
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric) and unwindowed:
            metric = self.metrics[metric.metric]
        if fill and metric.null_value is not None:
            expression = f"coalesce({expression}, {float(metric.null_value)!r})"
        return expression

    def _grouped_select(self, prefix, source, dimensions, names, *, fill=True, unwindowed=False):
        """Aggregate dependencies by retained keys and evaluate formulas on the joined results."""
        if not any(getattr(metric, 'exclude_group_by', ()) for metric in self.metrics.values()):
            return None
        full_keys = tuple(key for keys in dimensions.values() for key in keys)
        grains = {full_keys: {}}
        references = {}
        has_exclusions = False

        def reference(name, metric):
            nonlocal has_exclusions
            if name not in references:
                has_exclusions |= bool(metric.exclude_group_by)
                keys = tuple(key for column, columns in dimensions.items()
                             if column not in metric.exclude_group_by for key in columns)
                aggregates = grains.setdefault(keys, {})
                alias = f'__de_value_{len(references)}'
                aggregates[name] = alias
                relation = f'__de_grain_{tuple(grains).index(keys)}'
                references[name] = exp.column(alias, table=relation)
            return references[name].copy()

        outputs = []
        for name in names:
            tree = self._metric_ast(name, base_reference=reference, unwindowed=unwindowed)
            value = tree.sql(dialect='duckdb')
            metric = self.metrics[name]
            if unwindowed and isinstance(metric, RollingMetric):
                metric = self.metrics[metric.metric]
            replacement = metric.null_value
            if fill and replacement is not None:
                value = f'coalesce(({value}), {float(replacement)!r})'
            outputs.append(f'{value} AS {quote(name)}')
        if not has_exclusions:
            return None

        anchor = '__de_grain_0'
        ctes, joins = [], []
        for index, (keys, aggregates) in enumerate(grains.items()):
            relation = f'__de_grain_{index}'
            values = [
                f'{self._metric_ast(name, allow_exclusions=True).sql(dialect="duckdb")} AS {alias}'
                for name, alias in aggregates.items()
            ]
            if not values:
                values.append('count(*) AS __de_anchor')
            group = f' GROUP BY {", ".join(keys)}' if keys else ''
            ctes.append(f'{relation} AS (SELECT {", ".join([*keys, *values])} FROM {source}{group})')
            if index:
                match = ' AND '.join(f'{anchor}.{key} IS NOT DISTINCT FROM {relation}.{key}'
                                     for key in keys) or 'TRUE'
                joins.append(f'LEFT JOIN {relation} ON {match}')
        selected = [f'{anchor}.{key}' for key in full_keys] + outputs
        return f'{prefix}, {", ".join(ctes)} SELECT {", ".join(selected)} FROM {anchor} {" ".join(joins)}'

    def _bind_condition(self, condition, values):
        tokens = [t for t in sqlglot.tokenize(condition, read="duckdb") if t.token_type == TokenType.PLACEHOLDER]
        for token, value in reversed(list(zip(tokens, values))):
            key = f"__de_scope_{len(self._scope_params)}"
            self._scope_params[key] = value
            condition = condition[:token.start] + f"${key}" + condition[token.end + 1:]
        return condition

    def _ordered_metric(self, name, *, axis, temporal, window=None, stack=(), cohort=(), intraday=False,
                        unwindowed=False, compiler=None, base_reference=None):
        if name not in self.metrics:
            raise ValueError(f"Unknown metric: {name}")
        if name in stack:
            raise ValueError(f"Cyclic metric dependencies: {' -> '.join(stack + (name,))}")
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric):
            if window is not None:
                raise ValueError("Rolling a rolling metric is not supported")
            expression = self._ordered_metric(metric.metric, axis=axis, temporal=temporal,
                                        window=None if unwindowed else metric.window, stack=stack + (name,), cohort=cohort,
                                        intraday=intraday, unwindowed=unwindowed, compiler=compiler,
                                        base_reference=base_reference)

            return expression
        if isinstance(metric, DerivedMetric):
            tree = sqlglot.parse_one(metric.formula, read="duckdb")
            if tree.find(exp.AggFunc) or tree.find(exp.Select) or tree.find(exp.Window):
                raise ValueError("Derived metrics must be scalar expressions of metric names")
            def dependency(node):
                if isinstance(node, exp.Column):
                    if node.table:
                        raise ValueError("Derived metric references cannot be qualified")
                    expression = self._ordered_metric(node.name, axis=axis, temporal=temporal,
                        window=window, stack=stack + (name,), cohort=cohort, intraday=intraday,
                        unwindowed=unwindowed, compiler=compiler, base_reference=base_reference)
                    return exp.Paren(this=sqlglot.parse_one(expression, read="duckdb"))
                return node
            return tree.transform(dependency).sql(dialect="duckdb")
        column = (window.column if window else None) or axis
        if window is not None:
            referenced = {c.name.lower() for c in self._metric_ast(name, allow_exclusions=True).find_all(exp.Column)}
            if referenced.intersection(self._post_names) or column.lower() in self._post_names:
                raise ValueError('Post-filter columns cannot be rolling inputs (including indirect metric dependencies)')
        c = self._column(column)
        if window is not None:
            if temporal:
                if not isinstance(window, (CalendarWindow, DurationWindow)):
                    raise ValueError('NumericWindow requires a numeric x axis')
                self._time_column(column, timestamp=isinstance(window, DurationWindow))
            elif not isinstance(window, NumericWindow):
                raise ValueError('CalendarWindow requires a time grain')
            elif not self._numeric_column(column):
                raise ValueError(f'Numeric windows require a numeric column: {column}')
            return compiler.value(name, window)
        if base_reference is not None:
            reference = base_reference(name, metric)
            if reference is not None:
                return reference
        match = ' AND '.join(f'r.{g} IS NOT DISTINCT FROM grid.{g}'
                             for g in compiler.groups_for(metric)) or 'TRUE'
        observed = f'epoch_ns(CAST(r.{c} AS TIMESTAMP_NS))' if temporal else f'r.{c}'
        condition = (f'{observed} BETWEEN grid.__de_low_ns AND grid.__de_endpoint_ns' if temporal
                     else f'{observed}=grid.__de_endpoint')
        expression = f'(SELECT {self._metric(name, allow_exclusions=True)} FROM raw r WHERE {match} AND {condition})'
        if temporal:
            observed_rows = f'EXISTS (SELECT 1 FROM raw r WHERE {match} AND {condition})'
            expression = f'CASE WHEN {observed_rows} THEN {expression} END'
        return expression

    def _numeric_column(self, name):
        self._column(name)
        return self._numeric_type(self._columns[name])

    @staticmethod
    def _numeric_type(dtype):
        return dtype.startswith(("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT",
            "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "UHUGEINT", "FLOAT", "DOUBLE", "DECIMAL"))

    def _has_rolling(self, name, stack=()):
        if name not in self.metrics:
            raise ValueError(f"Unknown metric: {name}")
        if name in stack:
            raise ValueError("Cyclic metric dependencies")
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric):
            return True
        if isinstance(metric, DerivedMetric):
            tree = sqlglot.parse_one(metric.formula, read="duckdb")
            return any(self._has_rolling(c.name, stack + (name,)) for c in tree.find_all(exp.Column))
        return False

    def _fill_metric(self, name, expression, *, temporal=False, unwindowed=False):
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric) and unwindowed:
            metric = self.metrics[metric.metric]
        replacement = None if isinstance(metric, RollingMetric) else metric.null_value
        if temporal and metric.fill == 'activity':
            # Empty COUNT and authored aggregate expressions can return non-null
            # values without observations. They do not establish source activity.
            if replacement is not None:
                expression = f'coalesce(({expression}), {float(replacement)!r})'
            return f'CASE WHEN grid.__de_active THEN ({expression}) END'
        return f"coalesce(({expression}), {float(replacement)!r})" if replacement is not None else expression

    def _compile_numeric(self, spec):
        if not spec.x or not self._numeric_column(spec.x):
            raise ValueError("Numeric rolling metrics require a numeric x column")
        if spec.start or spec.end:
            raise ValueError("Numeric reporting bounds should use a range Predicate on x")
        x = self._column(spec.x)
        groups = [self._column(c) for c in spec.group_by]
        if spec.x in spec.group_by:
            raise ValueError("x cannot also be a grouping column")
        bounds = tuple(f for f in spec.filters if f.scope is None and f.column == spec.x and f.operator == "range")
        other = tuple(f for f in spec.filters if f not in bounds)
        where, params = self._where(other)
        display, display_params = self._where(bounds)
        params += display_params
        dimensions = ", ".join(groups)
        from .rolling import RollingCompiler
        compiler = RollingCompiler(self, spec.x, groups, bounds, False)
        values = [f"{self._fill_metric(n, self._ordered_metric(n, axis=spec.x, temporal=False, cohort=bounds, compiler=compiler))} AS {quote(n)}" for n in spec.metrics]
        rolling_ctes = compiler.ctes()
        prefix = dimensions + ", " if groups else ""
        sql = f"""WITH raw AS (SELECT * FROM {self._report_source} WHERE {where}),
            grid AS (SELECT DISTINCT {prefix}{x} AS __de_endpoint FROM raw
                     WHERE {display} AND {x} IS NOT NULL)
            {',' + rolling_ctes if rolling_ctes else ''}
            SELECT __de_endpoint AS {x}, {prefix}{', '.join(values)} FROM grid
            ORDER BY {', '.join([x] + groups)}"""
        return sql, params

    def _compile(self, spec):
        self._set_scopes(spec.filters)
        if any(self._has_rolling(name) for name in spec.metrics):
            axes = spec.group_by + ((spec.x,) if spec.x else ())
            if any(column.lower() in self._post_names for column in axes):
                raise ValueError('Post-filter columns cannot define rolling inputs, axes or groups')
        if not spec.metrics:
            raise ValueError("At least one metric is required")
        if len(set(spec.group_by)) != len(spec.group_by):
            raise ValueError("Duplicate grouping columns")
        if len(set(spec.metrics)) != len(spec.metrics):
            raise ValueError("Duplicate metric names")
        x = spec.x
        if set(spec.metrics).intersection(spec.group_by + ((x,) if x else ())):
            raise ValueError("Metric output names must differ from x and grouping columns")
        where, params = self._where(spec.filters)
        groups = [self._column(c) for c in spec.group_by]
        if spec.grain == "overall":
            if any(self._has_rolling(n) for n in spec.metrics):
                return self._compile_numeric(spec)
            dimensions = ([self._column(spec.x)] if spec.x else []) + groups
            if len(set(dimensions)) != len(dimensions):
                raise ValueError("x cannot also be a grouping column")
            keys = ((x,) if x else ()) + spec.group_by
            mixed = self._grouped_select(
                f'WITH __de_input AS (SELECT * FROM {self._report_source} WHERE {where})',
                '__de_input', dict(zip(keys, ((column,) for column in dimensions))), spec.metrics)
            if mixed is not None:
                order = f' ORDER BY {", ".join(dimensions)}' if dimensions else ''
                return mixed + order, params
            outputs = []
            for name in spec.metrics:
                metric = self.metrics[name]
                raw = self._metric(name)
                outputs.append(f'{self._fill_metric(name, raw)} AS {quote(name)}')
                if metric.null_value is not None and not isinstance(metric, DerivedMetric):
                    outputs.append(f'{raw} AS {quote(input_name(name))}')
            sql = f"SELECT {', '.join(dimensions + outputs)} FROM {self._report_source} WHERE {where}"
            if dimensions:
                sql += f" GROUP BY {', '.join(dimensions)} ORDER BY {', '.join(dimensions)}"
            return sql, params

        return self._compile_time(spec, cache_inputs=True)

    def _time_column(self, name, *, timestamp=False):
        self._column(name)
        kind = self._columns[name]
        if 'TIME ZONE' in kind or not kind.startswith(('TIMESTAMP',) if timestamp else ('DATE', 'TIMESTAMP')):
            raise ValueError('Time queries require a timezone-free ' + ('timestamp' if timestamp else 'date/timestamp') + f' column: {name}')

    def _time_reporting(self, spec):
        axis = spec.x
        if not isinstance(axis, str) or not axis.strip():
            raise ValueError('Temporal operations require an explicit x column')
        self._time_column(axis, timestamp=spec.grain in ('second', 'minute', 'hourly'))
        low = time_bound_ns(spec.start) if spec.start is not None else None
        high = time_bound_ns(spec.end, upper=True) if spec.end is not None else None
        for f in spec.filters:
            if f.scope is None and f.column == axis and f.operator == 'range' and f.value is not None:
                left, right = f.value
                if left is not None:
                    left = time_bound_ns(left)
                    low = max(low, left) if low is not None else left
                if right is not None:
                    right = time_bound_ns(right, upper=True)
                    high = min(high, right) if high is not None else right
        return axis, low, high

    def _effective_time_bounds(self, spec):
        axis, low, high = self._time_reporting(spec)
        if low is not None and high is not None:
            self._where(spec.filters)
            return low, high

        def compute():
            where, params = self._where(spec.filters)
            t = self._column(axis)
            high_default = f'max(epoch_ns(CAST({t} AS TIMESTAMP_NS)))'
            if self._columns[axis] == 'DATE':
                high_default += ' + 86400000000000 - 1'
            source = self._report_source if axis.lower() in self._post_names else 'prepared'
            sql = f'SELECT min(epoch_ns(CAST({t} AS TIMESTAMP_NS))), {high_default} FROM {source} WHERE {where}'
            left, right = self._connection.sql(sql, params=params).fetchall()[0]
            return low if low is not None else left, high if high is not None else right
        return self._cached(('time_bounds', axis, repr(spec.filters), low, high,
                             self._population_key if axis.lower() in self._post_names else None), compute)

    @population_query
    def time_series_bounds(self, spec):
        """Inclusive nanosecond reporting bounds for presentation and references."""
        with self._lock:
            self._refresh()
            return self._effective_time_bounds(spec)

    @staticmethod
    def _calendar_aggregates(unit, grains):
        bucket = f"CAST(date_trunc('{unit}', {_time_sql('r.__de_ns')}) AS TIMESTAMP_NS)"
        ctes = [f'''__de_reporting_rows AS (
            SELECT r.* FROM raw r CROSS JOIN bounds b WHERE r.__de_ns BETWEEN b.lo AND b.hi
        )''']
        joins = []
        for groups, (relation, aggregates) in grains.items():
            keys = [f'{bucket} AS __de_bucket', *(f'r.{g}' for g in groups)]
            values = [f'{expression} AS {alias}' for alias, expression in aggregates.items()]
            positions = ', '.join(str(position) for position in range(1, len(keys) + 1))
            ctes.append(f'{relation} AS (SELECT {", ".join(keys + values)} '
                        f'FROM __de_reporting_rows r GROUP BY {positions})')
            match = [f'{relation}.__de_bucket = grid.__de_period']
            match.extend(f'{relation}.{g} IS NOT DISTINCT FROM grid.{g}' for g in groups)
            joins.append(f'LEFT JOIN {relation} ON {" AND ".join(match)}')
        return ctes, joins

    def _compile_time(self, spec, *, unwindowed=False, cache_inputs=False):
        axis, low, high = self._time_reporting(spec)
        if axis in spec.group_by:
            raise ValueError('Time column cannot also be a grouping column')
        unit = _CALENDAR_UNITS[spec.grain]
        # Compare the physical nanosecond axis directly to enable Parquet
        # pruning. Leave scoped predicates and staged populations unchanged.
        native_axis = (axis if self._columns[axis] == 'TIMESTAMP_NS'
                       and not isinstance(self.dataset, _FrameDataset)
                       and not self.dataset.post_filter_columns and not unwindowed else None)
        where, params = self._where(spec.filters, native_time_axis=native_axis)
        low_sql = 'min(__de_ns)'
        high_sql = 'max(__de_ns)' + (' + 86400000000000 - 1' if self._columns[axis] == 'DATE' else '')
        if low is not None:
            low_sql = 'CAST(? AS BIGINT)'
            params.append(low)
        if high is not None:
            high_sql = 'CAST(? AS BIGINT)'
            params.append(high)
        groups = [self._column(c) for c in spec.group_by]
        dimensions = ', '.join(groups)
        prefix = dimensions + ', ' if groups else ''
        # Post-filter calculations use reporting rows, but source/upfront group
        # identities must survive when only their rolling history is in range.
        dimension_source = (self._history_source if self._history_source and
                            all(g in self._upfront_columns for g in spec.group_by) else 'raw')
        dimension_cte = f', dimensions AS (SELECT DISTINCT {dimensions} FROM {dimension_source})' if groups else ''
        from .rolling import RollingCompiler
        compiler = RollingCompiler(self, axis, groups, (), True, unit=unit)
        grains, references = {}, {}
        raw_inputs = {}

        def base_reference(name, metric):
            if name not in references:
                tree = self._metric_ast(name, allow_exclusions=True)
                # Keep scalar subqueries for authored expressions that need
                # the original binding context.
                if not tree.find(exp.AggFunc) or tree.find(exp.Query, exp.Window):
                    references[name] = None
                else:
                    keys = compiler.groups_for(metric)
                    relation, aggregates = grains.setdefault(keys, (f'__de_calendar_{len(grains)}', {}))
                    alias = f'__de_value_{len(aggregates)}'
                    aggregates[alias] = tree.sql(dialect='duckdb')
                    references[name] = f'{relation}.{alias}'
                    if cache_inputs and not metric.exclude_group_by:
                        # An unfilled, visible aggregate is already a raw input.
                        if name in spec.metrics:
                            retain = metric.null_value is not None
                        else:
                            retain = (spec.grain == 'daily' and not self.dataset.post_filter_columns
                                      and metric.scope is None and additive_input(tree))
                        if retain:
                            raw_inputs[name] = references[name]
            return references[name]

        outputs = []
        for name in spec.metrics:
            expression = self._ordered_metric(name, axis=axis, temporal=True,
                intraday=spec.grain in ('second', 'minute', 'hourly'), unwindowed=unwindowed,
                compiler=compiler, base_reference=base_reference)
            outputs.append(f'{self._fill_metric(name, expression, temporal=True, unwindowed=unwindowed)} AS {quote(name)}')
        ctes, joins = self._calendar_aggregates(unit, grains)
        axis_type = 'DATE' if self._columns[axis] == 'DATE' else 'TIMESTAMP_NS'
        selected = [f'CAST(grid.__de_period AS {axis_type}) AS {quote(axis)}', *(f'grid.{g}' for g in groups), *outputs]
        if cache_inputs:
            selected.append(f'grid.{ACTIVE}')
            if groups:
                selected.append(f'(SELECT count(*) FROM dimensions) AS {GROUP_COUNT}')
            selected.extend(f'{raw} AS {quote(input_name(name))}' for name, raw in raw_inputs.items())

        # An impossible native source predicate has no reporting grid. Skip
        # evaluating its unused bounds, which may fall outside BIGINT.
        having = '> 0' if native_axis is not None and where == 'FALSE' else '>= 0'
        ctes.insert(0, f'bounds AS (SELECT {low_sql} AS lo, {high_sql} AS hi FROM raw HAVING count(*) {having})')
        if dimension_cte and (unwindowed or cache_inputs):
            ctes.insert(2, dimension_cte[2:])
        if unwindowed:
            # Legacy reference means include the filled slots of the reporting
            # calendar. Only source-backed reference calculation needs this grid.
            activity_match = ' AND '.join(f'a.{g} IS NOT DISTINCT FROM d.{g}' for g in groups) or 'TRUE'
            ctes.extend((f"""activity AS (
                SELECT {prefix}min(date_trunc('{unit}', {_time_sql('r.__de_ns')})) AS __de_first_bucket,
                    max(date_trunc('{unit}', {_time_sql('r.__de_ns')})) AS __de_last_bucket
                FROM __de_reporting_rows r {'GROUP BY ' + dimensions if groups else ''}
            )""", f"""periods AS (
                SELECT CAST(p AS TIMESTAMP_NS) AS __de_period, lo, hi FROM bounds,
                LATERAL generate_series(date_trunc('{unit}', {_time_sql('lo')}),
                    date_trunc('{unit}', {_time_sql('hi')}), INTERVAL '1 {unit}') s(p) WHERE lo <= hi
            )""", f"""grid AS (
                SELECT {''.join(f'd.{g}, ' for g in groups)}__de_period,
                    coalesce(__de_period BETWEEN a.__de_first_bucket AND a.__de_last_bucket, FALSE) AS __de_active,
                    greatest(epoch_ns(__de_period), lo) AS __de_low_ns,
                    least(epoch_ns(CAST(__de_period + INTERVAL '1 {unit}' AS TIMESTAMP_NS))-1, hi) AS __de_endpoint_ns
                FROM periods {'CROSS JOIN dimensions d' if groups else ''}
                LEFT JOIN activity a ON {activity_match}
            )"""))
        else:
            grouped = grains.get(tuple(groups))
            if grouped:
                observed = f'SELECT {prefix}__de_bucket AS __de_period FROM {grouped[0]}'
            else:
                observed = (f"SELECT DISTINCT {prefix}CAST(date_trunc('{unit}', {_time_sql('__de_ns')}) "
                            "AS TIMESTAMP_NS) AS __de_period FROM __de_reporting_rows")
            ctes.append(f"""grid AS (
                SELECT observed.*, TRUE AS __de_active,
                    greatest(epoch_ns(__de_period), bounds.lo) AS __de_low_ns,
                    least(epoch_ns(CAST(__de_period + INTERVAL '1 {unit}' AS TIMESTAMP_NS))-1, bounds.hi) AS __de_endpoint_ns
                FROM ({observed}) observed CROSS JOIN bounds
            )""")
        if rolling_ctes := compiler.ctes():
            ctes.append(rolling_ctes)
        sql = f"""WITH raw AS (SELECT *, epoch_ns(CAST({quote(axis)} AS TIMESTAMP_NS)) AS __de_ns
            FROM {self._report_source} WHERE {where}),
            {', '.join(ctes)}
            SELECT {', '.join(selected)} FROM grid {' '.join(joins)}
            ORDER BY {', '.join(['grid.__de_period', *(f'grid.{g}' for g in groups)])}"""
        return sql, params

    @population_query
    def time_series_averages(self, spec, modes='period'):
        """Mean source-period or overall reporting-population references per group."""
        from .models import reference_modes
        from functools import reduce
        selected = reference_modes(modes, spec.metrics, self.metrics)
        if not selected:
            import polars as pl
            return (self._order_bands(self._connection.sql(f'SELECT {", ".join(self._column(g) for g in spec.group_by)} '
                    f'FROM {self._report_source} WHERE FALSE').pl(), spec.group_by) if spec.group_by else pl.DataFrame())
        if self.dataset.post_filter_columns and any(self._has_rolling(n) for n in selected):
            self._compile(replace(spec, metrics=tuple(selected)))  # Preserve rolling-input restrictions.
        frames = []
        for mode in ('period', 'mean'):
            names = tuple(n for n in selected if selected[n] == mode)
            if names:
                subset = replace(spec, metrics=names)
                frames.append(self._overall_references(subset) if mode == 'period' else self._mean_references(subset))
        if spec.group_by:
            frame = reduce(lambda a,b: a.join(b, on=list(spec.group_by), how='full', coalesce=True, nulls_equal=True), frames)
            frame = frame.sort(list(spec.group_by), nulls_last=True)
        else:
            frame = reduce(lambda a,b: a.hstack(b), frames)
        return frame.select(list(spec.group_by) + list(selected))

    def _cached_reference_periods(self, spec):
        """Match finished, unwindowed values to references with the same query shape."""
        columns = {}
        groups = set(spec.group_by)
        check_exclusions = groups and any(groups.intersection(getattr(m, 'exclude_group_by', ()))
                                          for m in self.metrics.values())
        for name in spec.metrics:
            metric = self.metrics[name]
            source = metric.metric if isinstance(metric, RollingMetric) else name
            if self._has_rolling(source):
                continue
            if check_exclusions:
                excluded = set()

                def base(_, definition):
                    excluded.update(definition.exclude_group_by)
                    return exp.Null()

                self._metric_ast(source, base_reference=base)
                # A missing display group can still have non-null values
                # in its retained-grain population on that day.
                if groups.intersection(excluded):
                    continue
            columns[name] = source
        shape = ("query", self._query_shape(spec), self._metric_registry_key())
        dimensions = (spec.x, *spec.group_by)
        anchor = None
        inputs = {}
        compatible = []
        for key, entry in reversed(self._cache.items()):
            if key[:3] != shape:
                continue
            available = [name for name, source in columns.items() if name not in inputs and source in key[3]]
            if not entry.frame.height:
                continue
            keys = entry.frame.select(dimensions)
            if spec.group_by and keys.select(spec.group_by).unique().height != entry.group_count:
                continue
            if anchor is not None and not anchor.equals(keys):
                continue
            anchor = keys
            inputs.update((name, entry.frame[columns[name]].alias(name)) for name in available)
            compatible.append((key[3], entry))
        periods = anchor.hstack(list(inputs.values())) if inputs else None
        return periods, tuple(inputs), compatible

    def _reference_aggregate_types(self, compatible):
        aggregate_types = {}
        for names, entry in compatible:
            for name in names:
                metric = self.metrics[name]
                if isinstance(metric, (DerivedMetric, RollingMetric)):
                    continue
                column = input_name(name) if metric.null_value is not None else name
                if column in entry.types:
                    aggregate_types.setdefault(name, entry.types[column])
        return aggregate_types

    def _reference_gaps(self, spec, periods):
        """Check group activity spans and the full reporting calendar separately."""
        import polars as pl

        unit = _CALENDAR_UNITS[spec.grain]

        def ordinal(axis):
            if unit == 'year':
                return axis.dt.year()
            if unit == 'month':
                return axis.dt.year() * 12 + axis.dt.month()
            day_ns = 86_400_000_000_000
            ns = axis.cast(pl.Datetime('ns')).cast(pl.Int64)
            if unit == 'week':
                return (ns + 3 * day_ns) // (7 * day_ns)  # Monday-based weeks.
            return ns // {'day': day_ns, 'hour': day_ns // 24, 'minute': 60_000_000_000,
                          'second': 1_000_000_000}[unit]

        buckets = periods.select(*spec.group_by, ordinal(pl.col(spec.x)).alias('__de_slot'))
        slot = pl.col('__de_slot')
        stats = (slot.min().alias('__de_first'), slot.max().alias('__de_last'), pl.len().alias('__de_count'))
        spans = buckets.group_by(spec.group_by).agg(*stats) if spec.group_by else buckets.select(*stats)
        interior = spans.select((pl.col('__de_last') - pl.col('__de_first') + 1 != pl.col('__de_count')).any()).item()
        if interior:
            return True, True
        _, low, high = self._time_reporting(spec)
        first = spans['__de_first'].min() if low is None else ordinal(pl.Series([low], dtype=pl.Datetime('ns')))[0]
        last = spans['__de_last'].max() if high is None else ordinal(pl.Series([high], dtype=pl.Datetime('ns')))[0]
        full = spans.select((pl.col('__de_count') != last - first + 1).any()).item()
        return False, full

    def _empty_reference_value(self, name, aggregate_types):
        """Value at a generated reporting slot with no source rows."""
        from math import isfinite
        metric = self.metrics[name]
        source = metric.metric if isinstance(metric, RollingMetric) else name
        metric = self.metrics[source]
        if isinstance(metric, DerivedMetric):
            def typed_null(dependency, _):
                # Cached display replacements may promote the original aggregate
                # type. Use the raw type so DuckDB binds the same operators.
                kind = aggregate_types[dependency]
                return exp.Var(this=f'CAST(NULL AS {kind})')

            expression = self._metric_ast(source, base_reference=typed_null).sql(dialect='duckdb')
            if metric.null_value is not None:
                expression = f'coalesce(({expression}), {float(metric.null_value)!r})'
            value = self._connection.sql(f'SELECT {expression}').fetchall()[0][0]
        else:
            value = metric.null_value
        if value is None:
            return None
        value = float(value)
        if not isfinite(value):
            raise ValueError('Nonfinite empty bucket requires source-backed reference')
        return value, metric.fill == 'all'

    def _period_averages(self, spec, source, params=(), *, empty=None):
        groups = [quote(g) for g in spec.group_by]
        values = []
        if empty:
            unit = _CALENDAR_UNITS[spec.grain]
            axis = quote(spec.x)
            _, low, high = self._time_reporting(spec)
            dates = [f"{op}({axis}) OVER ()" if bound is None else f"date_trunc('{unit}', {_time_sql(str(bound))})"
                     for bound, op in ((low, 'min'), (high, 'max'))]
            source = f"(SELECT *, date_diff('{unit}', {dates[0]}, {dates[1]}) + 1 AS __de_slots FROM {source}) periods"
        for name in spec.metrics:
            column = quote(name)
            expression = f'AVG({column})'
            if empty and name in empty:
                replacement, full = empty[name]
                slots = ('max(__de_slots)' if full else
                         f"date_diff('{unit}', min({axis}), max({axis})) + 1")
                missing = f'(({slots}) - count(*))'
                expression = (f'CASE WHEN {missing} > 0 THEN '
                              f'(coalesce(sum(CAST({column} AS DOUBLE)), 0) + {replacement!r} * {missing}) '
                              f'/ (count({column}) + {missing}) ELSE {expression} END')
            values.append(f'{expression} AS {column}')
        sql = f'SELECT {", ".join(groups + values)} FROM {source}'
        if groups:
            sql += ' GROUP BY ' + ', '.join(groups) + ' ORDER BY ' + ', '.join(groups)
        return self._order_bands(self._connection.sql(sql, params=params).pl(), spec.group_by)

    def _mean_references(self, spec, *, cached_spec=None, segment=None):
        if spec.grain == 'overall':
            raise ValueError('Mean references require a temporal display grain')
        # A per-week rolling mean must be compared with weekly source volumes,
        # even when the author samples its curve at daily/monthly endpoints.
        grains = {}
        for name in spec.metrics:
            grain = reference_grain(self.metrics[name], spec.grain)
            grains.setdefault(grain, []).append(name)
        if len(grains) > 1 or next(iter(grains)) != spec.grain:
            from functools import reduce
            frames = [self._mean_references(replace(spec, grain=grain, metrics=tuple(names)),
                                             cached_spec=replace(cached_spec, grain=grain) if cached_spec else None,
                                             segment=segment)
                      for grain, names in grains.items()]
            if spec.group_by:
                frame = reduce(lambda a,b: a.join(b,on=list(spec.group_by),how='full',coalesce=True,nulls_equal=True),frames)
            else:
                frame = reduce(lambda a,b: a.hstack(b),frames)
            return frame.select(list(spec.group_by)+list(spec.metrics))
        key = ('time_means', repr(spec), self._metric_registry_key(), self._population_key)
        if segment is not None:
            key += (segment, repr(cached_spec))

        def compute():
            lookup = replace(cached_spec, metrics=spec.metrics) if cached_spec else spec
            periods, candidates, compatible = self._cached_reference_periods(lookup)
            absent_groups = None
            if candidates and segment:
                import polars as pl
                groups = list(spec.group_by)
                population_groups = periods.select(groups).unique() if groups else None
                axis = pl.col(spec.x).cast(pl.Datetime('ns')).cast(pl.Int64)
                start, stop = segment
                if start is not None:
                    periods = periods.filter(axis >= start)
                if stop is not None:
                    periods = periods.filter(axis < stop)
                if periods.is_empty():
                    candidates = ()
                elif groups:
                    absent_groups = population_groups.join(periods.select(groups).unique(), on=groups,
                                                            how='anti', nulls_equal=True)
                    if absent_groups.is_empty():
                        absent_groups = None
            reused = []
            empty = {}
            activity_gaps, full_gaps = self._reference_gaps(spec, periods) if candidates else (False, False)
            full_gaps = full_gaps or absent_groups is not None
            aggregate_types = None
            for name in candidates:
                metric = self.metrics[name]
                source = self.metrics[metric.metric] if isinstance(metric, RollingMetric) else metric
                if not (full_gaps if source.fill == 'all' else activity_gaps):
                    reused.append(name)
                    continue
                if isinstance(source, DerivedMetric) and aggregate_types is None:
                    aggregate_types = self._reference_aggregate_types(compatible)
                try:
                    value = self._empty_reference_value(name, aggregate_types)
                except (KeyError, duckdb.Error, TypeError, ValueError, OverflowError):
                    continue
                reused.append(name)
                if value is not None:
                    empty[name] = value
            reused = tuple(reused)
            frames = []
            if reused:
                relation = '__de_reference_periods'
                self._connection.register(relation, periods.select(spec.x, *spec.group_by, *reused).to_arrow())
                try:
                    averages = self._period_averages(replace(spec, metrics=reused), relation, empty=empty)
                    if absent_groups is not None:
                        # The source calendar includes groups whose observations
                        # are all outside this interval. Their activity-filled
                        # slots contribute NULL; full fills contribute a constant.
                        absent = absent_groups.with_columns(
                            pl.lit(empty[name][0] if name in empty and empty[name][1] else None)
                            .cast(averages.schema[name]).alias(name) for name in reused)
                        averages = averages.vstack(absent.select(averages.columns))
                    frames.append(averages)
                except (duckdb.Error, TypeError, ValueError, OverflowError):
                    reused = ()
                finally:
                    self._connection.unregister(relation)
            missing = tuple(name for name in spec.metrics if name not in reused)
            if missing:
                self._set_scopes(spec.filters)
                subset = replace(spec, metrics=missing)
                sql, params = self._compile_time(subset, unwindowed=True)
                sql, params = self._bind(sql, params)
                frames.append(self._period_averages(subset, f'({sql}) AS __de_period_values', params))
            return self._merge_references(spec, frames)

        return self._cached(key, compute)

    @staticmethod
    def _merge_references(spec, frames):
        from functools import reduce
        groups = list(spec.group_by)
        if groups:
            frame = reduce(lambda a, b: a.join(b, on=groups, how='full', coalesce=True, nulls_equal=True), frames)
            frame = frame.sort(groups, nulls_last=True)
        else:
            frame = reduce(lambda a, b: a.hstack(b), frames)
        return frame.select(groups + list(spec.metrics))

    def _post_filter_band_groups(self, spec):
        """A segmented reference must share the primary band's population."""
        if not self.dataset.post_filter_columns:
            return False
        named = {column.name for column in self.dataset.columns + self.dataset.post_filter_columns
                 if isinstance(column.expression, BinSpec)}
        has_band = bool(spec._bands or named.intersection(spec.group_by))
        post_group = (any(group.lower() in self._post_names for group in spec.group_by)
                      or any(band.column.lower() in self._post_names for band in spec._bands))
        return has_band and post_group

    @independent_query
    def time_series_reference_periods(self, spec, *, modes, boundaries):
        """Resolve opted-in references over half-open, grain-aligned intervals."""
        import polars as pl
        from .models import reference_modes

        with self._lock:
            self._refresh()
            spec = self._canonical_query(spec)
        selected = reference_modes(modes, spec.metrics, self.metrics)
        dates = tuple(boundary for boundary, _ in boundaries)
        validate_reference_boundaries(dates, spec.grain)
        for name, mode in selected.items():
            if mode == 'mean':
                validate_reference_boundaries(dates, reference_grain(self.metrics[name], spec.grain))
        starts = (None, *dates)
        stops = (*dates, None)
        labels = (None, *(label for _, label in boundaries))
        segments = []
        with self._lock:
            self._refresh()
            _, low, high = self._time_reporting(spec)
            shape = ("query", self._query_shape(spec), self._metric_registry_key())
            # With no explicit bound, the observed primary buckets establish
            # whether a boundary falls before or after the reporting interval.
            primary = next((entry.frame for key, entry in reversed(self._cache.items())
                            if key[:3] == shape and entry.frame.height), None)
            observed = primary[spec.x].cast(pl.Datetime('ns')).cast(pl.Int64) if primary is not None else None
            first = observed.min() if observed is not None else None
            last = observed.max() if observed is not None else None
            primary_population = not self.dataset.post_filter_columns or self._post_filter_band_groups(spec)
            population = self._population(spec.filters, spec) if primary_population else nullcontext()
            with population:
                @lru_cache(maxsize=1)
                def daily_totals():
                    names = tuple(n for n in selected if selected[n] == 'period')
                    return period_totals(self, replace(spec, metrics=names), dates)

                for index, (start, stop, label) in enumerate(zip(starts, stops, labels)):
                    start_ns = time_bound_ns(start) if start is not None else None
                    stop_ns = time_bound_ns(stop) if stop is not None else None
                    if ((start_ns is not None and high is not None and start_ns > high)
                            or (stop_ns is not None and low is not None and stop_ns <= low)):
                        continue
                    if ((high is None and last is not None and start_ns is not None and start_ns > last)
                            or (low is None and first is not None and stop_ns is not None and stop_ns <= first)):
                        continue
                    if observed is not None:
                        within = observed
                        if start_ns is not None:
                            within = within.filter(within >= start_ns)
                        if stop_ns is not None:
                            within = within.filter(within < stop_ns)
                        if not len(within):
                            continue
                    start_bound = spec.start
                    if start_ns is not None and (low is None or start_ns > low):
                        if low is not None or first is None or start_ns > first:
                            start_bound = _NanosecondBound(start_ns)
                    end_bound = spec.end
                    if stop_ns is not None and (high is None or stop_ns - 1 < high):
                        if high is not None or last is None or stop_ns <= last:
                            end_bound = _NanosecondBound(stop_ns - 1)
                    bounded = replace(spec, start=start_bound, end=end_bound)
                    frames = []
                    for mode in ('mean', 'period'):
                        names = tuple(name for name, choice in selected.items() if choice == mode)
                        if not names:
                            continue
                        subset = replace(bounded, metrics=names)
                        if mode == 'mean' and self.dataset.post_filter_columns and not primary_population:
                            frames.append(self.time_series_averages(subset, modes=mode))
                        else:
                            with (nullcontext() if primary_population else self._population(subset.filters, subset)):
                                frames.append(self._mean_references(subset, cached_spec=spec, segment=(start_ns, stop_ns))
                                              if mode == 'mean' else self._overall_references(subset, daily_totals, index))
                    if frames:
                        reference = self._merge_references(replace(spec, metrics=tuple(selected)), frames)
                        segments.append((start, stop, label, reference))
        return tuple(segments)

    def _overall_references(self, spec, daily_totals=None, index=0):
        """Cache final totals across grains without scanning for implicit bounds."""
        axis, low, high = self._time_reporting(spec)
        key = ('time_averages', axis, repr(spec.filters), low, high, spec.group_by, spec._bands,
               spec.metrics, self._metric_registry_key(), self._population_key)

        def compute():
            totals = period_totals(self, spec) if daily_totals is None else daily_totals()
            frame = totals.get(index)
            if frame is None:
                return self._source_totals(spec)
            missing = tuple(name for name in spec.metrics if name not in frame.columns)
            if not missing:
                return frame
            remainder = self._source_totals(replace(spec, metrics=missing))
            return self._merge_references(spec, [frame, remainder])

        return self._cached(key, compute)

    def _source_totals(self, spec):
        axis = spec.x
        low, high = self._effective_time_bounds(spec)
        self._set_scopes(spec.filters)
        where, params = self._where(spec.filters)
        if low is None or high is None:
            where += ' AND FALSE'
        else:
            where += f' AND epoch_ns(CAST({quote(axis)} AS TIMESTAMP_NS)) BETWEEN ? AND ?'
            params.extend((low, high))
        groups = [self._column(g) for g in spec.group_by]
        sql = self._grouped_select(
            f'WITH __de_input AS (SELECT * FROM {self._report_source} WHERE {where})',
            '__de_input', dict(zip(spec.group_by, ((group,) for group in groups))),
            spec.metrics, unwindowed=True)
        if sql is None:
            outputs = [f'{self._metric(name, fill=True, unwindowed=True)} AS {quote(name)}' for name in spec.metrics]
            sql = f"SELECT {', '.join(groups + outputs)} FROM {self._report_source} WHERE {where}"
            if groups:
                sql += ' GROUP BY ' + ', '.join(groups)
        if groups:
            sql += ' ORDER BY ' + ', '.join(groups)
        sql, params = self._bind(sql, params)
        return self._order_bands(self._connection.sql(sql, params=params).pl(), spec.group_by)

    def _query_shape(self, spec):
        with self._lock:
            if any(isinstance(group, BinSpec) for group in spec.group_by):
                spec = self._canonical_query(spec)
            # Overall rolling uses an ordered numeric grid, which omits null axes
            # and stages axis-range predicates differently from ordinary aggregates.
            numeric = spec.grain == 'overall' and any(self._has_rolling(name) for name in spec.metrics)
            return repr(replace(spec, metrics=())), numeric


    @independent_query
    def query(self, spec: QuerySpec):
        if not spec.metrics or len(set(spec.metrics)) != len(spec.metrics):
            raise ValueError("Request at least one metric, without duplicates")
        with self._lock:
            self._refresh()
            spec = self._canonical_query(spec)
            registry_key = self._metric_registry_key()
            shape = self._query_shape(spec)
            key = ("query", shape, registry_key, spec.metrics)
            self._refresh()
            dimensions = ((spec.x,) if spec.x is not None else ()) + spec.group_by
            columns = dimensions + spec.metrics
            for cached_key, entry in reversed(self._cache.items()):
                if cached_key[:3] == key[:3] and set(spec.metrics).issubset(cached_key[3]):
                    self._cache.move_to_end(cached_key)
                    return entry.frame.select(columns)

            def compute():
                reused = augment(self, spec, shape, dimensions)
                if reused is not None:
                    return reused
                with self._population(spec.filters, spec):
                    sql, params = self._compile(spec)
                    sql, params = self._bind(sql, params)
                    entry = CachedQuery.from_relation(self._connection.sql(sql, params=params), self.metrics)
                    entry.frame = self._order_bands(entry.frame, dimensions)
                    if any(name in self._band_orders for name in dimensions):
                        entry.frame = entry.frame.sort(dimensions, nulls_last=True)
                    return entry

            return self._cached(key, compute).frame.select(columns)

    @population_query
    def explain(self, spec, *, analyze=False):
        """Compile a source query and optionally execute it for a runtime JSON plan."""
        with self._lock:
            self._metric_registry_key()
            self._refresh()
            sql, params = self._compile(spec)
            sql, params = self._bind(sql, params)
            if analyze:
                import json
                plan = json.loads(self._connection.sql(
                    'EXPLAIN (ANALYZE, FORMAT JSON) ' + sql, params=params).fetchall()[0][1])
            else:
                plan = self._connection.sql(sql, params=params).explain()
            return {"sql": sql, "parameters": params, "plan": plan}

    @population_query
    def rows(self, columns, *, filters=(), order_by=(), non_null=(), group_by=(), _sample=None):
        """Project selected individual rows after stages; preserve duplicates/null y."""
        if any(f.scope is not None for f in filters):
            raise ValueError('Row queries do not support scoped predicates')
        columns = (columns,) if isinstance(columns, str) else tuple(columns)
        columns += tuple(group for group in group_by if group not in columns)
        order_by = (order_by,) if isinstance(order_by, str) else tuple(order_by)
        non_null = (non_null,) if isinstance(non_null, str) else tuple(non_null)
        if not columns or len(set(columns)) != len(columns):
            raise ValueError('Row queries require unique projected columns')
        for column in columns + order_by + non_null:
            self._column(column)
        key = ('rows', columns, repr(filters), order_by, non_null, _sample)
        def compute():
            sql, params = self._rows_sql(columns, filters, order_by, non_null, _sample)
            return self._order_bands(self._connection.sql(sql, params=params).pl(), columns)
        return self._cached(key, compute)

    def _rows_sql(self, columns, filters, order_by, non_null, sample):
        where, params = self._where(filters)
        for column in non_null:
            where += f' AND {quote(column)} IS NOT NULL'
        projection = ', '.join(map(quote, columns))
        sql = f'SELECT {projection} FROM {self._report_source} WHERE {where}'
        if sample is not None:
            cap, seed = sample
            # One lookahead row distinguishes a capped chart from an exact fit.
            sql += f' ORDER BY hash(?, {projection}), {projection} LIMIT ?'
            params.extend((seed, min(cap + 1, 2**63 - 1)))
        elif order_by:
            terms = []
            for name in order_by:
                labels = self._band_orders.get(name)
                if labels:
                    literals = ', '.join("'" + label.replace("'", "''") + "'" for label in labels)
                    terms.append(f'list_position([{literals}], {quote(name)})')
                else:
                    terms.append(quote(name))
            sql += ' ORDER BY ' + ', '.join(terms)
        return sql, params

    @population_query
    def roc(self, actual, prediction, *, weight=None, filters=()):
        """Exact binary ROC thresholds/AUC, computed server-side per model."""
        predictions = (prediction,) if isinstance(prediction,str) else tuple(prediction)
        if not predictions or len(set(predictions)) != len(predictions):
            raise ValueError('ROC requires unique prediction columns')
        key = ('roc',actual,predictions,weight,repr(filters))
        return self._cached(key,lambda: _binary_roc(self,actual,predictions,weight,filters))

    def _validate_bin_source(self, column, spec, types):
        validate_bin_axis(column, spec)
        if column not in types:
            raise ValueError(f'Unknown bin source column: {column}')
        if not self._numeric_type(types[column]):
            raise ValueError(f'Bin source must be numeric: {column}')

    def _discover_edges(self, column, spec, source, population=None, *, dtype=None):
        """Share small edge metadata across axes, prepared and local columns."""
        if spec.mode == 'explicit':
            return spec.edges
        key = (column, replace(spec, column=None, labels=(), show_tails=True), population)
        if key not in self._bin_metadata:
            c = quote(column)
            fractions = ([spec.lower_quantile + (spec.upper_quantile-spec.lower_quantile)*i/spec.n
                          for i in range(spec.n + 1)] if spec.mode == 'quantile'
                         else [spec.lower_quantile, spec.upper_quantile])
            # BIGINT and UBIGINT can exceed DOUBLE's exact integer range.
            # DuckDB's DECIMAL quantile supports fractional wide-int results.
            quantile_source = f'CAST({c} AS DECIMAL(38,18))' if dtype in ('BIGINT', 'UBIGINT') else c
            values, minimum, maximum = self._connection.sql(
                f"SELECT quantile_cont({quantile_source}, ?), min({c}), max({c}) "
                f"FROM ({source}) AS __de_edge_source WHERE isfinite({c})",
                params=[fractions]).fetchall()[0]
            if not values or any(v is None for v in values):
                edges = ()
            else:
                # Quantile_cont preserves DECIMAL. Keep exact extrema on wide
                # integers and the established float edges on ordinary integers.
                wide_integer = isinstance(minimum, int) and max(abs(minimum), abs(maximum)) > 2**53
                if wide_integer:
                    values = [minimum if fraction == 0 or minimum == maximum else
                              maximum if fraction == 1 else value
                              for fraction, value in zip(fractions, values)]
                elif isinstance(minimum, int):
                    values = [float(value) for value in values]
                if spec.mode == "quantile":
                    edges = tuple(sorted(set(values)))
                else:
                    low, high = values
                    if low == high:
                        edges = (low,)
                    elif isinstance(low, Decimal) or isinstance(high, Decimal) or (isinstance(low, int) and isinstance(high, int)):
                        # Preserve exact interpolation using available native
                        # decimal precision, including fractional edges on
                        # scale-zero and wide integer sources.
                        low, high = Decimal(low), Decimal(high)
                        if dtype and dtype.startswith('DECIMAL'):
                            precision, scale = map(int, dtype.removeprefix('DECIMAL(').removesuffix(')').split(','))
                            integer_digits = precision - scale
                        else:
                            scale = 0
                            integer_digits = max(19, len(str(max(abs(minimum), abs(maximum)))))
                        # Keep sub-source-scale distinctions in logical edges,
                        # even when DECIMAL(38,s) has no additional SQL scale.
                        quantum = Decimal(1).scaleb(-max(scale + 6, 38 - integer_digits))
                        with localcontext() as context:
                            context.prec = 80
                            interior = []
                            for i in range(1, spec.n):
                                value = low + (high-low)*i/spec.n
                                if value.as_tuple().exponent < quantum.as_tuple().exponent:
                                    value = value.quantize(quantum, rounding=ROUND_CEILING)
                                interior.append(value)
                            edges = tuple(dict.fromkeys((low, *interior, high)))
                    else:
                        edges = tuple(low + (high-low)*i/spec.n for i in range(spec.n+1))
            self._bin_metadata[key] = edges
            if len(self._bin_metadata) > self.cache_entries:
                self._bin_metadata.popitem(last=False)
        else:
            self._bin_metadata.move_to_end(key)
        return self._bin_metadata[key]

    def bin_edges(self, column, spec: BinSpec):
        with self._lock:
            self._refresh()
            post = column.lower() in self._post_names
            if post and not self._population_depth:
                with self._population(()):
                    return self.bin_edges(column, spec)
            self._validate_bin_source(column, spec, self._columns)
            source = self._report_source if post else 'prepared'
            return self._discover_edges(column, spec, f'SELECT * FROM {source}',
                                        self._population_key if post else None, dtype=self._columns[column])

    def _bin_intervals(self, column, spec):
        edges = self.bin_edges(column, spec)
        return self._intervals(self._columns[column], spec, edges)

    def _intervals(self, dtype, spec, edges):
        from math import isfinite
        intervals = []
        if not edges:
            return intervals
        def edge_label(edge):
            return str(edge) if isinstance(edge, Integral) and abs(edge) > 2**53 else f'{edge:g}'
        if spec.show_tails and isfinite(edges[0]):
            intervals.append((float('-inf'), edges[0], f'Under {edge_label(edges[0])}', False, False))
        if len(edges) == 1:
            intervals.append((edges[0], edges[0], str(edges[0]), True, True))
        for i, (lo, hi) in enumerate(zip(edges, edges[1:])):
            final = i == len(edges)-2
            label = spec.labels[i] if spec.labels else self._bin_label_for_type(dtype, lo, hi, final)
            intervals.append((lo, hi, label, True, final))
        if spec.show_tails and isfinite(edges[-1]):
            intervals.append((edges[-1], float('inf'), f'Above {edge_label(edges[-1])}', False, True))
        if len({item[2] for item in intervals}) != len(intervals):
            raise ValueError('Bin and tail labels must be unique')
        return intervals

    @staticmethod
    def _numeric_literal(value):
        """Serialize finite DuckDB numeric bounds without a float round-trip."""
        if isinstance(value, Decimal):
            return format(value, 'f')
        if isinstance(value, Integral):
            return str(int(value))
        return f"'{float(value)!r}'::DOUBLE"

    @staticmethod
    def _comparison_bound(bound, comparison, dtype):
        """Map a finer exact bound to the equivalent threshold on a discrete input."""
        if not isinstance(bound, Decimal):
            return bound
        if dtype.startswith('DECIMAL'):
            scale = int(dtype.removesuffix(')').split(',')[1])
        elif 'INT' in dtype:
            scale = 0
        else:
            return bound
        if bound.as_tuple().exponent >= -scale:
            return bound
        rounding = ROUND_CEILING if comparison in ('>=', '<') else ROUND_FLOOR
        with localcontext() as context:
            context.prec = 80
            threshold = bound.quantize(Decimal(1).scaleb(-scale), rounding=rounding)
        return int(threshold) if 'INT' in dtype else threshold

    @staticmethod
    def _interval_condition(column, interval, dtype, *, literals=False):
        lo, hi, _, left_closed, right_closed = interval
        clauses, params = [], []
        floating = dtype in ('FLOAT', 'DOUBLE')
        for bound, operator, closed in ((lo, '>=', left_closed), (hi, '<=', right_closed)):
            if isfinite(bound):
                comparison = operator if closed else operator[0]
                bound = DuckDBEngine._comparison_bound(bound, comparison, dtype)
                value = DuckDBEngine._numeric_literal(bound) if literals else '?'
                clauses.append(f'{column} {comparison} {value}')
                if not literals:
                    params.append(bound)
        # Infinite endpoints impose no numeric comparison on DECIMAL or
        # integer columns. Preserve the axis classifier's infinity/NaN rules
        # for floating columns, using predicates on the floating input only.
        if floating and not isfinite(lo) and not left_closed:
            clauses.append(f'NOT (isinf({column}) AND {column} < 0)')
        if floating and not isfinite(hi):
            clauses.append(f'NOT isnan({column})' if right_closed
                           else f'(isfinite({column}) OR {column} < 0)')
        return ' AND '.join(clauses) or 'TRUE', params

    def _band_expression(self, name, spec, sql, types, *, population=None, schema_only=False):
        column = spec.column
        self._validate_bin_source(column, spec, types)
        if schema_only:
            if spec.mode == 'explicit':
                self._intervals(types[column], spec, spec.edges)
            return 'NULL::VARCHAR'
        edges = self._discover_edges(column, spec, sql, population, dtype=types[column])
        intervals = self._intervals(types[column], spec, edges)
        self._band_orders[name] = tuple(interval[2] for interval in intervals)
        c = quote(column)
        cases = []
        for interval in intervals:
            lo, hi, label, _, _ = interval
            condition, _ = self._interval_condition(c, interval, types[column], literals=True)
            literal = "'" + label.replace("'", "''") + "'"
            cases.append(f'WHEN {condition} THEN {literal}')
        if not cases:
            return 'NULL::VARCHAR'
        return f"CASE WHEN {c} IS NULL OR NOT isfinite({c}) THEN NULL " + ' '.join(cases) + " ELSE NULL END"

    def _bin_label(self, factor, low, high, final):
        return self._bin_label_for_type(self._columns[factor], low, high, final)

    @staticmethod
    def _bin_label_for_type(dtype, low, high, final):
        from math import ceil, floor, isinf
        integer = "INT" in dtype and "INTERVAL" not in dtype
        if isinf(low):
            return f"Under {ceil(high) if integer else f'{high:g}'}"
        if isinf(high):
            return f"{ceil(low) if integer else f'{low:g}'}+"
        if integer:
            start, end = ceil(low), floor(high) if final else ceil(high) - 1
            return str(start) if start == end else f"{start}-{end}" if start < end else f"Empty ({low:g}-{high:g})"
        return f"{low:g}–{'' if final else '<'}{high:g}"

    @population_query
    def one_way(self, factor, bar, lines=(), *, filters=(), bins=None,
                levels=None, max_categories=20, show_other=True, group_by=(),
                category_weight=None, min_category_share=None, category_coverage=None):
        with self._lock:
            if max_categories is not None and (isinstance(max_categories, bool) or not isinstance(max_categories, int) or max_categories < 1):
                raise ValueError("max_categories must be positive")
            if min_category_share is not None and category_coverage is not None:
                raise ValueError('Choose min_category_share or category_coverage, not both')
            for share in (min_category_share, category_coverage):
                if share is not None and (isinstance(share, bool) or not 0 < share <= 1):
                    raise ValueError('Category shares must be in (0, 1]')
            if (levels is not None or bins is not None) and any(v is not None for v in (category_weight, min_category_share, category_coverage)):
                raise ValueError('Explicit levels/bins cannot use automatic category selection settings')
            group_by = (group_by,) if isinstance(group_by, str) else tuple(group_by)
            if len(set(group_by)) != len(group_by):
                raise ValueError("Duplicate grouping columns")
            if {g.lower() for g in group_by}.intersection(name.lower() for name in (factor, "category", "is_other", bar, *lines)):
                raise ValueError("Grouping columns must differ from factor, metrics and output columns")
            key = ("one_way", group_by, factor, bar, tuple(lines), repr(filters), bins,
                   tuple(levels) if levels is not None else None, max_categories, show_other, category_weight, min_category_share, category_coverage, self._metric_registry_key())
            def compute():
                self._set_scopes(filters)
                c = self._column(factor)
                groups = [self._column(column) for column in group_by]
                where, params = self._where(filters)
                bucket = f"CAST({c} AS VARCHAR)"
                ordered = list(levels) if levels is not None else None
                if ordered is not None and len(set(map(str, ordered))) != len(ordered):
                    raise ValueError("Category levels must be unique")
                if bins:
                    intervals = self._bin_intervals(factor, bins)
                    cases = []
                    labels = []
                    for interval in intervals:
                        lo, hi, label, _, _ = interval
                        condition, bounds = self._interval_condition(c, interval, self._columns[factor])
                        cases.append(f"WHEN {condition} THEN ?")
                        labels.extend((*bounds, label))
                    bucket = f"CASE WHEN {c} IS NULL THEN NULL " + ' '.join(cases) + " ELSE '__de_excluded' END" if cases else f"CASE WHEN {c} IS NULL THEN NULL ELSE '__de_excluded' END"
                    params = labels + params
                    ordered = [item[2] for item in intervals] + [None]
                sql = f"WITH raw_rows AS (SELECT *, {bucket} AS __de_category FROM {self._report_source} WHERE {where}), rows AS (SELECT * FROM raw_rows" + (" WHERE __de_category IS DISTINCT FROM '__de_excluded'" if bins else '') + ')'
                names = tuple(dict.fromkeys((bar,) + tuple(lines)))
                # Rank on aggregates, but form Other from original rows before reaggregation.
                if ordered is None:
                    shares = min_category_share is not None or category_coverage is not None
                    weight_name = category_weight or (None if shares else bar)
                    rank = (self._grouped_select(sql, 'rows', {factor: ('__de_category',)},
                                                 (weight_name,), fill=False)
                            if weight_name else None)
                    if rank is None:
                        weight = self._metric(weight_name) if weight_name else 'count(*)'
                        rank = sql + f" SELECT __de_category, {weight} AS __de_rank FROM rows GROUP BY 1"
                    else:
                        rank = f'SELECT __de_category, {quote(weight_name)} AS __de_rank FROM ({rank})'
                    rank_sql, rank_params = self._bind(rank + ' ORDER BY __de_rank DESC NULLS LAST, '
                        + ('try_cast(__de_category AS DOUBLE), ' if self._numeric_column(factor) else '') + '__de_category', params)
                    ranking = self._connection.sql(rank_sql, params=rank_params).fetchall()
                    if shares:
                        from math import isfinite
                        if any(v is None or not isfinite(v) or v < 0 for _, v in ranking):
                            raise ValueError('Category weights must be finite and nonnegative')
                        total = sum(v for _, v in ranking)
                        selected, cumulative = [], 0
                        for category, value in ranking:
                            if not total:
                                break
                            if min_category_share is not None and value / total < min_category_share:
                                continue
                            if category_coverage is not None and cumulative >= category_coverage * total:
                                break
                            selected.append((category, value))
                            cumulative += value
                        ranking = selected
                    ordered = [r[0] for r in ranking[:max_categories]]
                    if factor in self._band_orders:
                        ranks = {label: i for i, label in enumerate(self._band_orders[factor])}
                        ordered.sort(key=lambda value: ranks.get(value, len(ranks)))
                    else:
                        ordered.sort(key=lambda value: (value is None, float(value) if value is not None and self._numeric_column(factor) else value))
                string_levels = [str(v) for v in ordered if v is not None]
                keep_null = None in ordered
                membership = "__de_category IN (" + ",".join("?" for _ in string_levels) + ")" if string_levels else "FALSE"
                if keep_null:
                    membership += " OR __de_category IS NULL"
                sql += f", mapped AS (SELECT *, CASE WHEN {membership} THEN __de_category ELSE 'Other' END AS __de_label, NOT coalesce(({membership}), FALSE) AS __de_other FROM rows)"
                params += string_levels + string_levels
                dimensions = {factor: ('__de_label', '__de_other')}
                dimensions.update(zip(group_by, ((column,) for column in groups)))
                mixed = self._grouped_select(sql, 'mapped', dimensions, names)
                if mixed is None:
                    selections = [f"{self._metric(m, fill=True)} AS {quote(m)}" for m in names]
                    source = 'mapped'
                else:
                    selections = [quote(name) for name in names]
                    source = f'({mixed})'
                    sql = ''
                sql += f" SELECT __de_label AS category, __de_other AS is_other, {', '.join(groups + selections)} FROM {source}"
                if not show_other:
                    sql += " WHERE NOT __de_other"
                if mixed is None:
                    sql += " GROUP BY " + ", ".join(["__de_label", "__de_other"] + groups)
                if groups:
                    sql += " ORDER BY " + ", ".join(groups)
                sql, params = self._bind(sql, params)
                frame = self._connection.sql(sql, params=params).pl()
                # Sorting only arranges final plot rows; all aggregation stays in DuckDB.
                rows = frame.to_dicts()
                order = {str(v) if v is not None else None: i for i, v in enumerate(ordered)}
                ranks = {g: {label: i for i, label in enumerate(self._band_orders[g])}
                         for g in group_by if g in self._band_orders}
                if ranks:
                    rows.sort(key=lambda r: (r['is_other'], order.get(r['category'], len(order)),
                                             tuple((r[g] is None, ranks[g].get(r[g], len(ranks[g])) if g in ranks else r[g])
                                                   for g in group_by)))
                else:
                    rows.sort(key=lambda r: (r['is_other'], order.get(r['category'], len(order))))
                import polars as pl
                ordered_frame = pl.DataFrame(rows, schema=frame.schema) if rows else frame
                return self._order_bands(ordered_frame, group_by)
            return self._cached(key, compute)

    def _distribution_source(self, column, filters, group_by, outputs):
        """Validate and build the shared finite-observation population."""
        if any(f.scope is not None for f in filters):
            raise ValueError("Histogram and box queries do not support scoped predicates")
        if not self._numeric_column(column):
            raise ValueError("Distribution plots require a numeric source x column")
        if len(set(group_by)) != len(group_by):
            raise ValueError("Duplicate grouping columns")
        if {g.lower() for g in group_by}.intersection(name.lower() for name in outputs):
            raise ValueError("Grouping columns must differ from distribution output columns")
        groups = [self._column(g) for g in group_by]
        c = self._column(column)
        where, params = self._where(filters)
        projection = ', '.join(groups + [f'{c} AS __de_value'])
        return f'SELECT {projection} FROM {self._report_source} WHERE ({where}) AND {c} IS NOT NULL AND isfinite({c})', params

    def _finite_bin_bounds(self, column):
        def bounds():
            c = self._column(column)
            return self._connection.sql(
                f"SELECT min({c}), max({c}) FROM {self._report_source if column.lower() in self._post_names else 'prepared'} WHERE isfinite({c})").fetchall()[0]
        return self._cached(('finite_bounds', column, self._population_key if column.lower() in self._post_names else None), bounds)

    def _histogram_edges(self, column, bins):
        """Finite, stable source edges; explicit intervals never acquire tails."""
        from math import isfinite
        self._validate_bin_source(column, bins, self._columns)
        low, high = self._finite_bin_bounds(column)
        if low is None:
            return ()
        exact = isinstance(low, Decimal) or (isinstance(low, int) and max(abs(low), abs(high)) > 2**53)
        if not exact:
            low, high = float(low), float(high)
        if low == high and bins.mode != 'explicit':
            if exact:
                point = Decimal(low)
                edges = (point - Decimal('.5'), point + Decimal('.5'))
            else:
                edges = (low - .5, high + .5)
            if not all(isfinite(e) for e in edges) or edges[0] >= edges[1]:
                raise ValueError("Constant value cannot be represented by a finite width-1 histogram bin")
            return edges
        edges = self.bin_edges(column, bins)
        if bins.show_tails and edges:
            edges = tuple(sorted(set((min(low, edges[0]), *edges, max(high, edges[-1])))))
        return tuple(sorted(set(low if edge == float('-inf') else high if edge == float('inf') else edge if exact else float(edge)
                                for edge in edges)))

    @population_query
    def histogram(self, column, *, filters=(), bins=BinSpec(n=10), group_by=()):
        """Count finite source rows into stable numeric bins, including empty cells."""
        filters = tuple(filters)
        group_by = (group_by,) if isinstance(group_by, str) else tuple(group_by)
        key = ('histogram', column, repr(filters), bins, group_by)
        def compute():
            source, params = self._distribution_source(column, filters, group_by,
                ('bin_index', 'bin_left', 'bin_right', 'count'))
            edges = self._histogram_edges(column, bins)
            from math import isfinite
            groups = [quote(g) for g in group_by]
            observed_low, observed_high = self._finite_bin_bounds(column)
            definitions, cases, comparison_params = [], [], []
            for interval in self._bin_intervals(column, bins):
                lo, hi, _, lc, rc = interval
                if observed_low is None or (lo == float('-inf') and observed_low >= hi) or (hi == float('inf') and observed_high <= lo):
                    continue
                left = edges[0] if edges and lo == float('-inf') else lo
                right = edges[-1] if edges and hi == float('inf') else hi
                if lo == hi:
                    if isinstance(lo, Decimal) or (isinstance(lo, int) and abs(lo) > 2**53):
                        left, right = Decimal(lo)-Decimal('.5'), Decimal(hi)+Decimal('.5')
                    else:
                        left, right = float(lo)-.5, float(hi)+.5
                if not edges or right <= left:
                    continue
                if not isfinite(float(right) - float(left)):
                    raise ValueError('Histogram bin widths must be positive and finite at float precision')
                index = len(definitions)
                definitions.append((index, left, right))
                condition, bounds = self._interval_condition('r.__de_value', interval, self._columns[column])
                cases.append(f'WHEN {condition} THEN {index}')
                comparison_params.extend(bounds)
            if definitions:
                bin_sql = 'SELECT * FROM (VALUES ' + ', '.join('(?, ?, ?)' for _ in definitions) + ') AS b(bin_index, bin_left, bin_right)'
                for definition in definitions:
                    params.extend(definition)
            else:
                bin_sql = 'SELECT NULL::BIGINT AS bin_index, NULL::DOUBLE AS bin_left, NULL::DOUBLE AS bin_right WHERE FALSE'
            classifier = 'CASE ' + ' '.join(cases) + ' ELSE NULL END' if cases else 'NULL::BIGINT'
            params.extend(comparison_params)
            populations = ('SELECT DISTINCT ' + ', '.join(groups) + ' FROM binned' if groups
                           else 'SELECT 1 AS __de_population FROM binned LIMIT 1')
            dimensions = ', '.join(groups + ['bin_index'])
            joins = ' AND '.join(['c.bin_index = b.bin_index'] +
                                [f'c.{g} IS NOT DISTINCT FROM g.{g}' for g in groups])
            output = ', '.join([f'g.{g}' for g in groups] +
                               ['b.bin_index', 'b.bin_left', 'b.bin_right', 'coalesce(c.count, 0)::BIGINT AS count'])
            order = ', '.join([f'g.{g} ASC NULLS LAST' for g in groups] + ['b.bin_index'])
            sql = f'''WITH source_rows AS ({source}), bins AS ({bin_sql}),
                classified AS (SELECT r.*, {classifier} AS bin_index FROM source_rows r),
                binned AS (SELECT * FROM classified WHERE bin_index IS NOT NULL),
                populations AS ({populations}),
                counts AS (SELECT {dimensions}, count(*) AS count FROM binned GROUP BY {dimensions})
                SELECT {output} FROM populations g CROSS JOIN bins b
                LEFT JOIN counts c ON {joins} ORDER BY {order}'''
            frame = self._order_bands(self._connection.sql(sql, params=params).pl(), group_by)
            if any(group in self._band_orders for group in group_by):
                frame = frame.sort((*group_by, 'bin_index'), nulls_last=True)
            return frame
        return self._cached(key, compute)

    @population_query
    def box_summary(self, column, *, filters=(), group_by=()):
        """Continuous quartiles and observed 1.5-IQR whiskers, without samples."""
        filters = tuple(filters)
        group_by = (group_by,) if isinstance(group_by, str) else tuple(group_by)
        key = ('box_summary', column, repr(filters), group_by)
        def compute():
            source, params = self._distribution_source(column, filters, group_by,
                ('count', 'q1', 'median', 'q3', 'lower_fence', 'upper_fence'))
            groups = [quote(g) for g in group_by]
            prefix = ', '.join(groups) + ', ' if groups else ''
            grouping = ' GROUP BY ' + ', '.join(groups) if groups else ''
            join = ' AND '.join(f'r.{g} IS NOT DISTINCT FROM s.{g}' for g in groups) or 'TRUE'
            fields = [f's.{g}' for g in groups] + ['s.count', 's.q1', 's.median', 's.q3']
            within = 'r.__de_value BETWEEN s.q1 - 1.5 * (s.q3-s.q1) AND s.q3 + 1.5 * (s.q3-s.q1)'
            order = ' ORDER BY ' + ', '.join(f's.{g} ASC NULLS LAST' for g in groups) if groups else ''
            sql = f'''WITH source_rows AS ({source}),
                quartiles AS (SELECT {prefix}count(*) AS count,
                    quantile_cont(__de_value, [0.25, 0.5, 0.75]) AS __de_quantiles
                    FROM source_rows {grouping}),
                summaries AS (SELECT {prefix}count, __de_quantiles[1] AS q1,
                    __de_quantiles[2] AS median, __de_quantiles[3] AS q3 FROM quartiles WHERE count > 0)
                SELECT {', '.join(fields)},
                    min(r.__de_value) FILTER (WHERE {within}) AS lower_fence,
                    max(r.__de_value) FILTER (WHERE {within}) AS upper_fence
                FROM summaries s JOIN source_rows r ON {join}
                GROUP BY {', '.join(fields)} {order}'''
            frame = self._order_bands(self._connection.sql(sql, params=params).pl(), group_by)
            if any(group in self._band_orders for group in group_by):
                frame = frame.sort(group_by, nulls_last=True)
            return frame
        return self._cached(key, compute)

    def _factor_mapping(self, column, *, bins, levels, rank_by, filters, max_categories):
        """Map a source factor to stable integer identities before cell aggregation."""
        c = self._column(column)
        params, cases = [], []
        if bins is not None:
            if not self._numeric_column(column):
                raise ValueError('Numeric factor bins require a numeric column')
            intervals = self._bin_intervals(column, bins)
            labels = []
            for index, interval in enumerate(intervals):
                lo, hi, label, _, _ = interval
                labels.append((label, False))
                condition, bounds = self._interval_condition(c, interval, self._columns[column])
                cases.append(f"WHEN {condition} THEN {index}")
                params.extend(bounds)
            labels.append((None, False))
            expression = f'CASE WHEN {c} IS NULL THEN {len(labels)-1} ' + ' '.join(cases) + ' ELSE -1 END'
            return expression, params, labels, -1
        if levels is None:
            if rank_by is None:
                raise ValueError('Automatic heatmap categories require an explicit rank_by metric')
            ranking = self.one_way(column, rank_by, filters=filters, max_categories=max_categories, show_other=False)
            levels = ranking['category'].to_list()
        else:
            levels = list(levels)
        identities = [None if level is None else str(level) for level in levels]
        if len(set(identities)) != len(identities):
            raise ValueError('Category levels must be unique')
        for index, level in enumerate(identities):
            if level is None:
                cases.append(f'WHEN {c} IS NULL THEN {index}')
            else:
                cases.append(f'WHEN CAST({c} AS VARCHAR) = ? THEN {index}')
                params.append(level)
        other = len(identities)
        expression = ('CASE ' + ' '.join(cases) + f' ELSE {other} END') if cases else str(other)
        return expression, params, [(label, False) for label in identities] + [('Other', True)], other

    @population_query
    def heatmap(self, x, y, z, *, hover_metrics=(), x_bins=None, y_bins=None,
                x_levels=None, y_levels=None, rank_by=None, max_categories=20,
                show_other=True, filters=()):
        """Two-factor aggregates from original rows, not joined one-way summaries."""
        if x == y:
            raise ValueError('Heatmap factors must be distinct')
        if max_categories < 1:
            raise ValueError('max_categories must be positive')
        hover_metrics = (hover_metrics,) if isinstance(hover_metrics, str) else tuple(hover_metrics)
        names = tuple(dict.fromkeys((z,) + hover_metrics))
        if set(names).intersection(('x_order', 'y_order', 'x_category', 'y_category', 'x_is_other', 'y_is_other')):
            raise ValueError('Heatmap metric names conflict with output columns')
        filters = tuple(filters)
        with self._lock:
            key = ('heatmap', x, y, z, hover_metrics, x_bins, y_bins, repr(x_levels), repr(y_levels),
                   rank_by, max_categories, show_other, repr(filters), self._metric_registry_key())
            def compute():
                self._set_scopes(filters)
                if rank_by is not None and rank_by not in self.metrics:
                    raise ValueError(f'Unknown rank_by metric: {rank_by}')
                mappings = [self._factor_mapping(column, bins=bins, levels=levels, rank_by=rank_by,
                            filters=filters, max_categories=max_categories)
                            for column, bins, levels in ((x, x_bins, x_levels), (y, y_bins, y_levels))]
                self._set_scopes(filters)  # Ranking may also resolve scoped expressions.
                where, params = self._where(filters)
                for mapping in mappings:
                    params.extend(mapping[1])
                allowed = [f'__de_{axis} != {mapping[3]}' for axis, mapping in zip(('x', 'y'), mappings)
                           if mapping[3] == -1 or (not show_other and mapping[3] is not None)]
                in_bins = [f'__de_{axis} != -1' for axis, mapping in zip(('x', 'y'), mappings)
                           if mapping[3] == -1]
                prefix = f'''WITH raw AS (SELECT * FROM {self._report_source} WHERE {where}),
                    mapped AS (SELECT *, {mappings[0][0]} AS __de_x, {mappings[1][0]} AS __de_y FROM raw)'''
                mixed = self._grouped_select(
                    prefix + f", cells AS (SELECT * FROM mapped WHERE {' AND '.join(in_bins) or 'TRUE'})",
                    'cells', {x: ('__de_x',), y: ('__de_y',)}, names)
                if mixed is None:
                    outputs = ', '.join(f'{self._metric(name, fill=True)} AS {quote(name)}' for name in names)
                    source, group = 'mapped', ' GROUP BY __de_x, __de_y'
                else:
                    outputs = ', '.join(quote(name) for name in names)
                    prefix, source, group = '', f'({mixed})', ''
                sql = f'''{prefix} SELECT __de_x AS x_order, __de_y AS y_order, {outputs} FROM {source}
                    WHERE {' AND '.join(allowed) or 'TRUE'}{group} ORDER BY __de_y, __de_x'''
                sql, params = self._bind(sql, params)
                frame = self._connection.sql(sql, params=params).pl()
                import polars as pl
                for axis, mapping in zip(('x', 'y'), mappings):
                    indices = frame[f'{axis}_order'].to_list()
                    frame = frame.with_columns(
                        pl.Series(f'{axis}_category', [mapping[2][i][0] for i in indices], dtype=pl.String),
                        pl.Series(f'{axis}_is_other', [mapping[2][i][1] for i in indices], dtype=pl.Boolean))
                return frame
            return self._cached(key, compute)

    @independent_query
    def scenario_table(self, scenario_column, base, metrics, *, group_by=(), filters=()):
        """Align scenario aggregates to a base with null-safe dimension matching."""
        metrics = (metrics,) if isinstance(metrics, str) else tuple(metrics)
        group_by = normalize_groups(group_by)
        logical_groups = group_by
        group_by = group_names(group_by)
        filters = tuple(filters)
        if scenario_column in group_by or len(set(group_by)) != len(group_by):
            raise ValueError('Scenario column and grouping dimensions must be distinct')
        if set(group_by).intersection(('scenario', 'metric', 'scenario_value', 'base_value', 'absolute_difference', 'relative_difference')):
            raise ValueError('Scenario grouping columns conflict with output columns')
        with self._lock:
            self._refresh()
            spec = self._canonical_query(QuerySpec(metrics, group_by=logical_groups + (scenario_column,), filters=filters))
            key = ('scenario_table', scenario_column, repr(base), repr(spec), self._metric_registry_key())
            def compute():
                frame = self.query(spec)
                self._connection.from_arrow(frame.to_arrow()).create_view('__de_scenarios', replace=True)
                scenario = quote(scenario_column)
                dims = [quote(c) for c in group_by]
                join = ' AND '.join(f's.{c} IS NOT DISTINCT FROM b.{c}' for c in dims) or 'TRUE'
                values = ', '.join(f'(?, s.{quote(name)}, b.{quote(name)})' for name in metrics)
                prefix = ', '.join(f's.{c}' for c in dims)
                if prefix:
                    prefix += ', '
                sql = f'''WITH base_rows AS (SELECT * FROM __de_scenarios WHERE {scenario} IS NOT DISTINCT FROM ?)
                    SELECT {prefix}s.{scenario} AS scenario, v.metric, v.scenario_value, v.base_value,
                        v.scenario_value - v.base_value AS absolute_difference,
                        (v.scenario_value - v.base_value) / NULLIF(v.base_value, 0) AS relative_difference
                    FROM __de_scenarios s LEFT JOIN base_rows b ON {join}
                    CROSS JOIN LATERAL (VALUES {values}) AS v(metric, scenario_value, base_value)
                    WHERE s.{scenario} IS DISTINCT FROM ?
                    ORDER BY {', '.join([f's.{c} ASC NULLS LAST' for c in dims] + [f's.{scenario} ASC NULLS LAST', 'v.metric'])}'''
                try:
                    result = self._connection.sql(sql, params=[base, *metrics, base]).pl()
                    projections = {g: g for g in group_by}
                    projections['scenario'] = scenario_column
                    result = self._order_bands(result, projections, source=frame)
                    import polars as pl
                    if any(isinstance(result.schema[g], pl.Enum) for g in projections):
                        result = result.sort((*group_by, 'scenario', 'metric'), nulls_last=True)
                    return result
                finally:
                    self._connection.execute('DROP VIEW IF EXISTS __de_scenarios')
            return self._cached(key, compute)

    @population_query
    def double_lift(self, actual, base_prediction, candidate_prediction, *, exposure=None,
                    ranking='ratio', buckets=10, filters=()):
        """Paired, exposure-weighted lift buckets with indivisible score ties."""
        if ranking not in ('ratio', 'difference'):
            raise ValueError('Double lift ranking must be ratio or difference')
        if isinstance(buckets, bool) or not isinstance(buckets, int) or buckets < 1:
            raise ValueError('Double lift buckets must be a positive integer')
        filters = tuple(filters)
        key = ('double_lift', actual, base_prediction, candidate_prediction, exposure, ranking, buckets, repr(filters))
        def compute():
            if any(f.scope is not None for f in filters):
                raise ValueError('Double lift does not support scoped predicates')
            for column in (actual, base_prediction, candidate_prediction) + ((exposure,) if exposure is not None else ()):
                if not self._numeric_column(column):
                    raise ValueError('Double lift inputs must be numeric source columns')
            where, params = self._where(filters)
            weight = f'CAST({quote(exposure)} AS DOUBLE)' if exposure is not None else '1.0::DOUBLE'
            score = '__de_candidate / __de_base' if ranking == 'ratio' else '__de_candidate - __de_base'
            conditions = ' AND __de_base > 0 AND __de_candidate >= 0' if ranking == 'ratio' else ''
            cte = f'''WITH inputs AS (SELECT CAST({quote(actual)} AS DOUBLE) AS __de_actual,
                CAST({quote(base_prediction)} AS DOUBLE) AS __de_base,
                CAST({quote(candidate_prediction)} AS DOUBLE) AS __de_candidate,
                {weight} AS __de_weight FROM {self._report_source} WHERE {where}),
                scored AS (SELECT *, {score} AS __de_score FROM inputs),
                classified AS (SELECT *, coalesce(isfinite(__de_actual) AND isfinite(__de_base)
                    AND isfinite(__de_candidate) AND isfinite(__de_weight) AND __de_weight > 0
                    AND isfinite(__de_score){conditions}, FALSE) AS __de_eligible FROM scored)'''
            diagnostics_sql = cte + ''' SELECT count(*) AS total_rows,
                count(*) FILTER (WHERE __de_eligible) AS eligible_rows,
                count(*) FILTER (WHERE NOT __de_eligible) AS excluded_rows,
                coalesce(sum(__de_weight) FILTER (WHERE __de_eligible), 0) AS eligible_exposure,
                coalesce(sum(__de_weight) FILTER (WHERE isfinite(__de_weight)), 0) AS total_known_exposure,
                coalesce(sum(__de_weight) FILTER (WHERE NOT __de_eligible AND isfinite(__de_weight)), 0) AS excluded_known_exposure,
                count(*) FILTER (WHERE __de_weight IS NULL OR NOT isfinite(__de_weight)) AS unknown_exposure_rows,
                count(*) FILTER (WHERE isfinite(__de_weight) AND __de_weight <= 0) AS non_positive_exposure_rows
                FROM classified'''
            diagnostics = self._connection.sql(diagnostics_sql, params=params).pl().row(0, named=True)
            sql = cte + f''', eligible AS (SELECT * FROM classified WHERE __de_eligible),
                blocks AS (SELECT __de_score, sum(__de_weight) AS block_exposure FROM eligible GROUP BY __de_score),
                positioned AS (SELECT __de_score, least({buckets-1}, floor(
                    (sum(block_exposure) OVER (ORDER BY __de_score ROWS UNBOUNDED PRECEDING) - block_exposure/2)
                    / sum(block_exposure) OVER () * {buckets}))::INTEGER + 1 AS bucket FROM blocks)
                SELECT bucket, min(__de_score) AS score_min, max(__de_score) AS score_max,
                    count(*) AS row_count, sum(__de_weight) AS exposure,
                    sum(__de_actual * __de_weight)/sum(__de_weight) AS actual,
                    sum(__de_base * __de_weight)/sum(__de_weight) AS base_prediction,
                    sum(__de_candidate * __de_weight)/sum(__de_weight) AS candidate_prediction
                FROM eligible JOIN positioned USING (__de_score) GROUP BY bucket ORDER BY bucket'''
            from .models import DoubleLiftResult
            return DoubleLiftResult(self._connection.sql(sql, params=params).pl(), diagnostics)
        return self._cached(key, compute)

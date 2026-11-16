"""DuckDB analytical execution; no Streamlit state and no pandas."""
from collections import OrderedDict
from threading import RLock

import duckdb

from .models import BinSpec, Dataset, DerivedMetric, Metric, QuerySpec, RollingMetric, CalendarWindow, NumericWindow, DurationWindow, time_bound_ns
from dataclasses import replace
import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType
from .populations import PopulationStages, population_query


def quote(name):
    return '"' + name.replace('"', '""') + '"'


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
    def __init__(self, dataset: Dataset, metrics=(), *, cache_entries=64, threads=2,
                 memory_limit="512MB"):
        self.dataset = dataset
        self._lock = RLock()
        self.set_metrics(metrics)
        self.cache_entries = cache_entries
        if cache_entries < 1:
            raise ValueError("cache_entries must be positive")
        self._cache = OrderedDict()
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
                self.metrics = registry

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
                if metric.aggregation == 'mean' and not source.additive:
                    raise ValueError('RollingMetric mean requires an additive source metric')
                window = metric.window
                description = (f"{window.periods}-{window.grain[:-1]} rolling" if isinstance(window, CalendarWindow)
                               else (f"{window.periods}-{window.unit[:-1]} rolling" if isinstance(window, DurationWindow) else f"{window.width:g}-unit rolling"))
                if metric.aggregation == 'mean':
                    description += f' mean per {window.grain[:-1]}'
                registry[name] = replace(metric, metric=source_name,
                    alias=metric.alias or f"{source.label} · {description}",
                    format=metric.format if metric.format is not None else source.format,
                    null_value=metric.null_value if metric.null_value is not None else source.null_value,
                    additive=metric.additive if metric.additive is not None else source.additive,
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
        version = (self.dataset.version(), repr(self.dataset))
        if version != self._version:
            self._connection.read_parquet(self.dataset.files(), union_by_name=True).create_view("source", replace=True)
            sql = self.dataset.preparation_sql
            available = self._connection.sql(sql).columns
            sql = self._append_columns(sql, self.dataset.columns, available)
            self._connection.sql(sql).create_view("prepared", replace=True)
            self._upfront_columns = {r[0]: r[1] for r in self._connection.execute("DESCRIBE prepared").fetchall()}
            self._post_names = {c.name.lower() for c in self.dataset.post_filter_columns}
            post_sql = self._append_columns('SELECT * FROM prepared', self.dataset.post_filter_columns, self._upfront_columns)
            self._columns = {r[0]: str(r[1]) for r in self._connection.sql(post_sql).description}
            if any(c.startswith("__de_") for c in self._columns):
                raise ValueError("Source columns beginning __de_ are reserved")
            self._cache.clear()
            self._version = version

    def refresh(self):
        with self._lock:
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

    def _cached(self, key, compute):
        with self._lock:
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
            return tuple(r[0] for r in self._connection.execute(
                f"SELECT DISTINCT {c} FROM prepared WHERE {c} IS NOT NULL ORDER BY 1").fetchall())
        return self._cached(("options", column, kind), compute)

    def _where(self, filters):
        clauses, params = [], []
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
                expression = f'epoch_ns(CAST({c} AS TIMESTAMP_NS))' if temporal else c
                if low is not None:
                    clauses.append(f"{expression} >= ?")
                    params.append(time_bound_ns(low) if temporal else low)
                if high is not None:
                    clauses.append(f"{expression} <= ?")
                    params.append(time_bound_ns(high, upper=True) if temporal else high)
            else:
                raise ValueError(f"Unsupported predicate: {f.operator}")
        return " AND ".join(clauses) or "TRUE", params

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

    def _metric_ast(self, name, stack=(), *, unwindowed=False):
        if name not in self.metrics:
            raise ValueError(f"Unknown metric: {name}")
        if name in stack:
            raise ValueError(f"Cyclic metric dependencies: {' -> '.join(stack + (name,))}")
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric):
            if unwindowed:
                return self._metric_ast(metric.metric, stack + (name,), unwindowed=True)
            raise ValueError("RollingMetric requires an ordered XY query, not overall/one-way aggregation")
        tree = sqlglot.parse_one(metric.formula, read="duckdb")
        if isinstance(metric, DerivedMetric):
            if tree.find(exp.AggFunc) or tree.find(exp.Select) or tree.find(exp.Window):
                raise ValueError("Derived metrics must be scalar expressions of metric names")
            def dependency(node):
                if isinstance(node, exp.Column):
                    if node.table:
                        raise ValueError("Derived metric references cannot be qualified")
                    return exp.Paren(this=self._metric_ast(node.name, stack + (name,), unwindowed=unwindowed))
                return node
            return tree.transform(dependency)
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

    def _metric(self, name, *, fill=False, unwindowed=False):
        expression = "(" + self._metric_ast(name, unwindowed=unwindowed).sql(dialect="duckdb") + ")"
        metric = self.metrics[name]
        if fill and metric.null_value is not None:
            expression = f"coalesce({expression}, {float(metric.null_value)!r})"
        return expression

    def _bind_condition(self, condition, values):
        tokens = [t for t in sqlglot.tokenize(condition, read="duckdb") if t.token_type == TokenType.PLACEHOLDER]
        for token, value in reversed(list(zip(tokens, values))):
            key = f"__de_scope_{len(self._scope_params)}"
            self._scope_params[key] = value
            condition = condition[:token.start] + f"${key}" + condition[token.end + 1:]
        return condition

    def _rolling_extent(self, window, *, axis, match, cohort):
        """Shared group observations, independent of metric scopes and values."""
        column = window.column or axis
        observed = f'epoch_ns(CAST(r.{self._column(column)} AS TIMESTAMP_NS))'
        source = self._history_source or 'raw'
        condition = match
        if column != axis and cohort:
            predicate, values = self._where(cohort)
            condition += ' AND (' + self._bind_condition(predicate, values) + ')'
        return tuple(f'(SELECT {aggregate}({observed}) FROM {source} r WHERE {condition})'
                     for aggregate in ('min', 'max'))

    def _ordered_metric(self, name, *, axis, match, temporal, window=None, stack=(), cohort=(), intraday=False,
                        unwindowed=False):
        if name not in self.metrics:
            raise ValueError(f"Unknown metric: {name}")
        if name in stack:
            raise ValueError(f"Cyclic metric dependencies: {' -> '.join(stack + (name,))}")
        metric = self.metrics[name]
        if isinstance(metric, RollingMetric):
            if window is not None:
                raise ValueError("Rolling a rolling metric is not supported")
            expression = self._ordered_metric(metric.metric, axis=axis, match=match, temporal=temporal,
                                        window=None if unwindowed else metric.window, stack=stack + (name,), cohort=cohort,
                                        intraday=intraday, unwindowed=unwindowed)
            if metric.aggregation == 'mean' and not unwindowed:
                first, _ = self._rolling_extent(metric.window, axis=axis, match=match, cohort=cohort)
                unit = metric.window.grain[:-1]
                periods = (f"least({metric.window.periods}, greatest(1, date_diff('{unit}', "
                           f"date_trunc('{unit}', {_time_sql(first)}), "
                           f"date_trunc('{unit}', {_time_sql('grid.__de_endpoint_ns')})) + 1))")
                expression = f'({expression}) / ({periods})'
            return expression
        if isinstance(metric, DerivedMetric):
            tree = sqlglot.parse_one(metric.formula, read="duckdb")
            if tree.find(exp.AggFunc) or tree.find(exp.Select) or tree.find(exp.Window):
                raise ValueError("Derived metrics must be scalar expressions of metric names")
            def dependency(node):
                if isinstance(node, exp.Column):
                    if node.table:
                        raise ValueError("Derived metric references cannot be qualified")
                    expression = self._ordered_metric(node.name, axis=axis, match=match, temporal=temporal,
                        window=window, stack=stack + (name,), cohort=cohort, intraday=intraday,
                        unwindowed=unwindowed)
                    return exp.Paren(this=sqlglot.parse_one(expression, read="duckdb"))
                return node
            return tree.transform(dependency).sql(dialect="duckdb")
        column = (window.column if window else None) or axis
        if window is not None:
            referenced = {c.name.lower() for c in self._metric_ast(name).find_all(exp.Column)}
            if referenced.intersection(self._post_names) or column.lower() in self._post_names:
                raise ValueError('Post-filter columns cannot be rolling inputs (including indirect metric dependencies)')
        c = self._column(column)
        if temporal:
            if window is not None and not isinstance(window, (CalendarWindow, DurationWindow)):
                raise ValueError("NumericWindow requires a numeric x axis")
            self._time_column(column, timestamp=isinstance(window, DurationWindow))
            observed = f'epoch_ns(CAST(r.{c} AS TIMESTAMP_NS))'
            lo = 'grid.__de_low_ns'
            if isinstance(window, CalendarWindow):
                unit = window.grain[:-1]
                lo = f"epoch_ns(CAST(date_trunc('{unit}', {_time_sql('grid.__de_endpoint_ns')}) - INTERVAL '{window.periods-1} {unit}' AS TIMESTAMP_NS))"
            elif isinstance(window, DurationWindow):
                lo = f'grid.__de_endpoint_ns - {window.nanoseconds}'
            condition = f"{observed} {'>' if isinstance(window, DurationWindow) else '>='} ({lo}) AND {observed} <= grid.__de_endpoint_ns"
            if window and column != axis and cohort:
                predicate, values = self._where(cohort)
                condition += " AND (" + self._bind_condition(predicate, values) + ")"
        else:
            if window is not None and not isinstance(window, NumericWindow):
                raise ValueError("CalendarWindow requires a time grain")
            if not self._numeric_column(column):
                raise ValueError(f"Numeric windows require a numeric column: {column}")
            lo = f"grid.__de_endpoint - {float(window.width)!r}" if window else "grid.__de_endpoint"
            condition = f"r.{c} BETWEEN {lo} AND grid.__de_endpoint"
            if window and column != axis and cohort:
                predicate, values = self._where(cohort)
                condition += " AND (" + self._bind_condition(predicate, values) + ")"
        source = self._history_source if window is not None and self._history_source else 'raw'
        expression = f"(SELECT {self._metric(name)} FROM {source} r WHERE {match} AND {condition})"
        if temporal and self.dataset.missing_dates == "unknown":
            coverage_lo, coverage_hi = lo, 'grid.__de_endpoint_ns'
            if window is not None:
                first, last = self._rolling_extent(window, axis=axis, match=match, cohort=cohort)
                # Partial edge periods are available data, not missing history.
                # Duration windows have an exclusive lower endpoint.
                first = f'({first} - 1)' if isinstance(window, DurationWindow) else first
                coverage_lo = f'greatest(({lo}), {first})'
                coverage_hi = f'least(grid.__de_endpoint_ns, {last})'
            if isinstance(window, DurationWindow):
                unit = window.unit[:-1]
                coverage = f"(SELECT count(DISTINCT date_trunc('{unit}', {_time_sql(observed)})) FROM {source} r WHERE {match} AND {condition})"
                expected = f"date_diff('{unit}', {_time_sql(f'({coverage_lo}) + 1')}, {_time_sql(coverage_hi)}) + 1"
            elif isinstance(window, CalendarWindow) or not intraday:
                coverage = f"(SELECT count(DISTINCT CAST({_time_sql(observed)} AS DATE)) FROM {source} r WHERE {match} AND {condition})"
                expected = f"date_diff('day', CAST({_time_sql(coverage_lo)} AS DATE), CAST({_time_sql(coverage_hi)} AS DATE)) + 1"
            else:
                coverage, expected = f"(SELECT count(*) FROM {source} r WHERE {match} AND {condition})", '1'
                return f"CASE WHEN {coverage} >= 1 THEN {expression} END"
            expression = f"CASE WHEN {coverage} = {expected} THEN {expression} END"
        return expression

    def _numeric_column(self, name):
        self._column(name)
        return self._columns[name].startswith(("TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT",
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

    def _fill_metric(self, name, expression, *, temporal=False):
        metric = self.metrics[name]
        replacement = metric.null_value
        if replacement is None and temporal and metric.additive and self.dataset.missing_dates == "no_activity":
            replacement = 0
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
        match = " AND ".join(f"r.{g} IS NOT DISTINCT FROM grid.{g}" for g in groups) or "TRUE"
        values = [f"{self._fill_metric(n, self._ordered_metric(n, axis=spec.x, match=match, temporal=False, cohort=bounds))} AS {quote(n)}" for n in spec.metrics]
        prefix = dimensions + ", " if groups else ""
        sql = f"""WITH raw AS (SELECT * FROM {self._report_source} WHERE {where}),
            grid AS (SELECT DISTINCT {prefix}{x} AS __de_endpoint FROM raw
                     WHERE {display} AND {x} IS NOT NULL)
            SELECT __de_endpoint AS {x}, {prefix}{', '.join(values)} FROM grid
            ORDER BY {', '.join([x] + groups)}"""
        return sql, params

    def _compile(self, spec):
        self._set_scopes(spec.filters)
        if any(self._has_rolling(name) for name in spec.metrics):
            axes = spec.group_by + ((spec.x or self.dataset.time_column,) if spec.x or self.dataset.time_column else ())
            if any(column.lower() in self._post_names for column in axes):
                raise ValueError('Post-filter columns cannot define rolling inputs, axes or groups')
        if not spec.metrics:
            raise ValueError("At least one metric is required")
        if len(set(spec.group_by)) != len(spec.group_by):
            raise ValueError("Duplicate grouping columns")
        if len(set(spec.metrics)) != len(spec.metrics):
            raise ValueError("Duplicate metric names")
        x = spec.x or (self.dataset.time_column if spec.grain != "overall" else None)
        if set(spec.metrics).intersection(spec.group_by + ((x,) if x else ())):
            raise ValueError("Metric output names must differ from x and grouping columns")
        where, params = self._where(spec.filters)
        groups = [self._column(c) for c in spec.group_by]
        if spec.grain == "overall":
            if any(self._has_rolling(n) for n in spec.metrics):
                return self._compile_numeric(spec)
            if spec.start or spec.end:
                self._time_column(self.dataset.time_column)
                t = self._column(self.dataset.time_column)
                for op, value in ((">=", spec.start), ("<=", spec.end)):
                    if value:
                        where += f" AND epoch_ns(CAST({t} AS TIMESTAMP_NS)) {op} ?"
                        params.append(time_bound_ns(value, upper=op == "<="))
            dimensions = ([self._column(spec.x)] if spec.x else []) + groups
            if len(set(dimensions)) != len(dimensions):
                raise ValueError("x cannot also be a grouping column")
            metrics = [f"{self._metric(m, fill=True)} AS {quote(m)}" for m in spec.metrics]
            sql = f"SELECT {', '.join(dimensions + metrics)} FROM {self._report_source} WHERE {where}"
            if dimensions:
                sql += f" GROUP BY {', '.join(dimensions)} ORDER BY {', '.join(dimensions)}"
            return sql, params

        return self._compile_time(spec)

    def _time_column(self, name, *, timestamp=False):
        self._column(name)
        kind = self._columns[name]
        if 'TIME ZONE' in kind or not kind.startswith(('TIMESTAMP',) if timestamp else ('DATE', 'TIMESTAMP')):
            raise ValueError('Time queries require a timezone-free ' + ('timestamp' if timestamp else 'date/timestamp') + f' column: {name}')

    def _time_reporting(self, spec):
        axis = spec.x or self.dataset.time_column
        self._time_column(axis, timestamp=spec.grain in ('second', 'minute', 'hourly'))
        low = time_bound_ns(spec.start) if spec.start is not None else None
        high = time_bound_ns(spec.end, upper=True) if spec.end is not None else None
        remaining, cohort = [], []
        for f in spec.filters:
            if f.scope is None and f.column == axis and f.operator == 'range' and f.value is not None:
                cohort.append(f)
                left, right = f.value
                if left is not None:
                    left = time_bound_ns(left)
                    low = max(low, left) if low is not None else left
                if right is not None:
                    right = time_bound_ns(right, upper=True)
                    high = min(high, right) if high is not None else right
            else:
                remaining.append(f)
        return axis, tuple(remaining), tuple(cohort), low, high

    def _effective_time_bounds(self, spec):
        axis, remaining, cohort, low, high = self._time_reporting(spec)
        def compute():
            where, params = self._where(remaining)
            t = self._column(axis)
            high_default = f'max(epoch_ns(CAST({t} AS TIMESTAMP_NS)))'
            if self._columns[axis] == 'DATE':
                high_default += ' + 86400000000000 - 1'
            source = self._report_source if axis.lower() in self._post_names else 'prepared'
            sql = f'SELECT min(epoch_ns(CAST({t} AS TIMESTAMP_NS))), {high_default} FROM {source} WHERE {where}'
            left, right = self._connection.sql(sql, params=params).fetchall()[0]
            return low if low is not None else left, high if high is not None else right
        return self._cached(('time_bounds', axis, repr(remaining), low, high), compute)

    @population_query
    def time_series_bounds(self, spec):
        """Inclusive nanosecond reporting bounds for presentation and references."""
        with self._lock:
            self._refresh()
            return self._effective_time_bounds(spec)

    def _compile_time(self, spec, *, unwindowed=False):
        axis, remaining, cohort, low, high = self._time_reporting(spec)
        if axis in spec.group_by:
            raise ValueError('Time column cannot also be a grouping column')
        unit = {'second': 'second', 'minute': 'minute', 'hourly': 'hour', 'daily': 'day',
                'weekly': 'week', 'monthly': 'month', 'annually': 'year'}[spec.grain]
        where, params = self._where(remaining)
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
        match = ' AND '.join(f'r.{g} IS NOT DISTINCT FROM grid.{g}' for g in groups) or 'TRUE'
        outputs = []
        for name in spec.metrics:
            expression = self._ordered_metric(name, axis=axis, match=match, temporal=True, cohort=cohort,
                intraday=spec.grain in ('second', 'minute', 'hourly'), unwindowed=unwindowed)
            outputs.append(f'{self._fill_metric(name, expression, temporal=True)} AS {quote(name)}')
        activity_match = ' AND '.join(f'a.{g} IS NOT DISTINCT FROM d.{g}' for g in groups) or 'TRUE'
        axis_expression = 'CAST(__de_period AS DATE)' if self._columns[axis] == 'DATE' else 'CAST(__de_period AS TIMESTAMP_NS)'
        sql = f"""WITH raw AS (SELECT *, epoch_ns(CAST({quote(axis)} AS TIMESTAMP_NS)) AS __de_ns FROM {self._report_source} WHERE {where}),
            bounds AS (SELECT {low_sql} AS lo, {high_sql} AS hi FROM raw HAVING count(*) >= 0)
            {dimension_cte}, activity AS (
                SELECT {prefix}min(date_trunc('{unit}', {_time_sql('r.__de_ns')})) AS __de_first_bucket,
                    max(date_trunc('{unit}', {_time_sql('r.__de_ns')})) AS __de_last_bucket
                FROM raw r CROSS JOIN bounds b WHERE r.__de_ns BETWEEN b.lo AND b.hi
                {'GROUP BY ' + dimensions if groups else ''}
            ), periods AS (
                SELECT CAST(p AS TIMESTAMP_NS) AS __de_period, lo, hi FROM bounds,
                LATERAL generate_series(date_trunc('{unit}', {_time_sql('lo')}),
                    date_trunc('{unit}', {_time_sql('hi')}), INTERVAL '1 {unit}') s(p) WHERE lo <= hi
            ), grid AS (
                SELECT {''.join(f'd.{g}, ' for g in groups)}__de_period,
                    coalesce(__de_period BETWEEN a.__de_first_bucket AND a.__de_last_bucket, FALSE) AS __de_active,
                    greatest(epoch_ns(__de_period), lo) AS __de_low_ns,
                    least(epoch_ns(CAST(__de_period + INTERVAL '1 {unit}' AS TIMESTAMP_NS))-1, hi) AS __de_endpoint_ns
                FROM periods {'CROSS JOIN dimensions d' if groups else ''}
                LEFT JOIN activity a ON {activity_match}
            ) SELECT {axis_expression} AS {quote(axis)}, {prefix}{', '.join(outputs)} FROM grid
            ORDER BY {', '.join([quote(axis)] + groups)}"""
        return sql, params

    @population_query
    def time_series_averages(self, spec, modes='overall'):
        """Mean source-period or overall reporting-population references per group."""
        from .models import reference_modes
        from functools import reduce
        selected = reference_modes(modes, spec.metrics)
        if not selected:
            import polars as pl
            return (self._connection.sql(f'SELECT {", ".join(self._column(g) for g in spec.group_by)} '
                    f'FROM {self._report_source} WHERE FALSE').pl() if spec.group_by else pl.DataFrame())
        if self.dataset.post_filter_columns and any(self._has_rolling(n) for n in selected):
            self._compile(replace(spec, metrics=tuple(selected)))  # Preserve rolling-input restrictions.
        frames = []
        for mode in ('overall', 'mean'):
            names = tuple(n for n in selected if selected[n] == mode)
            if names:
                subset = replace(spec, metrics=names)
                frames.append(self._overall_references(subset) if mode == 'overall' else self._mean_references(subset))
        if spec.group_by:
            frame = reduce(lambda a,b: a.join(b, on=list(spec.group_by), how='full', coalesce=True, nulls_equal=True), frames)
            frame = frame.sort(list(spec.group_by), nulls_last=True)
        else:
            frame = reduce(lambda a,b: a.hstack(b), frames)
        return frame.select(list(spec.group_by) + list(selected))

    def _mean_references(self, spec):
        if spec.grain == 'overall':
            raise ValueError('Mean references require a temporal display grain')
        # A per-week rolling mean must be compared with weekly source volumes,
        # even when the author samples its curve at daily/monthly endpoints.
        grains = {}
        for name in spec.metrics:
            metric = self.metrics[name]
            grain = spec.grain
            if isinstance(metric, RollingMetric) and metric.aggregation == 'mean':
                grain = dict(days='daily', weeks='weekly', months='monthly', years='annually')[metric.window.grain]
            grains.setdefault(grain, []).append(name)
        if len(grains) > 1 or next(iter(grains)) != spec.grain:
            from functools import reduce
            frames = [self._mean_references(replace(spec, grain=grain, metrics=tuple(names)))
                      for grain, names in grains.items()]
            if spec.group_by:
                frame = reduce(lambda a,b: a.join(b,on=list(spec.group_by),how='full',coalesce=True,nulls_equal=True),frames)
            else:
                frame = reduce(lambda a,b: a.hstack(b),frames)
            return frame.select(list(spec.group_by)+list(spec.metrics))
        key = ('time_means', repr(spec), repr(self.metrics))
        def compute():
            self._set_scopes(spec.filters)
            sql, params = self._compile_time(spec, unwindowed=True)
            groups = [self._column(g) for g in spec.group_by]
            values = [f'AVG({quote(n)}) AS {quote(n)}' for n in spec.metrics]
            sql = f'SELECT {", ".join(groups + values)} FROM ({sql}) AS __de_period_values'
            if groups:
                sql += ' GROUP BY ' + ', '.join(groups) + ' ORDER BY ' + ', '.join(groups)
            sql, params = self._bind(sql, params)
            return self._connection.sql(sql, params=params).pl()
        return self._cached(key, compute)

    def _overall_references(self, spec):
        """Grain-independent unwindowed totals/ratios, without registry mutation."""
        with self._lock:
            self._refresh()
            axis, remaining, _, _, _ = self._time_reporting(spec)
            low, high = self._effective_time_bounds(spec)
            key = ('time_averages', axis, repr(remaining), low, high, spec.group_by, spec.metrics, repr(self.metrics))
            def compute():
                self._set_scopes(spec.filters)
                where, params = self._where(remaining)
                if low is None or high is None:
                    where += ' AND FALSE'
                else:
                    where += f' AND epoch_ns(CAST({quote(axis)} AS TIMESTAMP_NS)) BETWEEN ? AND ?'
                    params.extend((low, high))
                groups = [self._column(g) for g in spec.group_by]
                outputs = [f'{self._metric(name, fill=True, unwindowed=True)} AS {quote(name)}' for name in spec.metrics]
                sql = f"SELECT {', '.join(groups + outputs)} FROM {self._report_source} WHERE {where}"
                if groups:
                    sql += f" GROUP BY {', '.join(groups)} ORDER BY {', '.join(groups)}"
                sql, params = self._bind(sql, params)
                return self._connection.sql(sql, params=params).pl()
            return self._cached(key, compute)

    @population_query
    def query(self, spec: QuerySpec):
        if not spec.metrics or len(set(spec.metrics)) != len(spec.metrics):
            raise ValueError("Request at least one metric, without duplicates")
        with self._lock:
            key = ("query", repr(replace(spec, metrics=())), repr(self.metrics), spec.metrics)
            self._refresh()
            for cached_key, frame in list(self._cache.items()):
                if cached_key[:3] == key[:3] and set(spec.metrics).issubset(cached_key[3]):
                    self._cache.move_to_end(cached_key)
                    dimensions = [c for c in frame.columns if c not in cached_key[3]]
                    return frame.select(dimensions + list(spec.metrics)).clone()
            def compute():
                sql, params = self._compile(spec)
                sql, params = self._bind(sql, params)
                return self._connection.sql(sql, params=params).pl()
            return self._cached(key, compute)

    @population_query
    def explain(self, spec):
        with self._lock:
            self._refresh()
            sql, params = self._compile(spec)
            sql, params = self._bind(sql, params)
            return {"sql": sql, "parameters": params,
                    "plan": self._connection.sql(sql, params=params).explain()}

    @population_query
    def rows(self, columns, *, filters=(), order_by=(), non_null=()):
        """Project selected individual rows after stages; preserve duplicates/null y."""
        if any(f.scope is not None for f in filters):
            raise ValueError('Row queries do not support scoped predicates')
        columns = (columns,) if isinstance(columns, str) else tuple(columns)
        order_by = (order_by,) if isinstance(order_by, str) else tuple(order_by)
        non_null = (non_null,) if isinstance(non_null, str) else tuple(non_null)
        if not columns or len(set(columns)) != len(columns):
            raise ValueError('Row queries require unique projected columns')
        for column in columns + order_by + non_null:
            self._column(column)
        key = ('rows', columns, repr(filters), order_by, non_null)
        def compute():
            where, params = self._where(filters)
            for column in non_null:
                where += f' AND {quote(column)} IS NOT NULL'
            sql = f'SELECT {", ".join(quote(c) for c in columns)} FROM {self._report_source} WHERE {where}'
            if order_by:
                sql += ' ORDER BY ' + ', '.join(quote(c) for c in order_by)
            return self._connection.sql(sql, params=params).pl()
        return self._cached(key, compute)

    @population_query
    def roc(self, actual, prediction, *, weight=None, filters=()):
        """Exact binary ROC thresholds/AUC, computed server-side per model."""
        predictions = (prediction,) if isinstance(prediction,str) else tuple(prediction)
        if not predictions or len(set(predictions)) != len(predictions):
            raise ValueError('ROC requires unique prediction columns')
        key = ('roc',actual,predictions,weight,repr(filters))
        return self._cached(key,lambda: _binary_roc(self,actual,predictions,weight,filters))

    def bin_edges(self, column, spec: BinSpec):
        with self._lock:
            self._refresh()
        if column.lower() in self._post_names and not self._population_depth:
            with self._lock, self._population(()):
                return self.bin_edges(column,spec)
        def compute():
            c = self._column(column)
            if spec.mode == "explicit":
                return spec.edges
            if spec.mode == "quantile":
                fractions = [i / spec.n for i in range(spec.n + 1)]
            else:
                tail = (1 - spec.inner_fraction) / 2
                fractions = [tail, 1 - tail]
            values = self._connection.sql(
                f"SELECT quantile_cont({c}, ?) FROM {self._report_source if column.lower() in self._post_names else 'prepared'} WHERE isfinite({c})", params=[fractions]).fetchall()[0][0]
            if not values or any(v is None for v in values):
                return ()
            if spec.mode == "quantile":
                return tuple(sorted(set(float(v) for v in values)))
            low, high = values
            if low == high:
                return (float(low),)
            return tuple([float('-inf')] + [low + (high-low)*i/spec.n for i in range(spec.n+1)] + [float('inf')])
        return self._cached(("bins", column, spec, self._population_key if column.lower() in self._post_names else None), compute)

    def _bin_label(self, factor, low, high, final):
        from math import ceil, floor, isinf
        integer = "INT" in self._columns[factor] and "INTERVAL" not in self._columns[factor]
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
                levels=None, max_categories=20, show_other=True, group_by=()):
        with self._lock:
            if max_categories < 1:
                raise ValueError("max_categories must be positive")
            group_by = (group_by,) if isinstance(group_by, str) else tuple(group_by)
            if len(set(group_by)) != len(group_by):
                raise ValueError("Duplicate grouping columns")
            if factor in group_by or set(group_by).intersection(("category", "is_other", bar) + tuple(lines)):
                raise ValueError("Grouping columns must differ from factor, metrics and output columns")
            key = ("one_way", group_by, factor, bar, tuple(lines), repr(filters), bins,
                   tuple(levels) if levels is not None else None, max_categories, show_other, repr(self.metrics))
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
                    edges = self.bin_edges(factor, bins)
                    cases, labels = [], []
                    if len(edges) == 1:
                        labels = [str(edges[0])]
                        cases = [f"WHEN {c} IS NOT NULL THEN ?"]
                    for i, (lo, hi) in enumerate(zip(edges, edges[1:])):
                        label = bins.labels[i] if bins.labels else self._bin_label(factor, lo, hi, i == len(edges)-2)
                        labels.append(label)
                        op = "<=" if i == len(edges)-2 else "<"
                        cases.append(f"WHEN {c} >= {lo} AND {c} {op} {hi} THEN ?".replace("-inf", "'-Infinity'::DOUBLE").replace(" inf", " 'Infinity'::DOUBLE"))
                    # Values outside explicit edges are retained as a named overflow bucket.
                    bucket = "CASE WHEN " + c + " IS NULL THEN NULL " + " ".join(cases) + " ELSE 'Outside bins' END"
                    if not cases:
                        bucket = f"CASE WHEN {c} IS NULL THEN NULL ELSE 'Outside bins' END"
                    params = labels + params
                    ordered = labels + ["Outside bins", None]
                sql = f"WITH rows AS (SELECT *, {bucket} AS __de_category FROM {self._report_source} WHERE {where})"
                names = tuple(dict.fromkeys((bar,) + tuple(lines)))
                # Rank on aggregates, but form Other from original rows before reaggregation.
                if ordered is None:
                    rank_sql, rank_params = self._bind(sql + f" SELECT __de_category, {self._metric(bar)} AS __de_rank FROM rows GROUP BY 1 ORDER BY __de_rank DESC NULLS LAST, __de_category", params)
                    ranking = self._connection.sql(rank_sql, params=rank_params).fetchall()
                    ordered = [r[0] for r in ranking[:max_categories]]
                string_levels = [str(v) for v in ordered if v is not None]
                keep_null = None in ordered
                membership = "__de_category IN (" + ",".join("?" for _ in string_levels) + ")" if string_levels else "FALSE"
                if keep_null:
                    membership += " OR __de_category IS NULL"
                sql += f", mapped AS (SELECT *, CASE WHEN {membership} THEN __de_category ELSE 'Other' END AS __de_label, NOT coalesce(({membership}), FALSE) AS __de_other FROM rows)"
                params += string_levels + string_levels
                selections = [f"{self._metric(m, fill=True)} AS {quote(m)}" for m in names]
                sql += f" SELECT __de_label AS category, __de_other AS is_other, {', '.join(groups + selections)} FROM mapped"
                if not show_other:
                    sql += " WHERE NOT __de_other"
                sql += " GROUP BY " + ", ".join(["__de_label", "__de_other"] + groups)
                if groups:
                    sql += " ORDER BY " + ", ".join(groups)
                sql, params = self._bind(sql, params)
                frame = self._connection.sql(sql, params=params).pl()
                # Sorting only arranges final plot rows; all aggregation stays in DuckDB.
                rows = frame.to_dicts()
                order = {str(v) if v is not None else None: i for i, v in enumerate(ordered)}
                rows.sort(key=lambda r: (r['is_other'], order.get(r['category'], len(order))))
                import polars as pl
                return pl.DataFrame(rows, schema=frame.schema) if rows else frame
            return self._cached(key, compute)

    def _distribution_source(self, column, filters, group_by, outputs):
        """Validate and build the shared finite-observation population."""
        if any(f.scope is not None for f in filters):
            raise ValueError("Histogram and box queries do not support scoped predicates")
        if not self._numeric_column(column):
            raise ValueError("Distribution plots require a numeric source x column")
        if len(set(group_by)) != len(group_by):
            raise ValueError("Duplicate grouping columns")
        if set(group_by).intersection(outputs):
            raise ValueError("Grouping columns must differ from distribution output columns")
        groups = [self._column(g) for g in group_by]
        c = self._column(column)
        where, params = self._where(filters)
        projection = ', '.join(groups + [f'{c} AS __de_value'])
        return f'SELECT {projection} FROM {self._report_source} WHERE ({where}) AND {c} IS NOT NULL AND isfinite({c})', params

    def _histogram_edges(self, column, bins):
        """Finite, stable source edges; explicit intervals never acquire tails."""
        from math import isfinite
        if bins.mode == 'explicit':
            if not all(isfinite(edge) for edge in bins.edges):
                raise ValueError("Histogram explicit edges must be finite")
            return bins.edges
        def bounds():
            c = self._column(column)
            return self._connection.sql(
                f"SELECT min({c}), max({c}) FROM {self._report_source if column.lower() in self._post_names else 'prepared'} WHERE isfinite({c})").fetchall()[0]
        low, high = self._cached(('finite_bounds', column, self._population_key if column.lower() in self._post_names else None), bounds)
        if low is None:
            return ()
        low, high = float(low), float(high)
        if low == high:
            edges = (low - .5, high + .5)
            if not all(isfinite(e) for e in edges) or edges[0] >= edges[1]:
                raise ValueError("Constant value cannot be represented by a finite width-1 histogram bin")
            return edges
        edges = self.bin_edges(column, bins)
        if len(edges) == 1:
            edges = (float('-inf'),) + edges + (float('inf'),)
        return tuple(sorted(set(low if edge == float('-inf') else high if edge == float('inf') else float(edge)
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
            if any(not isfinite(float(right) - float(left)) or float(right) <= float(left)
                   for left, right in zip(edges, edges[1:])):
                raise ValueError('Histogram bin widths must be positive and finite at float precision')
            groups = [quote(g) for g in group_by]
            if len(edges) > 1:
                bin_sql = 'SELECT * FROM (VALUES ' + ', '.join('(?, ?, ?)' for _ in edges[:-1]) + ') AS b(bin_index, bin_left, bin_right)'
                for index, (left, right) in enumerate(zip(edges, edges[1:])):
                    params.extend((index, float(left), float(right)))
            else:
                bin_sql = 'SELECT NULL::BIGINT AS bin_index, NULL::DOUBLE AS bin_left, NULL::DOUBLE AS bin_right WHERE FALSE'
            populations = ('SELECT DISTINCT ' + ', '.join(groups) + ' FROM binned' if groups
                           else 'SELECT 1 AS __de_population FROM binned LIMIT 1')
            dimensions = ', '.join(groups + ['bin_index'])
            joins = ' AND '.join(['c.bin_index = b.bin_index'] +
                                [f'c.{g} IS NOT DISTINCT FROM g.{g}' for g in groups])
            output = ', '.join([f'g.{g}' for g in groups] +
                               ['b.bin_index', 'b.bin_left', 'b.bin_right', 'coalesce(c.count, 0)::BIGINT AS count'])
            order = ', '.join([f'g.{g} ASC NULLS LAST' for g in groups] + ['b.bin_index'])
            sql = f'''WITH source_rows AS ({source}), bins AS ({bin_sql}),
                binned AS (SELECT r.*, b.bin_index FROM source_rows r JOIN bins b
                    ON r.__de_value >= b.bin_left AND
                       (r.__de_value < b.bin_right OR (b.bin_index = {len(edges)-2} AND r.__de_value <= b.bin_right))),
                populations AS ({populations}),
                counts AS (SELECT {dimensions}, count(*) AS count FROM binned GROUP BY {dimensions})
                SELECT {output} FROM populations g CROSS JOIN bins b
                LEFT JOIN counts c ON {joins} ORDER BY {order}'''
            return self._connection.sql(sql, params=params).pl()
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
            return self._connection.sql(sql, params=params).pl()
        return self._cached(key, compute)

    def _factor_mapping(self, column, *, bins, levels, rank_by, filters, max_categories):
        """Map a source factor to stable integer identities before cell aggregation."""
        c = self._column(column)
        params, cases = [], []
        if bins is not None:
            if not self._numeric_column(column):
                raise ValueError('Numeric factor bins require a numeric column')
            edges = self.bin_edges(column, bins)
            labels = []
            if len(edges) == 1:
                labels.append((str(edges[0]), False))
                cases.append(f'WHEN {c} IS NOT NULL THEN 0')
            for index, (low, high) in enumerate(zip(edges, edges[1:])):
                final = index == len(edges) - 2
                labels.append((bins.labels[index] if bins.labels else self._bin_label(column, low, high, final), False))
                cases.append(f'WHEN {c} >= ? AND {c} {"<=" if final else "<"} ? THEN {index}')
                params.extend((low, high))
            outside = len(labels)
            labels.extend((('Outside bins', False), (None, False)))
            expression = f'CASE WHEN {c} IS NULL THEN {outside+1} ' + ' '.join(cases) + f' ELSE {outside} END'
            return expression, params, labels, None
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
                   rank_by, max_categories, show_other, repr(filters), repr(self.metrics))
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
                outputs = ', '.join(f'{self._metric(name, fill=True)} AS {quote(name)}' for name in names)
                allowed = [f'__de_{axis} != {mapping[3]}' for axis, mapping in zip(('x', 'y'), mappings)
                           if not show_other and mapping[3] is not None]
                sql = f'''WITH raw AS (SELECT * FROM {self._report_source} WHERE {where}),
                    mapped AS (SELECT *, {mappings[0][0]} AS __de_x, {mappings[1][0]} AS __de_y FROM raw)
                    SELECT __de_x AS x_order, __de_y AS y_order, {outputs} FROM mapped
                    WHERE {' AND '.join(allowed) or 'TRUE'} GROUP BY __de_x, __de_y ORDER BY __de_y, __de_x'''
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

    @population_query
    def scenario_table(self, scenario_column, base, metrics, *, group_by=(), filters=()):
        """Align scenario aggregates to a base with null-safe dimension matching."""
        metrics = (metrics,) if isinstance(metrics, str) else tuple(metrics)
        group_by = (group_by,) if isinstance(group_by, str) else tuple(group_by)
        filters = tuple(filters)
        if scenario_column in group_by or len(set(group_by)) != len(group_by):
            raise ValueError('Scenario column and grouping dimensions must be distinct')
        if set(group_by).intersection(('scenario', 'metric', 'scenario_value', 'base_value', 'absolute_difference', 'relative_difference')):
            raise ValueError('Scenario grouping columns conflict with output columns')
        with self._lock:
            key = ('scenario_table', scenario_column, repr(base), metrics, group_by, repr(filters), repr(self.metrics))
            def compute():
                frame = self.query(QuerySpec(metrics, group_by=group_by + (scenario_column,), filters=filters))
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
                    return self._connection.sql(sql, params=[base, *metrics, base]).pl()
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

"""Exact, grouped Bayesian bootstrap over additive sampling-unit contributions."""
from .models import GroupBy, normalize_groups, group_names
from copy import deepcopy
from dataclasses import dataclass, replace
from math import isfinite

import numpy as np
import polars as pl
import sqlglot
from sqlglot import exp

from .models import RollingMetric


def _names(value):
    result = (value,) if isinstance(value, str) else tuple(value)
    if len(set(result)) != len(result) or any(not isinstance(n, str) or not n for n in result):
        raise ValueError('Expected unique, nonempty column/metric names')
    return result


@dataclass(frozen=True)
class BootstrapSpec:
    metrics: tuple[str, ...] | str
    group_by: GroupBy = ()
    unit: tuple[str, ...] | str | None = None
    draws: int = 5_000
    seed: int = 42
    compression: str = 'exact'
    working_memory_mb: float = 64

    def __post_init__(self):
        object.__setattr__(self, 'metrics', _names(self.metrics))
        object.__setattr__(self, 'group_by', normalize_groups(self.group_by))
        if self.unit is not None:
            object.__setattr__(self, 'unit', _names(self.unit))
            if not self.unit:
                raise ValueError('unit must contain at least one column')
        if not self.metrics or {name.lower() for name in self.metrics}.intersection(name.lower() for name in group_names(self.group_by)):
            raise ValueError('Request metrics distinct from grouping columns')
        if any(n.lower() == 'draw' or n.lower().startswith('__de_') for n in self.metrics + group_names(self.group_by)):
            raise ValueError('Bootstrap output names conflict with reserved columns')
        if isinstance(self.draws, bool) or not isinstance(self.draws, int) or self.draws < 1:
            raise ValueError('draws must be a positive integer')
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or self.seed < 0:
            raise ValueError('seed must be a nonnegative integer')
        if self.compression not in ('exact', 'none'):
            raise ValueError('compression must be exact or none')
        if isinstance(self.working_memory_mb, bool) or not isfinite(self.working_memory_mb) or self.working_memory_mb <= 0:
            raise ValueError('working_memory_mb must be finite and positive')


@dataclass
class BootstrapResult:
    draws: pl.DataFrame
    observed: pl.DataFrame
    diagnostics: dict
    metrics: tuple[str, ...]
    group_by: tuple[str, ...] = ()
    _comparison: bool = False

    def clone(self):
        return replace(self, draws=self.draws.clone(), observed=self.observed.clone(),
                       diagnostics=deepcopy(self.diagnostics))

    def compare(self, *, baseline, comparison, relative=False):
        """Select two complete group keys; compute B minus A using matching draws."""
        if not self.group_by:
            raise ValueError('Comparison requires grouped draws')

        def select(frame, key):
            if not isinstance(key, dict) or set(key) != set(self.group_by):
                raise ValueError('Supply every grouping column as a dictionary key')
            predicate = pl.lit(True)
            for column in self.group_by:
                predicate &= pl.col(column).eq_missing(pl.lit(key[column]))
            selected = frame.filter(predicate)
            if selected.is_empty():
                raise ValueError(f'Unknown bootstrap group: {key}')
            return selected

        def difference(frame, observed=False):
            a, b = select(frame, baseline), select(frame, comparison)
            if observed:
                joined = b.select(self.metrics).hstack(a.select(
                    pl.col(m).alias(f'__de_base_{i}') for i, m in enumerate(self.metrics)))
            else:
                joined = b.select('draw', *self.metrics).join(
                    a.select('draw', *(pl.col(m).alias(f'__de_base_{i}') for i, m in enumerate(self.metrics))),
                    on='draw', how='inner', validate='1:1').sort('draw')
            expressions = []
            for i, metric in enumerate(self.metrics):
                base = pl.col(f'__de_base_{i}')
                delta = pl.col(metric) - base
                if relative:
                    delta = pl.when(base != 0).then(delta / base)
                expressions.append(delta.alias(metric))
            result = joined.select(*([] if observed else ['draw']), *expressions)
            return result.with_columns(pl.when(pl.col(m).is_finite()).then(pl.col(m)).otherwise(None).alias(m)
                                       for m in self.metrics)

        diagnostics = deepcopy(self.diagnostics)
        diagnostics.update(baseline=dict(baseline), comparison=dict(comparison), relative=relative)
        draws = difference(self.draws)
        diagnostics['invalid_draws'] = {m: draws[m].null_count() for m in self.metrics}
        return BootstrapResult(draws, difference(self.observed, True), diagnostics,
                               self.metrics, _comparison=True)

    def summary(self, level=0.95):
        if isinstance(level, bool) or not isfinite(level) or not 0 < level < 1:
            raise ValueError('level must be between zero and one')
        reserved = {'metric', 'observed', 'median', 'lower', 'upper', 'valid_draws', 'probability_positive'}
        if reserved.intersection(self.group_by):
            raise ValueError('Grouping columns conflict with summary output columns')
        rows = []
        groups = self.observed.partition_by(list(self.group_by), as_dict=True) if self.group_by else {(): self.observed}
        for group, observed in groups.items():
            selected = self.draws
            for name, value in zip(self.group_by, group):
                selected = selected.filter(pl.col(name).eq_missing(pl.lit(value)))
            for metric in self.metrics:
                values = selected[metric].drop_nulls().to_numpy()
                values = values[np.isfinite(values)]
                row = dict(zip(self.group_by, group))
                row.update(metric=metric, observed=observed[metric][0] if observed.height else None,
                           median=float(np.median(values)) if len(values) else None,
                           lower=float(np.quantile(values, (1-level)/2)) if len(values) else None,
                           upper=float(np.quantile(values, (1+level)/2)) if len(values) else None,
                           valid_draws=len(values))
                if self._comparison:
                    row['probability_positive'] = float(np.mean(values > 0)) if len(values) else None
                rows.append(row)
        schema = {g: self.observed.schema[g] for g in self.group_by}
        schema.update(metric=pl.String, observed=pl.Float64, median=pl.Float64,
                      lower=pl.Float64, upper=pl.Float64, valid_draws=pl.Int64)
        if self._comparison:
            schema['probability_positive'] = pl.Float64
        return pl.DataFrame(rows, schema=schema)


class _Compiler:
    def __init__(self, engine, spec):
        self.engine, self.spec = engine, spec
        self.terms = []
        self.expressions = {}
        self._term_indices = {}
        self.term_grains = []
        self.grains = [spec.group_by]
        self.coarse_groups = {}
        self.grain = 0

    def term(self, sql):
        key = (self.grain, sql)
        if key not in self._term_indices:
            self._term_indices[key] = len(self.terms)
            self.terms.append(sql)
            self.term_grains.append(self.grain)
        return f'"__bb_t{self._term_indices[key]}"'

    def aggregate(self, node):
        filtered = isinstance(node, exp.Filter)
        aggregate = node.this if filtered else node
        if not isinstance(aggregate, (exp.Count, exp.Sum, exp.Avg)):
            raise ValueError(f'Unsupported bootstrap aggregate: {aggregate.sql(dialect="duckdb")}')
        argument = aggregate.this
        condition = node.expression.this.sql(dialect='duckdb') if filtered else 'TRUE'
        if isinstance(argument, exp.Distinct):
            columns = argument.expressions
            if (not isinstance(aggregate, exp.Count) or self.spec.unit is None or len(self.spec.unit) != 1
                    or len(columns) != 1 or not isinstance(columns[0], exp.Column)
                    or columns[0].name.lower() != self.spec.unit[0].lower()):
                raise ValueError('COUNT(DISTINCT ...) must match the single-column bootstrap unit')
            return self.term(f'MAX(CASE WHEN {condition} THEN 1 ELSE 0 END)')
        if isinstance(aggregate, exp.Count):
            return self.term(node.sql(dialect='duckdb'))
        value = argument.sql(dialect='duckdb')
        total = self.term(f'COALESCE(SUM({value}) FILTER (WHERE {condition}), 0)')
        valid = self.term(f'COUNT({value}) FILTER (WHERE {condition})')
        if isinstance(aggregate, exp.Avg):
            return f'({total} / NULLIF({valid}, 0))'
        return f'(CASE WHEN {valid} > 0 THEN {total} ELSE NULL END)'

    def compile(self):
        references = {}

        def reference(name, metric):
            if name in references:
                return references[name].copy()
            groups = tuple(group for group in self.spec.group_by
                           if group not in metric.exclude_group_by)
            if groups not in self.grains:
                self.grains.append(groups)
            self.grain = self.grains.index(groups)
            tree = self.engine._metric_ast(name, allow_exclusions=True)
            if tree.find(exp.Select, exp.Window):
                raise ValueError('Subqueries and windows are unsupported')

            def visit(node):
                if isinstance(node, (exp.Filter, exp.AggFunc)):
                    replacement = sqlglot.parse_one(self.aggregate(node), read='duckdb')
                    for column in replacement.find_all(exp.Column):
                        column.meta['bootstrap_term'] = True
                    return replacement
                return node

            transformed = tree.transform(visit)
            if any(not c.meta.get('bootstrap_term') for c in transformed.find_all(exp.Column)):
                raise ValueError('Source columns must occur inside supported aggregates')
            references[name] = transformed
            return transformed

        for name in self.spec.metrics:
            if isinstance(self.engine.metrics.get(name), RollingMetric):
                raise ValueError(f'Bootstrap metric {name}: rolling metrics are unsupported')
            try:
                tree = self.engine._metric_ast(name, base_reference=reference)
                self.expressions[name] = tree.sql(dialect='duckdb')
            except (ValueError, sqlglot.errors.ParseError) as error:
                raise ValueError(f'Bootstrap metric {name}: {error}') from error
        return self


def _prepare(engine, spec, filters):
    engine._set_scopes(filters)
    compiler = _Compiler(engine, spec).compile()
    groups = [engine._column(c) for c in spec.group_by]
    unit_values = [engine._column(c) for c in spec.unit] if spec.unit else ['row_number() OVER ()']
    units = [f'__de_bb_unit_{index}' for index in range(len(unit_values))]
    where, params = engine._where(filters)
    unit_columns = ', '.join(f'{value} AS {alias}' for value, alias in zip(unit_values, units))
    base = f'SELECT *, {unit_columns} FROM {engine._report_source} WHERE {where}'
    if spec.unit:
        invalid = ' OR '.join(f'{u} IS NULL' for u in units)
        sql, bound = engine._bind(f'SELECT count(*) FROM ({base}) WHERE {invalid}', params)
        if engine._connection.sql(sql, params=bound).fetchall()[0][0]:
            raise ValueError('Bootstrap sampling-unit identifiers cannot be null')
    grain_column = '__de_bb_grain'
    populations = []
    for index, retained in enumerate(compiler.grains):
        keys = [engine._column(column) for column in retained]
        dimensions = [group if group in keys else f'NULL AS {group}' for group in groups]
        terms = [f'CAST(({term if grain == index else "0"}) AS DOUBLE) AS __bb_t{i}'
                 for i, (term, grain) in enumerate(zip(compiler.terms, compiler.term_grains))]
        columns = units + dimensions + [f'{index} AS {grain_column}'] + terms
        populations.append(f'SELECT {", ".join(columns)} FROM base GROUP BY {", ".join(units + keys)}')
    order = ', '.join([grain_column, *groups])
    ctes = (f'WITH base AS ({base}), units AS ({" UNION ALL ".join(populations)}), identified AS '
            f'(SELECT *, dense_rank() OVER (ORDER BY {order}) - 1 AS __bb_group FROM units) ')
    columns = ', '.join(['__bb_group', grain_column, *groups])
    sql, bound = engine._bind(ctes + f'SELECT DISTINCT {columns} '
                             'FROM identified ORDER BY __bb_group', params)
    group_frame = engine._connection.sql(sql, params=bound).pl()
    # Empty overall queries still expose the ordinary empty-population aggregates.
    if group_frame.is_empty() and not groups:
        group_frame = pl.DataFrame({'__bb_group': [0], grain_column: [0]})
    full = group_frame.filter(pl.col(grain_column) == 0) if compiler.grains[1:] else group_frame
    for index, retained in enumerate(compiler.grains[1:], start=1):
        coarse = group_frame.filter(pl.col(grain_column) == index)
        if retained:
            targets = full.join(coarse.select(*retained, pl.col('__bb_group').alias('__de_bb_target')),
                                on=list(retained), nulls_equal=True, maintain_order='left')['__de_bb_target']
            compiler.coarse_groups[index] = targets.to_list()
        elif full.height:
            compiler.coarse_groups[index] = [coarse['__bb_group'][0]] * full.height
    values = ', '.join(f'__bb_t{i}' for i in range(len(compiler.terms)))
    # Keep contributions at every grain in the same unit signature so each
    # bootstrap draw supplies the same unit weight to all of that unit's groups.
    signature = f'list(struct_pack(g := __bb_group, v := [{values}]::DOUBLE[]) ORDER BY __bb_group)'
    sql = ctes + f', signatures AS (SELECT {signature} AS signature FROM identified GROUP BY {", ".join(units)}) '
    if spec.compression == 'exact':
        sql += 'SELECT signature, count(*) AS frequency FROM signatures GROUP BY signature ORDER BY signature'
    else:
        sql += 'SELECT signature, 1 AS frequency FROM signatures ORDER BY signature'
    sql, bound = engine._bind(sql, params)
    compressed = engine._connection.sql(sql, params=bound).fetchall()
    counts = np.array([row[1] for row in compressed], dtype=np.float64)
    entries = [[] for _ in range(group_frame.height)]
    for index, (signature_values, _) in enumerate(compressed):
        for entry in signature_values:
            entries[int(entry['g'])].append((index, entry['v']))
    matrices = []
    group_sizes = []
    for entries_g in entries:
        indices = np.array([i for i, _ in entries_g], dtype=np.int64)
        matrix = np.array([v for _, v in entries_g], dtype=np.float64).reshape(len(indices), len(compiler.terms))
        if not np.isfinite(matrix).all():
            raise ValueError('Bootstrap contributions must be finite; check metric inputs')
        group_sizes.append(counts[indices].sum())
        # Store only present groups unless a dense matrix actually costs less.
        if len(counts) and matrix.nbytes + indices.nbytes >= len(counts) * len(compiler.terms) * 8:
            dense = np.zeros((len(counts), len(compiler.terms)))
            dense[indices] = matrix
            matrices.append((indices, dense, True))
        else:
            matrices.append((indices, matrix, False))
    return compiler, group_frame, counts, matrices, np.array(group_sizes)


def _evaluate(engine, compiler, group_frame, counts, matrices, sizes, weights, start, observed=False):
    """Apply shared draw weights, with normalization within each group."""
    from .engine import quote
    frames = []
    batch = len(weights)

    def normalized_terms(group):
        indices, matrix, dense = matrices[group]
        selected = weights[:, indices]
        denominator = selected.sum(axis=1)
        terms = weights @ matrix if dense else selected @ matrix
        scale = np.divide(sizes[group], denominator, out=np.zeros(batch), where=denominator != 0)
        terms *= scale[:, None]
        return terms

    coarse_terms = {}
    full_count = group_frame.filter(pl.col('__de_bb_grain') == 0).height
    for group in range(full_count):
        terms = normalized_terms(group)
        for grain, targets in compiler.coarse_groups.items():
            target = targets[group]
            if target not in coarse_terms:
                coarse_terms[target] = normalized_terms(target)
            for index, term_grain in enumerate(compiler.term_grains):
                if term_grain == grain:
                    terms[:, index] = coarse_terms[target][:, index]
        data = {f'__bb_t{i}': terms[:, i] for i in range(len(compiler.terms))}
        data['draw'] = np.arange(start, start+batch, dtype=np.int64)
        frame = pl.DataFrame(data)
        engine._connection.from_arrow(frame.to_arrow()).create_view('__de_bb_values', replace=True)
        expressions = ', '.join(f'CAST(({formula}) AS DOUBLE) AS {quote(name)}'
                                for name, formula in compiler.expressions.items())
        try:
            sql, bound = engine._bind(f'SELECT draw, {expressions} FROM __de_bb_values', [])
            frame = engine._connection.sql(sql, params=bound).pl()
        finally:
            engine._connection.execute('DROP VIEW IF EXISTS __de_bb_values')
        frame = frame.with_columns(pl.when(pl.col(m).is_finite()).then(pl.col(m)).otherwise(None).alias(m)
                                   for m in compiler.spec.metrics)
        for column in compiler.spec.group_by:
            frame = frame.with_columns(pl.lit(group_frame[column][group], dtype=group_frame.schema[column]).alias(column))
        frame = frame.select('draw', *compiler.spec.group_by, *compiler.spec.metrics)
        frames.append(frame.drop('draw') if observed else frame)
    if frames:
        return pl.concat(frames)
    schema = {} if observed else {'draw': pl.Int64}
    schema.update({g: group_frame.schema[g] for g in compiler.spec.group_by})
    schema.update({m: pl.Float64 for m in compiler.spec.metrics})
    return pl.DataFrame(schema=schema)


def bootstrap(engine, spec, filters):
    if not isinstance(spec, BootstrapSpec):
        raise TypeError('Expected BootstrapSpec')
    for column in spec.group_by:
        engine._column(column)
    preparation_key = ('bootstrap_contributions', spec.metrics, spec.group_by, spec.unit,
                       spec.compression, repr(filters), engine._metric_registry_key(), engine._population_key)
    key = ('bootstrap_draws', preparation_key, spec.draws, spec.seed, spec.working_memory_mb)

    def compute():
        compiler, groups, counts, matrices, sizes = engine._cached(
            preparation_key, lambda: _prepare(engine, spec, filters))
        observed = _evaluate(engine, compiler, groups, counts, matrices, sizes, counts[None, :], 0, True)
        bytes_per_draw = 8 * max(1, 2*len(counts) + groups.height*(2*len(compiler.terms)+2))
        batch_size = int(spec.working_memory_mb * 1024**2 // bytes_per_draw)
        if batch_size < 1:
            raise ValueError('working_memory_mb cannot fit one bootstrap draw; increase the budget')
        batch_size = min(batch_size, spec.draws)
        rng = np.random.default_rng(spec.seed)
        frames = []
        for start in range(0, spec.draws, batch_size):
            size = min(batch_size, spec.draws-start)
            # Dirichlet weights are normalized Gamma draws. The evaluator
            # cancels that common scale separately for each group.
            weights = rng.dirichlet(counts, size=size)
            frames.append(_evaluate(engine, compiler, groups, counts, matrices, sizes, weights, start))
        draws = pl.concat(frames).sort('draw', *spec.group_by)
        diagnostics = dict(sampling_units=int(counts.sum()),
                           group_count=groups.filter(pl.col('__de_bb_grain') == 0).height,
                           unique_contribution_vectors=len(counts),
                           compression_ratio=float(counts.sum()/len(counts)) if len(counts) else 1.,
                           batch_size=batch_size,
                           estimated_batch_bytes=batch_size*bytes_per_draw,
                           invalid_draws={m: draws[m].null_count() for m in spec.metrics})
        draws = engine._order_bands(draws, spec.group_by)
        observed = engine._order_bands(observed, spec.group_by)
        if any(group in engine._band_orders for group in spec.group_by):
            draws = draws.sort('draw', *spec.group_by, nulls_last=True)
            observed = observed.sort(spec.group_by, nulls_last=True)
        return BootstrapResult(draws, observed, diagnostics, spec.metrics, spec.group_by)

    return engine._cached(key, compute)

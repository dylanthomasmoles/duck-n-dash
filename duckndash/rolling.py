"""Query-local period grids and SQL window averages for rolling metrics."""
from .models import CalendarWindow, DurationWindow


class RollingCompiler:
    def __init__(self, engine, axis, groups, cohort, temporal, unit=None):
        self.engine, self.axis, self.groups = engine, axis, groups
        self.unit = unit
        self.cohort, self.temporal, self.requests = cohort, temporal, {}

    def groups_for(self, metric):
        from .engine import quote
        excluded = {quote(column) for column in metric.exclude_group_by}
        return tuple(group for group in self.groups if group not in excluded)

    def value(self, name, window):
        from .engine import quote
        groups = self.groups_for(self.engine.metrics[name])
        key = (repr(window), groups)
        if key not in self.requests:
            self.requests[key] = (f'__de_roll_{len(self.requests)}', window, [])
        relation, _, names = self.requests[key]
        if name not in names:
            names.append(name)
        match = ' AND '.join(f'v.{g} IS NOT DISTINCT FROM grid.{g}' for g in groups) or 'TRUE'
        endpoint = '__de_endpoint_ns' if self.temporal else '__de_endpoint'
        return f'(SELECT v.{quote(name)} FROM {relation} v WHERE {match} AND v.{endpoint}=grid.{endpoint})'

    def _base_expression(self, name):
        from sqlglot import exp

        tree = self.engine._metric_ast(name, allow_exclusions=True)
        for node in tree.find_all(exp.Column):
            if not node.table:
                node.set('table', exp.to_identifier('r'))
        return tree.sql(dialect='duckdb')

    def _aligned_ctes(self, groups, requests):
        from .engine import quote, _time_sql

        unit = self.unit
        relation = requests[0][0] + '_aligned'
        source = self.engine._history_source or 'raw'
        column = self.engine._column(self.axis)
        observed = 'r.__de_ns' if source == 'raw' else f'epoch_ns(CAST(r.{column} AS TIMESTAMP_NS))'
        bucket = f"CAST(date_trunc('{unit}', {_time_sql(observed)}) AS TIMESTAMP_NS)"
        names = dict.fromkeys(name for _, _, outputs in requests for name in outputs)
        lookback = max(window.periods for _, window, _ in requests) - 1
        group_keys = ''.join(f'{g}, ' for g in groups)
        source_keys = ''.join(f'r.{g}, ' for g in groups)
        prefix = ''.join(f'p.{g}, ' for g in groups)
        partition = 'PARTITION BY ' + ', '.join(groups) + ' ' if groups else ''

        def group_match(alias):
            return ''.join(f'{alias}.{g} IS NOT DISTINCT FROM p.{g} AND ' for g in groups)

        # Only the final aligned endpoint can clip its input bucket. Cap the
        # source there and extend the grid backwards for the longest window.
        limits = f'''{relation}_limits AS (
            SELECT min(__de_period) AS __de_roll_first, max(__de_period) AS __de_roll_last,
                   max(__de_endpoint_ns) AS __de_roll_hi
            FROM grid
        )'''
        buckets = f'''{relation}_buckets AS (
            SELECT {source_keys}{bucket} AS __de_roll_key,
                {', '.join(f'{self._base_expression(n)} AS {quote(n)}' for n in names)}
            FROM {source} r CROSS JOIN {relation}_limits
            WHERE {observed} BETWEEN epoch_ns(CAST(__de_roll_first - INTERVAL '{lookback} {unit}' AS TIMESTAMP_NS)) AND __de_roll_hi
            GROUP BY {', '.join(str(i) for i in range(1, len(groups) + 2))}
        )'''
        group_rows = f'(SELECT DISTINCT {", ".join(groups)} FROM grid)' if groups else '(SELECT 1)'
        periods = f'''{relation}_periods AS (
            SELECT {group_keys}CAST(k AS TIMESTAMP_NS) AS __de_roll_key FROM {group_rows} d
            CROSS JOIN {relation}_limits,
            LATERAL generate_series(__de_roll_first - INTERVAL '{lookback} {unit}', __de_roll_last, INTERVAL '1 {unit}') t(k)
        )'''
        extent_join = ''
        statements = [limits, buckets, periods]
        if any(self.engine.metrics[n].null_value is not None and self.engine.metrics[n].fill != 'all' for n in names):
            statements.append(f'''{relation}_extent AS (
                SELECT {group_keys}min({bucket}) AS __de_roll_first, max({bucket}) AS __de_roll_last FROM {source} r
                {'GROUP BY ' + ', '.join(groups) if groups else ''}
            )''')
            extent_join = f'LEFT JOIN {relation}_extent e ON {group_match("e")} TRUE'
        values = []
        for name in names:
            metric = self.engine.metrics[name]
            value = f'b.{quote(name)}'
            if metric.null_value is not None:
                filled = f'coalesce({value}, {float(metric.null_value)!r})'
                value = filled if metric.fill == 'all' else (
                    f'CASE WHEN p.__de_roll_key BETWEEN e.__de_roll_first AND e.__de_roll_last THEN {filled} ELSE {value} END')
            values.append(f'{value} AS {quote(name)}')
        statements.append(f'''{relation}_values AS (
            SELECT {prefix}p.__de_roll_key, {', '.join(values)}
            FROM {relation}_periods p LEFT JOIN {relation}_buckets b
            ON {group_match("b")} b.__de_roll_key = p.__de_roll_key
            {extent_join}
        )''')
        averages = []
        for target, window, outputs in requests:
            averages.extend(
                f'AVG({quote(name)}) OVER ({partition}ORDER BY __de_roll_key '
                f'ROWS BETWEEN {window.periods - 1} PRECEDING AND CURRENT ROW) AS {target}_{i}'
                for i, name in enumerate(outputs))
        statements.append(f'''{relation}_averages AS (
            SELECT {group_keys}__de_roll_key, {', '.join(averages)} FROM {relation}_values
        )''')
        for target, _, outputs in requests:
            output_grid = f'(SELECT DISTINCT {group_keys}__de_period, __de_endpoint_ns FROM grid)'
            projected = ', '.join(f'a.{target}_{i} AS {quote(name)}' for i, name in enumerate(outputs))
            statements.append(f'''{target} AS (
                SELECT {prefix}p.__de_endpoint_ns, {projected}
                FROM {output_grid} p JOIN {relation}_averages a
                ON {group_match("a")} a.__de_roll_key = p.__de_period
            )''')
        return statements

    def ctes(self):
        from .engine import quote, _time_sql
        statements = []
        aligned = {}
        for (_, groups), request in self.requests.items():
            relation, window, names = request
            if (isinstance(window, CalendarWindow) and window.grain[:-1] == self.unit
                    and window.column in (None, self.axis)):
                aligned.setdefault(groups, []).append(request)
                continue
            endpoint = '__de_endpoint_ns' if self.temporal else '__de_endpoint'
            grid = 'grid'
            if groups != tuple(self.groups):
                coordinates = ', '.join((*groups, endpoint))
                grid = f'(SELECT DISTINCT {coordinates} FROM grid) grid'
            column = self.engine._column(window.column or self.axis)
            source = self.engine._history_source or 'raw'
            condition = 'TRUE'
            if window.column and window.column != self.axis and self.cohort:
                predicate, params = self.engine._where(self.cohort)
                condition = self.engine._bind_condition(predicate, params)
            statements.append(f'{relation}_source AS (SELECT * FROM {source} WHERE {condition})')
            source = relation + '_source'
            match = ' AND '.join(f'r.{g} IS NOT DISTINCT FROM p.{g}' for g in groups) or 'TRUE'
            prefix = ''.join(f'p.{g}, ' for g in groups)
            group_keys = ', '.join(groups)
            observed = f'epoch_ns(CAST(r.{column} AS TIMESTAMP_NS))' if self.temporal else f'r.{column}'
            if self.temporal:
                unit = window.grain[:-1] if isinstance(window, CalendarWindow) else window.unit[:-1]
                low = (f"epoch_ns(CAST(date_trunc('{unit}', {_time_sql('grid.__de_endpoint_ns')}) - "
                       f"INTERVAL '{window.periods-1} {unit}' AS TIMESTAMP_NS))" if isinstance(window, CalendarWindow)
                       else f'grid.__de_endpoint_ns - {window.nanoseconds} + 1')
                statements.append(f'''{relation}_extent AS (SELECT {group_keys + ',' if group_keys else ''}
                    min(epoch_ns(CAST({column} AS TIMESTAMP_NS))) AS __de_roll_first,
                    max(epoch_ns(CAST({column} AS TIMESTAMP_NS))) AS __de_roll_last FROM {source}
                    {'GROUP BY ' + group_keys if group_keys else ''})''')
                extent_match = ' AND '.join(f'e.{g} IS NOT DISTINCT FROM grid.{g}' for g in groups) or 'TRUE'
                statements.append(f'''{relation}_periods AS (SELECT grid.*,
                    CAST(k AS TIMESTAMP_NS) AS __de_roll_key,
                    greatest(epoch_ns(CAST(k AS TIMESTAMP_NS)), {low}) AS __de_roll_lo,
                    least(epoch_ns(CAST(k + INTERVAL '1 {unit}' AS TIMESTAMP_NS))-1, grid.__de_endpoint_ns) AS __de_roll_hi,
                    coalesce(k BETWEEN date_trunc('{unit}', {_time_sql('e.__de_roll_first')})
                        AND date_trunc('{unit}', {_time_sql('e.__de_roll_last')}), FALSE) AS __de_roll_input_active
                    FROM {grid} LEFT JOIN {relation}_extent e ON {extent_match},
                    LATERAL generate_series(date_trunc('{unit}', {_time_sql(low)}),
                        date_trunc('{unit}', {_time_sql('grid.__de_endpoint_ns')}), INTERVAL '1 {unit}') buckets(k))''')
                # Match by the input bucket first so DuckDB can hash the join.
                # The exact bounds still determine membership in clipped buckets.
                bucket = f"CAST(date_trunc('{unit}', {_time_sql(observed)}) AS TIMESTAMP_NS)"
                membership = (f'{bucket} = p.__de_roll_key '
                              f'AND {observed} BETWEEN p.__de_roll_lo AND p.__de_roll_hi')
            else:
                coord_match = ' AND '.join(f'r.{g} IS NOT DISTINCT FROM grid.{g}' for g in groups) or 'TRUE'
                statements.append(f'''{relation}_periods AS (SELECT DISTINCT grid.*, r.{column} AS __de_roll_key,
                    TRUE AS __de_roll_input_active FROM {grid} JOIN {source} r ON {coord_match}
                    AND r.{column} BETWEEN grid.__de_endpoint - {float(window.width)!r} AND grid.__de_endpoint)''')
                membership = f'r.{column}=p.__de_roll_key'
            values = []
            for name in names:
                raw = f'CASE WHEN count(r.{column})>0 THEN ({self._base_expression(name)}) END'
                metric = self.engine.metrics[name]
                if metric.null_value is not None:
                    allowed = 'TRUE' if not self.temporal or metric.fill == 'all' else 'p.__de_roll_input_active'
                    raw = f'CASE WHEN {allowed} THEN coalesce(({raw}), {float(metric.null_value)!r}) ELSE ({raw}) END'
                values.append(f'{raw} AS {quote(name)}')
            if self.temporal:
                # Adjacent reporting endpoints share complete input buckets.
                # Include the clipped bounds in the key for partial buckets.
                keys = (*groups, '__de_roll_key', '__de_roll_lo', '__de_roll_hi', '__de_roll_input_active')
                coordinates = ', '.join(keys)
                qualified = ', '.join(f'p.{key}' for key in keys)
                statements.append(f'''{relation}_buckets AS (
                    SELECT {qualified}, {', '.join(values)}
                    FROM (SELECT DISTINCT {coordinates} FROM {relation}_periods) p
                    LEFT JOIN {source} r ON {match} AND {membership}
                    GROUP BY {qualified}
                )''')
                bucket_match = ' AND '.join(f'p.{key} IS NOT DISTINCT FROM b.{key}' for key in keys)
                bucket_values = ', '.join(f'b.{quote(name)}' for name in names)
                statements.append(f'''{relation}_values AS (
                    SELECT {prefix}p.{endpoint}, p.__de_roll_key, {bucket_values}
                    FROM {relation}_periods p JOIN {relation}_buckets b ON {bucket_match}
                )''')
            else:
                statements.append(f'''{relation}_values AS (SELECT {prefix}p.{endpoint}, p.__de_roll_key,
                    {', '.join(values)} FROM {relation}_periods p LEFT JOIN {source} r
                    ON {match} AND {membership} GROUP BY {prefix}p.{endpoint}, p.__de_roll_key, p.__de_roll_input_active)''')
            partition = ', '.join((*groups, endpoint))
            averages = ', '.join(f'AVG({quote(n)}) OVER (PARTITION BY {partition} ORDER BY __de_roll_key '
                f'ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS {quote(n)}' for n in names)
            statements.append(f'''{relation} AS MATERIALIZED (SELECT DISTINCT
                {group_keys + ',' if group_keys else ''}{endpoint}, {averages} FROM {relation}_values)''')
        for groups, requests in aligned.items():
            statements.extend(self._aligned_ctes(groups, requests))
        return ', '.join(statements)

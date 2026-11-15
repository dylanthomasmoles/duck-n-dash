"""Independent tables and KPI displays over concrete engine requests."""
from dataclasses import dataclass, replace
from .base import BaseDisplay
import re

from .models import Predicate, QuerySpec
from .plots.base import _group_columns, _metric_names


def _number_options(format_string):
    """Translate common D3 numeric formats to Streamlit presentation settings."""
    if not format_string:
        return {}
    if format_string.endswith('%'):
        precision = re.search(r'\.(\d+)%$', format_string)
        return dict(format='percent', step=10 ** (-int(precision[1])-2) if precision else None)
    if re.fullmatch(r'[+ ,\-]*(?:\.\d+)?[fged]', format_string):
        return dict(format='%' + format_string)
    if format_string.endswith('s'):
        return dict(format='compact')
    return {}


def _table(frame, metrics, *, key):
    import streamlit as st
    columns = {name: st.column_config.NumberColumn(metric.label, **_number_options(metric.format))
               for name, metric in metrics.items() if name in frame.columns}
    st.dataframe(frame.to_arrow(), column_config=columns, hide_index=True, key=key)


@dataclass
class DataTable(BaseDisplay):
    name: str
    query: QuerySpec | None = None
    source_plot: object = None
    title: str | None = None

    @property
    def supports_scopes(self):
        return getattr(self.source_plot, 'supports_scopes', True)

    def __post_init__(self):
        if (self.query is None) == (self.source_plot is None):
            raise ValueError('DataTable requires exactly one QuerySpec or source plot')
        if self.query is not None and not isinstance(self.query, QuerySpec):
            raise TypeError('DataTable.query must be a concrete QuerySpec')
        if self.source_plot is not None and not callable(getattr(self.source_plot, 'data', None)):
            raise TypeError('DataTable source plot must expose data()')

    @classmethod
    def from_plot(cls, name, plot, *, title=None):
        return cls(name, source_plot=plot, title=title)

    def data(self, engine, filters=(), *, query=None):
        if self.source_plot is not None:
            return self.source_plot.data(engine, filters)
        query = query or self.query
        return engine.query(replace(query, filters=tuple(filters) + query.filters))

    def render(self, engine, filters=(), *, key=None, query=None):
        import streamlit as st
        st.subheader(self.title or self.name)
        _table(self.data(engine, filters, query=query), engine.metrics, key=key or self.name)


@dataclass
class ScenarioTable(BaseDisplay):
    name: str
    scenario_column: str
    base: object
    metrics: tuple[str, ...] | str
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    title: str | None = None

    def __post_init__(self):
        self.metrics = _metric_names(self.metrics, required=True)
        self.group_by = _group_columns(self.group_by)

    def data(self, engine, filters=()):
        return engine.scenario_table(self.scenario_column, self.base, self.metrics,
                                     group_by=self.group_by, filters=tuple(filters) + tuple(self.filters))

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        import polars as pl
        frame = self.data(engine, filters)
        st.subheader(self.title or self.name)
        # Per-metric sections retain numeric types while supporting different units.
        for index, name in enumerate(self.metrics):
            metric = engine.metrics[name]
            st.caption(metric.label)
            columns = {column: st.column_config.NumberColumn(label, **_number_options(metric.format))
                       for column, label in (('scenario_value', 'Scenario value'), ('base_value', 'Base value'),
                                             ('absolute_difference', 'Absolute difference'))}
            columns['relative_difference'] = st.column_config.NumberColumn('Relative difference', format='percent')
            section = frame.filter(pl.col('metric') == name).with_columns(pl.lit(metric.label).alias('metric'))
            st.dataframe(section.to_arrow(), column_config=columns, hide_index=True, key=f'{key or self.name}:{index}')


@dataclass
class KPICard(BaseDisplay):
    name: str
    metric: str
    filters: tuple[Predicate, ...] = ()
    title: str | None = None

    @property
    def query(self):
        return QuerySpec((self.metric,), filters=tuple(self.filters))

    def data(self, engine, filters=(), *, query=None):
        query = query or self.query
        return engine.query(replace(query, filters=tuple(filters) + query.filters))

    def render(self, engine, filters=(), *, key=None, query=None):
        import streamlit as st
        value = self.data(engine, filters, query=query)[self.metric][0]
        metric = engine.metrics[self.metric]
        if value is None:
            formatted = '—'
        elif metric.format:
            try:
                formatted = format(value, metric.format)
            except ValueError:
                formatted = str(value)
        else:
            formatted = str(value)
        st.metric(label=self.title or metric.label, value=formatted)

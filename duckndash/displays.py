"""Independent tables and KPI displays over concrete engine requests."""
from dataclasses import dataclass, field, replace
from .base import BaseDisplay
import re

from .models import DataView, Predicate, QuerySpec
from .plots.base import _group_columns, _metric_names
from .bootstrap import BootstrapSpec
from .views import check_view_binding, view_results


@dataclass
class BootstrapDisplay(BaseDisplay):
    """Render bootstrap frames with an existing plot or table display.

    Dashboard filters select source rows. The nested display's filters select
    bootstrap output rows instead. Pairwise differences are comparison - baseline.
    """
    name: str
    spec: BootstrapSpec
    display: BaseDisplay
    view: str = 'draws'
    baseline: dict | None = None
    comparison: dict | None = None
    relative: bool = False
    level: float = .95
    title: str | None = None

    def __post_init__(self):
        if not isinstance(self.spec, BootstrapSpec):
            raise TypeError('BootstrapDisplay.spec requires BootstrapSpec')
        if not isinstance(self.display, BaseDisplay) or isinstance(self.display, BootstrapDisplay):
            raise TypeError('BootstrapDisplay requires an existing display')
        if self.view not in ('draws', 'summary'):
            raise ValueError('BootstrapDisplay.view must be draws or summary')
        if (self.baseline is None) != (self.comparison is None):
            raise ValueError('Supply both baseline and comparison')
        if self.relative and self.baseline is None:
            raise ValueError('Relative differences require a comparison')

    def data(self, engine, filters=()):
        result = engine.bayesian_bootstrap(self.spec, filters=filters)
        if self.baseline is not None:
            result = result.compare(baseline=self.baseline, comparison=self.comparison, relative=self.relative)
        return result.summary(self.level) if self.view == 'summary' else result.draws

    def render(self, engine, filters=(), *, key=None):
        from .engine import DuckDBEngine, quote
        from .models import Metric
        frame = self.data(engine, filters)
        # Formatting registry only: nested plots consume result columns as data.
        metrics = []
        for name, dtype in frame.schema.items():
            if dtype.is_numeric():
                original = engine.metrics.get(name) if name in self.spec.metrics else None
                metrics.append(Metric(name, f'AVG({quote(name)})',
                    alias=original.alias if original else None,
                    format=('.1%' if self.relative else original.format) if original else None))
        with DuckDBEngine.from_frame(frame, metrics) as result_engine:
            nested = replace(self.display, title=self.title) if self.title else self.display
            nested.render(result_engine, key=key or self.name)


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
    _view: DataView | None = field(default=None, kw_only=True)
    _view_metrics: tuple[str, ...] | None = field(default=None, kw_only=True)

    @property
    def _data_view(self):
        return self._view if self._view is not None else getattr(self.source_plot, '_data_view', None)

    @property
    def supports_scopes(self):
        return getattr(self.source_plot, 'supports_scopes', True)

    def __post_init__(self):
        if sum(source is not None for source in (self.query, self.source_plot, self._view)) != 1:
            raise ValueError('DataTable requires exactly one QuerySpec, source plot, or DataView')
        if self.query is not None and not isinstance(self.query, QuerySpec):
            raise TypeError('DataTable.query must be a concrete QuerySpec')
        if self.source_plot is not None and not callable(getattr(self.source_plot, 'data', None)):
            raise TypeError('DataTable source plot must expose data()')

    @classmethod
    def from_plot(cls, name, plot, *, title=None):
        return cls(name, source_plot=plot, title=title)

    @classmethod
    def from_view(cls, name, view, *, metrics=None, title=None):
        """Show the DataView's dimensions and selected metrics."""
        check_view_binding(view)
        names = _metric_names(metrics, required=True) if metrics is not None else None
        return cls(name, title=title, _view=view, _view_metrics=names)

    def data(self, engine, filters=(), *, query=None):
        if self._view is not None:
            return view_results(engine, filters).frame(self._view, self._view_metrics)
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
    _data_view: DataView | None = field(default=None, kw_only=True)

    @classmethod
    def from_view(cls, name, view, *, metric, title=None):
        """Display a metric from a single aggregate row."""
        check_view_binding(view)
        if view.query.x is not None or view.query.group_by:
            raise ValueError("KPICard requires a DataView without an x axis or grouping")
        return cls(name, metric, title=title, _data_view=view)

    @property
    def query(self):
        return QuerySpec((self.metric,), filters=tuple(self.filters))

    def data(self, engine, filters=(), *, query=None):
        if self._data_view is not None:
            return view_results(engine, filters).frame(self._data_view, (self.metric,))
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

"""Independent tables and KPI displays over concrete engine requests."""
from dataclasses import dataclass, field, replace
from .base import BaseDisplay
import re

from .models import DataView, Predicate, QuerySpec
from .plots.base import _group_columns, _metric_names
from .bootstrap import BootstrapSpec
from .views import DisplayData, NestedPopulation, aggregate, check_view_binding, operation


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

    def data_requests(self, *, chart=True):
        requests = {'bootstrap': operation('bayesian_bootstrap', self.spec)}
        if chart:
            requests['nested'] = NestedPopulation(self._population)
        return requests

    def prepare_data(self, results, metrics):
        result = results['bootstrap']
        if self.baseline is not None:
            result = result.compare(baseline=self.baseline, comparison=self.comparison, relative=self.relative)
        return result.summary(self.level) if self.view == 'summary' else result.draws

    def _population(self, frame, registry):
        from .engine import quote
        from .models import Metric

        metrics = []
        for name, dtype in frame.schema.items():
            if dtype.is_numeric():
                original = registry.get(name) if name in self.spec.metrics else None
                metrics.append(Metric(name, f'AVG({quote(name)})',
                    alias=original.alias if original else None,
                    format=('.1%' if self.relative else original.format) if original else None))
        return self.display, metrics

    def render_from_results(self, frame, results, metrics, *, key=None):
        child, prepared = results['nested']
        nested = replace(child, title=self.title) if self.title else child
        nested.render_from_results(*prepared, key=key or self.name)

    def report_from_results(self, frame, results, metrics):
        child, prepared = results['nested']
        nested = replace(child, title=self.title or self.name)
        return nested.report_from_results(*prepared)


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
    def supports_scopes(self):
        return getattr(self.source_plot, 'supports_scopes', True)

    def __post_init__(self):
        if sum(source is not None for source in (self.query, self.source_plot, self._view)) != 1:
            raise ValueError('DataTable requires exactly one QuerySpec, source plot, or DataView')
        if self.query is not None and not isinstance(self.query, QuerySpec):
            raise TypeError('DataTable.query must be a concrete QuerySpec')
        if self.source_plot is not None and not isinstance(self.source_plot, BaseDisplay):
            raise TypeError('DataTable source must be a display that implements data_requests() and prepare_data()')

    @classmethod
    def from_plot(cls, name, plot, *, title=None):
        return cls(name, source_plot=plot, title=title)

    @classmethod
    def from_view(cls, name, view, *, metrics=None, title=None):
        """Show the DataView's dimensions and selected metrics."""
        check_view_binding(view)
        names = _metric_names(metrics, required=True) if metrics is not None else None
        return cls(name, title=title, _view=view, _view_metrics=names)

    def data_requests(self, *, chart=True, query=None):
        if self.source_plot is not None:
            return {'table': DisplayData(self.source_plot)}
        return {'table': aggregate(query or self.query, self._view, self._view_metrics)}

    def prepare_data(self, results, metrics):
        return results['table']

    def render_from_results(self, frame, results, metrics, *, key=None):
        import streamlit as st
        st.subheader(self.title or self.name)
        _table(frame, metrics, key=key or self.name)

    def report_from_results(self, frame, results, metrics):
        from .reports import table_section
        return (table_section(self.title or self.name, frame, metrics),)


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

    def data_requests(self, *, chart=True):
        return {'scenarios': operation('scenario_table', self.scenario_column, self.base, self.metrics,
                                       group_by=self.group_by, filters=self.filters)}

    def prepare_data(self, results, metrics):
        return results['scenarios']

    def render_from_results(self, frame, results, metrics, *, key=None):
        import streamlit as st
        import polars as pl
        st.subheader(self.title or self.name)
        # Per-metric sections retain numeric types while supporting different units.
        for index, name in enumerate(self.metrics):
            metric = metrics[name]
            st.caption(metric.label)
            columns = {column: st.column_config.NumberColumn(label, **_number_options(metric.format))
                       for column, label in (('scenario_value', 'Scenario value'), ('base_value', 'Base value'),
                                             ('absolute_difference', 'Absolute difference'))}
            columns['relative_difference'] = st.column_config.NumberColumn('Relative difference', format='percent')
            section = frame.filter(pl.col('metric') == name).with_columns(pl.lit(metric.label).alias('metric'))
            st.dataframe(section.to_arrow(), column_config=columns, hide_index=True, key=f'{key or self.name}:{index}')


    def report_from_results(self, frame, results, metrics):
        import polars as pl
        from .reports import table_section

        sections = []
        title = self.title or self.name
        for name in self.metrics:
            metric = metrics[name]
            registry = {c: replace(metric, alias=c.replace('_', ' ').title())
                        for c in ('scenario_value', 'base_value', 'absolute_difference')}
            registry['relative_difference'] = replace(metric, alias='Relative difference', format='.1%')
            section = frame.filter(pl.col('metric') == name).with_columns(pl.lit(metric.label).alias('metric'))
            sections.append(table_section(f'{title} — {metric.label}', section, registry))
        return tuple(sections)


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

    def data_requests(self, *, chart=True, query=None):
        return {'kpi': aggregate(query or self.query, self._data_view, (self.metric,))}

    def prepare_data(self, results, metrics):
        return results['kpi']

    def render_from_results(self, frame, results, metrics, *, key=None):
        import streamlit as st
        value = frame[self.metric][0]
        metric = metrics[self.metric]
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

    def report_from_results(self, frame, results, metrics):
        from .reports import ReportSection, formatted
        metric = metrics[self.metric]
        return (ReportSection(self.title or metric.label, 'kpi', formatted(frame[self.metric][0], metric)),)

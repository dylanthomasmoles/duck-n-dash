"""Streamlit orchestration; analytics live in engine.py."""
from dataclasses import dataclass
from .base import BaseDisplay

from .models import Predicate, Control, resolve_controls, naive_datetime
from .views import ViewResults
from .plots import XYPlot, TimeSeriesPlot, OneWayPlot, BarPlot, HistogramPlot, BoxPlot, HeatmapPlot, DoubleLiftPlot
from .displays import DataTable, ScenarioTable, KPICard


Display = BaseDisplay


def _collection(value, item_type, argument):
    if isinstance(value, item_type):
        return (value,)
    try:
        items = tuple(value)
    except TypeError as error:
        raise TypeError(f"{argument} must be a {item_type.__name__} or an iterable of them") from error
    if any(not isinstance(item, item_type) for item in items):
        raise TypeError(f"{argument} must contain only {item_type.__name__} objects")
    return items


@dataclass(frozen=True)
class Filter:
    column: str
    widget: str = "multiselect"
    default: object = None
    label: str | None = None
    options: tuple | None = None
    scope: str | None = None

    def render(self, engine, key):
        import streamlit as st
        label = self.label or self.column.replace("_", " ").title()
        if self.widget in {"selectbox", "multiselect"}:
            options = list(self.options if self.options is not None else engine.filter_options(self.column))
            if self.widget == "multiselect":
                value = st.multiselect(label, options, default=self.default, key=key)
                return Predicate(self.column, "in", tuple(value) if value else None, scope=self.scope)
            index = options.index(self.default) if self.default in options else None
            value = st.selectbox(label, options, index=index, key=key)
            return Predicate(self.column, "eq", value, scope=self.scope)
        if self.widget == "boolean":
            options = [None, True, False]
            value = st.selectbox(label, options, index=options.index(self.default),
                                 format_func=lambda v: "All" if v is None else str(v), key=key)
            return Predicate(self.column, "eq", value, scope=self.scope)
        if self.widget == 'datetime_range':
            from datetime import datetime
            low, high = engine.filter_options(self.column, 'datetime_range')
            if low is None:
                st.caption(f'{label}: no values')
                return Predicate(self.column, 'range', None, scope=self.scope)
            default = self.default if self.default is not None else (low, high)
            st.caption(f'Available range: {low.isoformat(sep=" ")} to {high.isoformat(sep=" ")}')
            left, right = st.columns(2)
            values = []
            for container, suffix, endpoint in ((left, 'min', default[0]), (right, 'max', default[1])):
                initial = endpoint.isoformat(sep=' ') if isinstance(endpoint, datetime) else (str(endpoint) if endpoint is not None else '')
                values.append(container.text_input(f'{label} {"minimum" if suffix == "min" else "maximum"}',
                              value=None if f'{key}:{suffix}' in st.session_state else initial,
                              key=f'{key}:{suffix}'))
            try:
                parsed = tuple(naive_datetime(v.strip()) if v.strip() else None for v in values)
                if all(v is not None for v in parsed) and parsed[0] > parsed[1]:
                    raise ValueError()
            except ValueError:
                st.warning(f'{label}: enter valid timezone-free ISO datetimes with minimum no greater than maximum.')
                return None
            return Predicate(self.column, 'range', parsed, scope=self.scope)
        if self.widget in {"slider", "numeric_range", "date_range"}:
            low, high = engine.filter_options(self.column, "range")
            if low is None:
                st.caption(f"{label}: no values")
                return Predicate(self.column, "range", None, scope=self.scope)
            if self.widget == "numeric_range":
                from decimal import Decimal, InvalidOperation
                default = self.default if self.default is not None else (low, high)
                st.caption(f"Available range: {low:,} to {high:,}")
                left, right = st.columns(2)
                raw_low = left.text_input(f"{label} minimum", value=None if f"{key}:min" in st.session_state else ("" if default[0] is None else str(default[0])), placeholder=str(low), key=f"{key}:min")
                raw_high = right.text_input(f"{label} maximum", value=None if f"{key}:max" in st.session_state else ("" if default[1] is None else str(default[1])), placeholder=str(high), key=f"{key}:max")
                try:
                    values = tuple(Decimal(v.strip()) if v.strip() else None for v in (raw_low, raw_high))
                    if any(v is not None and not v.is_finite() for v in values):
                        raise ValueError()
                    if values[0] is not None and values[1] is not None and values[0] > values[1]:
                        raise ValueError()
                except (InvalidOperation, ValueError):
                    st.warning(f"{label}: enter valid numbers with minimum no greater than maximum.")
                    return None
                return Predicate(self.column, "range", values, scope=self.scope)
            default = self.default if self.default is not None else (low, high)
            if self.widget == "date_range":
                from datetime import datetime
                low = low.date() if isinstance(low, datetime) else low
                high = high.date() if isinstance(high, datetime) else high
                default = tuple(v.date() if isinstance(v, datetime) else v for v in default)
                value = st.date_input(label, value=default, min_value=low, max_value=high, key=key)
                if len(value) != 2:
                    st.warning("Select both range endpoints.")
                    return None
            elif low == high:
                st.caption(f"{label}: {low}")
                value = (low, high)
            else:
                value = st.slider(label, min_value=low, max_value=high, value=None if key in st.session_state else tuple(default), key=key)
            return Predicate(self.column, "range", tuple(value), scope=self.scope)
        raise ValueError(f"Unknown filter widget: {self.widget}")


@dataclass
class FilterGroup:
    name: str
    filters: Filter | list[Filter] | tuple[Filter, ...]
    apply_button: bool = True
    title: str | None = None
    expanded: bool = True

    def __post_init__(self):
        self.filters = _collection(self.filters, Filter, "FilterGroup.filters")

    def render(self, engine, *, key):
        import streamlit as st
        state_key = f"{key}:applied"
        was_cleared = st.session_state.pop(f"{key}:cleared", False)

        def clear():
            for i, f in enumerate(self.filters):
                widget_key = f"{key}:{i}"
                if f.widget == "multiselect":
                    st.session_state[widget_key] = []
                elif f.widget in {"selectbox", "boolean"}:
                    st.session_state[widget_key] = None
                elif f.widget in {"numeric_range", "datetime_range"}:
                    st.session_state[f"{widget_key}:min"] = ""
                    st.session_state[f"{widget_key}:max"] = ""
                else:
                    bounds = engine.filter_options(f.column, "range")
                    if bounds[0] is not None:
                        st.session_state[widget_key] = bounds
            st.session_state[state_key] = ()
            st.session_state[f"{key}:cleared"] = True


        def widgets():
            return tuple(f.render(engine, f"{key}:{i}") for i, f in enumerate(self.filters))

        with st.expander(self.title or self.name, expanded=self.expanded):
            if self.apply_button:
                with st.form(f"{key}:form"):
                    draft = widgets()
                    apply_column, clear_column = st.columns(2)
                    with apply_column:
                        submitted = st.form_submit_button("Apply filters")
                    with clear_column:
                        st.form_submit_button("Clear filters", on_click=clear)
            else:
                draft, submitted = widgets(), True
                st.button("Clear filters", key=f"{key}:clear", on_click=clear)
        if not was_cleared and all(p is not None for p in draft) and (submitted or state_key not in st.session_state):
            st.session_state[state_key] = draft
        return st.session_state.get(state_key, ())


@dataclass
class ControlGroup:
    name: str
    controls: Control | list[Control] | tuple[Control, ...]
    title: str | None = None

    def __post_init__(self):
        self.controls = _collection(self.controls, Control, "ControlGroup.controls")

    def render(self, *, key):
        import streamlit as st
        state_key = f"{key}:applied"
        if state_key not in st.session_state:
            st.session_state[state_key] = {c.name: c.default for c in self.controls}
        st.subheader(self.title or self.name)
        with st.form(f"{key}:form"):
            draft = {}
            for c in self.controls:
                label = c.label or c.name.replace("_", " ").title()
                kwargs = dict(key=f"{key}:{c.name}")
                if c.widget == "selectbox":
                    options = list(c.options or ())
                    value = st.selectbox(label, options, index=options.index(c.default) if c.default in options else None, **kwargs)
                elif c.widget == "multiselect":
                    value = st.multiselect(label, list(c.options or ()), default=c.default, **kwargs)
                elif c.widget == "number":
                    value = st.number_input(label, value=c.default, **kwargs)
                elif c.widget == "text":
                    value = st.text_input(label, value=c.default, **kwargs)
                elif c.widget == "checkbox":
                    value = st.checkbox(label, value=c.default, **kwargs)
                else:
                    raise ValueError(f"Unknown control widget: {c.widget}")
                draft[c.name] = value
            if st.form_submit_button("Apply settings"):
                st.session_state[state_key] = draft
        return st.session_state[state_key]


@dataclass
class PlotGroup:
    """An ordered set of plots laid out in full-width Streamlit rows."""
    name: str
    plots: Display | list[Display] | tuple[Display, ...]
    max_columns: int = 2
    title: str | None = None

    def __post_init__(self):
        self.plots = (self.plots,) if isinstance(self.plots, BaseDisplay) else tuple(self.plots)
        self.validate()

    def validate(self):
        if isinstance(self.max_columns, bool) or not isinstance(self.max_columns, int) or self.max_columns < 1:
            raise ValueError("PlotGroup.max_columns must be a positive integer")
        if any(not isinstance(p, BaseDisplay) for p in self.plots):
            raise TypeError("PlotGroup.plots must contain only supported plot objects; nested groups are not supported")

    def render(self, render_plot, *, selected):
        import streamlit as st
        visible = [plot for plot in self.plots if plot.name in selected]
        if not visible:
            return
        st.subheader(self.title or self.name)
        for start in range(0, len(visible), self.max_columns):
            row = visible[start:start + self.max_columns]
            for column, plot in zip(st.columns(len(row)), row):
                with column:
                    render_plot(plot)


@dataclass(frozen=True)
class Markdown:
    """Page text rendered with Streamlit's Markdown support."""
    text: str

    def __post_init__(self):
        if not isinstance(self.text, str):
            raise TypeError("Markdown.text must be a string")


@dataclass(frozen=True, init=False)
class Row:
    """Place displays and Markdown blocks side by side."""
    items: tuple[BaseDisplay | Markdown, ...]

    def __init__(self, *elements, items=None):
        # Dataclass replacement uses the field name when resolving controls.
        children = elements if items is None else tuple(items)
        if elements and items is not None:
            raise TypeError("Pass Row items either positionally or by keyword")
        if not children:
            raise ValueError("Row requires at least one item")
        if any(not isinstance(item, (BaseDisplay, Markdown)) for item in children):
            raise TypeError("Row items must be displays or Markdown")
        object.__setattr__(self, "items", children)


def _layout_items(item):
    if isinstance(item, Row):
        return item.items
    if isinstance(item, PlotGroup):
        return item.plots
    return (item,)


def _leaf_plots(layout):
    return tuple(child for item in layout for child in _layout_items(item)
                 if isinstance(child, BaseDisplay))


class Dashboard:
    def __init__(self, name, dataset, metrics, *, filters=(), plots=(), layout=None,
                 controls=(), engine_options=None):
        self.name, self.dataset = name, dataset
        self.metrics = tuple(metrics)
        self.filters = _collection(filters, FilterGroup, "Dashboard.filters")
        self.plots = (plots,) if isinstance(plots, PlotGroup) else tuple(plots)
        if layout is not None and self.plots:
            raise ValueError("Pass either Dashboard.layout or Dashboard.plots")
        self.layout = tuple(layout) if layout is not None else None
        self.controls = _collection(controls, ControlGroup, "Dashboard.controls")
        self.engine_options = engine_options or {}
        self.validate()

    @property
    def leaf_plots(self):
        """Plots in author order, regardless of their layout container."""
        return _leaf_plots(self._page_items)

    @property
    def _page_items(self):
        return self.plots if self.layout is None else self.layout

    def validate(self):
        from collections import Counter
        for item in self._page_items:
            if self.layout is None:
                if not isinstance(item, (BaseDisplay, PlotGroup)):
                    raise TypeError("Dashboard.plots must contain BaseDisplay or PlotGroup instances")
            elif not isinstance(item, (BaseDisplay, Markdown, Row, PlotGroup)):
                raise TypeError("Dashboard.layout must contain displays, Markdown, Row, or PlotGroup")
            if isinstance(item, PlotGroup):
                item.validate()
        for kind, definitions in (("filter group", self.filters), ("plot", self.leaf_plots),
                                  ("plot group", tuple(p for p in self._page_items if isinstance(p, PlotGroup))),
                                  ("control group", self.controls),
                                  ("control", tuple(c for g in self.controls for c in g.controls))):
            if any(not isinstance(d.name, str) or not d.name.strip() for d in definitions):
                raise ValueError(f"Every {kind} requires a nonempty name")
            duplicates = sorted(name for name, count in Counter(d.name.strip() for d in definitions).items() if count > 1)
            if duplicates:
                raise ValueError(f"Duplicate {kind} names: {', '.join(duplicates)}. Use a unique name for each {kind}.")

    def render(self):
        self.validate()
        import streamlit as st
        from .engine import DuckDBEngine

        st.title(self.name)
        values = {}
        if self.controls:
            with st.expander("Analysis settings", expanded=False):
                for group in self.controls:
                    values.update(group.render(key=f"{self.name}:control:{group.name}"))
        metrics = resolve_controls(self.metrics, values)
        layout = resolve_controls(self._page_items, values)
        plots = _leaf_plots(layout)

        # Cache per browser session, never share mutable DuckDB connections across viewers.
        resource_key = f"dashboard:{self.name}:engine"
        signature = repr((self.dataset, self.engine_options))
        existing = st.session_state.get(resource_key)
        # A source reload can replace DuckNDash's classes while session_state
        # retains an engine using the previous module globals. Mixing that
        # engine with new metric classes breaks isinstance-based SQL expansion.
        if existing is None or existing[0] != signature or type(existing[1]) is not DuckDBEngine:
            if existing:
                existing[1].close()
            existing = (signature, DuckDBEngine(self.dataset, metrics, **self.engine_options))
            st.session_state[resource_key] = existing
        engine = existing[1]
        engine.set_metrics(metrics)
        refreshed = False
        with st.sidebar:
            if st.button("Refresh data", key=f"{self.name}:refresh"):
                engine.refresh()
                refreshed = True
            applied = tuple(p for group in self.filters for p in group.render(engine, key=f"{self.name}:filter:{group.name}"))
            names = [p.name for p in plots]
            selected = st.multiselect("Displays", names, default=names, key=f"{self.name}:plots")
        view_results = ViewResults(engine, applied)
        from dataclasses import replace
        visible = [p for p in plots if p.name in selected]
        from collections import OrderedDict
        from duckdb import OutOfMemoryException
        failures_key = f'{resource_key}:batch_failures'
        failures = st.session_state.get(failures_key)
        if failures is None or failures[0] is not engine:
            failures = (engine, OrderedDict())
            st.session_state[failures_key] = failures
        failed_batches = failures[1]
        queries, batches, batch_members = {}, {}, {}
        for plot in visible:
            if getattr(plot, '_data_view', None) is not None:
                continue
            if isinstance(plot, (XYPlot, TimeSeriesPlot, KPICard)) or (isinstance(plot, DataTable) and plot.source_plot is None):
                query = plot.query
                queries[plot.name] = query
                effective = replace(query, filters=applied + query.filters)
                batch_key = repr(replace(effective, metrics=()))
                batch_members.setdefault(batch_key, []).append(effective)
                existing_query = batches.get(batch_key)
                batches[batch_key] = replace(effective, metrics=tuple(dict.fromkeys(
                    (existing_query.metrics if existing_query else ()) + effective.metrics)))
        for batch_key, query in batches.items():
            failure_key = (repr(query), repr(engine.metrics))
            if failure_key in failed_batches:
                failed_batches.move_to_end(failure_key)
                continue
            try:
                engine.query(query)
            except OutOfMemoryException:
                # Combining displays is optional: a larger aggregate plan can
                # exceed memory even though every original request succeeds.
                if any(set(member.metrics) == set(query.metrics)
                       for member in batch_members[batch_key]):
                    raise
                failed_batches[failure_key] = None
                while len(failed_batches) > engine.cache_entries:
                    failed_batches.popitem(last=False)
                # Render each original display normally, allowing its own
                # errors to propagate. Avoid repeating this failed batch on rerun.

        def render_plot(plot):
            if getattr(plot, '_data_view', None) is not None:
                plot.render(view_results, key=f"{self.name}:plot:{plot.name}")
                return
            kwargs = {"query": queries[plot.name]} if plot.name in queries else {}
            # Metric scopes select aggregation inputs, never row/distribution
            # populations. Explicit static scoped predicates still fail there.
            filters = applied if getattr(plot, 'supports_scopes', True) else tuple(p for p in applied if p.scope is None)
            plot.render(engine, filters, key=f"{self.name}:plot:{plot.name}", **kwargs)

        def render_item(item):
            if isinstance(item, Markdown):
                st.markdown(item.text)
            else:
                render_plot(item)

        for item in layout:
            if isinstance(item, PlotGroup):
                item.render(render_plot, selected=selected)
            elif isinstance(item, Row):
                visible_items = [child for child in item.items
                                 if isinstance(child, Markdown) or child.name in selected]
                if visible_items:
                    for column, child in zip(st.columns(len(visible_items)), visible_items):
                        with column:
                            render_item(child)
            elif isinstance(item, Markdown) or item.name in selected:
                render_item(item)

        from .reports import snapshot, to_html, filename, state_signature
        # Validate the source version even when there are no visible query displays.
        engine.schema()
        from .theme import current_report_theme
        export_theme = current_report_theme()
        report_key = f"{resource_key}:report"
        report_signature = state_signature((signature, id(engine), engine._version, metrics, layout,
                                            applied, values, selected, export_theme))
        previous = st.session_state.get(report_key)
        if refreshed or (previous and previous[0] != report_signature):
            st.session_state.pop(report_key, None)
        with st.sidebar:
            st.subheader("Export report")
            st.caption("Download an offline HTML report, then open it and choose Print / Save as PDF. Includes complete output tables.")
            if st.button("Generate report", key=f"{self.name}:generate_report", disabled=not selected):
                st.session_state.pop(report_key, None)
                try:
                    with st.spinner("Generating report…"):
                        labels = {(f.column, f.scope): f.label or f.column.replace('_', ' ').title()
                                  for group in self.filters for f in group.filters}
                        settings = {c.label or c.name: values[c.name] for group in self.controls
                                    for c in group.controls if c.name in values}
                        report = snapshot(self.name, layout, selected, engine, applied, settings, labels,
                                          theme=export_theme, view_results=view_results)
                        html = to_html(report).encode('utf-8')
                        st.session_state[report_key] = (report_signature, html)
                except Exception as error:
                    st.error(f"Unable to generate report: {error}")
            saved = st.session_state.get(report_key)
            if saved:
                st.download_button("Download HTML", saved[1], file_name=filename(self.name),
                                   mime="text/html", key=f"{self.name}:download_report")

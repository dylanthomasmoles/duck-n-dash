"""Streamlit orchestration; analytics live in engine.py."""
from dataclasses import dataclass, field
from .base import BaseDisplay

from .models import Predicate, Control, resolve_controls, naive_datetime
from .views import ViewResults, display_filters
from .plots.style import LegendStyle
from .theme import legend_defaults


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
    required: bool = False

    def __post_init__(self):
        if not isinstance(self.required, bool):
            raise TypeError("required must be boolean")
        if self.required and self.widget != "selectbox":
            raise ValueError("required=True is supported only for selectbox filters")
        if self.required and self.options is not None and (
                self.default is None or self.default not in self.options):
            raise ValueError(f"Required filter {self.column!r} needs a default from its configured options")

    @staticmethod
    def _endpoint(value):
        from datetime import datetime
        return value.isoformat(sep=' ') if isinstance(value, datetime) else (str(value) if value is not None else '')

    def _initial(self, engine, applied=None):
        if self.widget in {"selectbox", "multiselect"}:
            options = list(self.options if self.options is not None else engine.filter_options(self.column))
            if self.widget == "multiselect":
                return options, list(self.default or ())
            default = self.default if self.default in options else None
            if self.required and default is None and applied is not None and applied.value in options:
                default = applied.value
            return options, default
        if self.widget == "boolean":
            return [None, True, False], self.default
        kind = 'datetime_range' if self.widget == 'datetime_range' else 'range'
        low, high = engine.filter_options(self.column, kind)
        default = self.default if self.default is not None else (low, high)
        if self.widget == 'date_range':
            from datetime import datetime
            low, high = (v.date() if isinstance(v, datetime) else v for v in (low, high))
            default = tuple(v.date() if isinstance(v, datetime) else v for v in default)
        if self.widget in {'date_range', 'slider'}:
            default = tuple(bound if endpoint is None else endpoint
                            for bound, endpoint in zip((low, high), default))
        return (low, high), default

    def reset(self, state, key, initial):
        choices, default = initial
        if self.widget in {"numeric_range", "datetime_range"}:
            for suffix, value in zip(("min", "max"), default):
                state[f"{key}:{suffix}"] = self._endpoint(value)
        elif self.widget in {"selectbox", "multiselect", "boolean"} or choices[0] is not None:
            state[key] = default if self.widget in {"selectbox", "multiselect", "boolean"} else tuple(default)

    def render(self, engine, key, *, initial=None):
        import streamlit as st
        label = self.label or self.column.replace("_", " ").title()
        options, default = initial if initial is not None else self._initial(engine)
        if self.widget in {"selectbox", "multiselect"}:
            if self.widget == "multiselect":
                value = st.multiselect(label, options, default=None if key in st.session_state else default, key=key)
                return Predicate(self.column, "in", tuple(value) if value else None, scope=self.scope)
            index = options.index(default) if key not in st.session_state and default in options else None
            value = st.selectbox(label, options, index=index, key=key)
            if self.required and (value is None or value not in options):
                return None
            return Predicate(self.column, "eq", value, scope=self.scope)
        if self.widget == "boolean":
            value = st.selectbox(label, options, index=None if key in st.session_state else options.index(default),
                                 format_func=lambda v: "All" if v is None else str(v), key=key)
            return Predicate(self.column, "eq", value, scope=self.scope)
        if self.widget == 'datetime_range':
            low, high = options
            if low is None:
                st.caption(f'{label}: no values')
                return Predicate(self.column, 'range', None, scope=self.scope)
            st.caption(f'Available range: {low.isoformat(sep=" ")} to {high.isoformat(sep=" ")}')
            left, right = st.columns(2)
            values = []
            for container, suffix, endpoint in ((left, 'min', default[0]), (right, 'max', default[1])):
                initial = self._endpoint(endpoint)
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
            low, high = options
            if low is None:
                st.caption(f"{label}: no values")
                return Predicate(self.column, "range", None, scope=self.scope)
            if self.widget == "numeric_range":
                from decimal import Decimal, InvalidOperation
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
            if self.widget == "date_range":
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
        previous = st.session_state.get(state_key, (None,) * len(self.filters))
        if len(previous) != len(self.filters):
            previous = (None,) * len(self.filters)
        initial = tuple(f._initial(engine, old) for f, old in zip(self.filters, previous))

        def reset():
            for i, (f, settings) in enumerate(zip(self.filters, initial)):
                f.reset(st.session_state, f"{key}:{i}", settings)
            st.session_state[f"{key}:reset_pending"] = True

        resetting = st.session_state.pop(f"{key}:reset_pending", False)

        def widgets():
            return tuple(f.render(engine, f"{key}:{i}", initial=settings)
                         for i, (f, settings) in enumerate(zip(self.filters, initial)))

        with st.expander(self.title or self.name, expanded=self.expanded):
            if self.apply_button:
                with st.form(f"{key}:form"):
                    draft = widgets()
                    apply_column, reset_column = st.columns(2)
                    with apply_column:
                        submitted = st.form_submit_button("Apply filters")
                    with reset_column:
                        st.form_submit_button("Reset filters", on_click=reset)
            else:
                draft, submitted = widgets(), True
                st.button("Reset filters", key=f"{key}:reset", on_click=reset)
        if all(p is not None for p in draft) and (resetting or submitted or state_key not in st.session_state):
            st.session_state[state_key] = draft
        applied = list(st.session_state.get(state_key, previous))
        for i, (f, (choices, default), p) in enumerate(zip(self.filters, initial, applied)):
            if f.required and (p is None or p.value is None or p.value not in choices
                               or p != Predicate(f.column, "eq", p.value, scope=f.scope)):
                if default is not None and default in choices:
                    applied[i] = Predicate(f.column, "eq", default, scope=f.scope)
                    st.session_state[state_key] = tuple(applied)
                    continue
                label = f.label or f.column
                if choices:
                    st.error(f"Select a value for required filter {label!r} and apply it, or configure a valid default.")
                else:
                    st.error(f"Required filter {label!r} has no available choices. Check the source data or configure options.")
                st.stop()
        return tuple(p for p in applied if p is not None)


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
    legend: LegendStyle | None = field(default=None, kw_only=True)
    as_subplots: bool = field(default=False, kw_only=True)

    def __post_init__(self):
        self.plots = (self.plots,) if isinstance(self.plots, BaseDisplay) else tuple(self.plots)
        self.validate()

    def validate(self):
        if self.legend is not None and not isinstance(self.legend, LegendStyle):
            raise TypeError("PlotGroup.legend must be a LegendStyle")
        if isinstance(self.max_columns, bool) or not isinstance(self.max_columns, int) or self.max_columns < 1:
            raise ValueError("PlotGroup.max_columns must be a positive integer")
        if not isinstance(self.as_subplots, bool):
            raise TypeError("PlotGroup.as_subplots must be boolean")
        if self.as_subplots:
            from .plots.subplots import validate_members
            validate_members(self.plots)
        elif any(not isinstance(p, BaseDisplay) for p in self.plots):
            raise TypeError("PlotGroup.plots must contain only supported plot objects; nested groups are not supported")

    def subplot_figure(self, selected, resolver, filters):
        from .plots.subplots import compose
        self.validate()
        panels = [(plot, plot.figure_from_results(*resolver.prepare(plot, display_filters(plot, filters))))
                  for plot in self.plots if plot.name in selected]
        return compose(self, panels, resolver.metrics) if panels else None

    def render(self, render_plot, *, selected, resolver=None, filters=(), key=None):
        import streamlit as st
        if self.as_subplots:
            if resolver is None:
                raise TypeError("PlotGroup with as_subplots requires resolved display inputs")
            figure = self.subplot_figure(selected, resolver, filters)
            if figure is not None:
                st.subheader(self.title or self.name)
                st.plotly_chart(figure, key=key)
            return
        visible = [plot for plot in self.plots if plot.name in selected]
        if not visible:
            return
        st.subheader(self.title or self.name)
        with st.container(gap="xsmall"), legend_defaults(self.legend):
            for start in range(0, len(visible), self.max_columns):
                row = visible[start:start + self.max_columns]
                for column, plot in zip(st.columns(len(row), gap="small", wrap=True), row):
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
        from collections import OrderedDict
        failures_key = f'{resource_key}:batch_failures'
        failures = st.session_state.get(failures_key)
        if failures is None or failures[0] is not engine or refreshed:
            failures = (engine, OrderedDict())
            st.session_state[failures_key] = failures
        engine.schema()
        view_results = ViewResults(engine, failures[1])
        view_results.plan((plot for plot in plots if plot.name in selected), applied)

        def render_plot(plot):
            prepared = view_results.prepare(plot, display_filters(plot, applied))
            plot.render_from_results(*prepared, key=f"{self.name}:plot:{plot.name}")

        def render_item(item):
            if isinstance(item, Markdown):
                st.markdown(item.text)
            else:
                render_plot(item)

        for item in layout:
            if isinstance(item, PlotGroup):
                item.render(render_plot, selected=selected, resolver=view_results, filters=applied,
                            key=f"{self.name}:group:{item.name}")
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

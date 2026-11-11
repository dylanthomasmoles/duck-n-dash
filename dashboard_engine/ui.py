"""Streamlit orchestration; analytics live in engine.py."""
from dataclasses import dataclass

from .models import Predicate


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

    def __post_init__(self):
        self.filters = _collection(self.filters, Filter, "FilterGroup.filters")

    def render(self, engine, *, key):
        import streamlit as st
        state_key = f"{key}:applied"
        st.subheader(self.title or self.name)
        was_cleared = st.session_state.pop(f"{key}:cleared", False)

        def clear():
            for i, f in enumerate(self.filters):
                widget_key = f"{key}:{i}"
                if f.widget == "multiselect":
                    st.session_state[widget_key] = []
                elif f.widget in {"selectbox", "boolean"}:
                    st.session_state[widget_key] = None
                elif f.widget == "numeric_range":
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

        if self.apply_button:
            with st.form(f"{key}:form"):
                draft = widgets()
                submitted = st.form_submit_button("Apply filters")
                st.form_submit_button("Clear filters", on_click=clear)
        else:
            draft, submitted = widgets(), True
            st.button("Clear filters", key=f"{key}:clear", on_click=clear)
        if not was_cleared and all(p is not None for p in draft) and (submitted or state_key not in st.session_state):
            st.session_state[state_key] = draft
        return st.session_state.get(state_key, ())


class Dashboard:
    def __init__(self, name, dataset, metrics, *, filters=(), plots=(), engine_options=None):
        self.name, self.dataset = name, dataset
        self.metrics, self.filters, self.plots = tuple(metrics), _collection(filters, FilterGroup, "Dashboard.filters"), tuple(plots)
        self.engine_options = engine_options or {}
        self.validate()

    def validate(self):
        from collections import Counter
        for kind, definitions in (("filter group", self.filters), ("plot", self.plots)):
            if any(not isinstance(d.name, str) or not d.name.strip() for d in definitions):
                raise ValueError(f"Every {kind} requires a nonempty name")
            duplicates = sorted(name for name, count in Counter(d.name.strip() for d in definitions).items() if count > 1)
            if duplicates:
                raise ValueError(f"Duplicate {kind} names: {', '.join(duplicates)}. Use a unique name for each {kind}.")

    def render(self):
        self.validate()
        import streamlit as st
        from .engine import DuckDBEngine

        # Cache per browser session, never share mutable DuckDB connections across viewers.
        resource_key = f"dashboard:{self.name}:engine"
        signature = repr((self.dataset, self.metrics, self.engine_options))
        existing = st.session_state.get(resource_key)
        if existing is None or existing[0] != signature:
            if existing:
                existing[1].close()
            existing = (signature, DuckDBEngine(self.dataset, self.metrics, **self.engine_options))
            st.session_state[resource_key] = existing
        engine = existing[1]
        st.title(self.name)
        with st.sidebar:
            if st.button("Refresh data", key=f"{self.name}:refresh"):
                engine.refresh()
            applied = tuple(p for group in self.filters for p in group.render(engine, key=f"{self.name}:filter:{group.name}"))
            names = [p.name for p in self.plots]
            selected = st.multiselect("Plots", names, default=names, key=f"{self.name}:plots")
        from dataclasses import replace
        from .plots import XYPlot
        visible = [p for p in self.plots if p.name in selected]
        queries, batches = {}, {}
        for plot in visible:
            if isinstance(plot, XYPlot):
                query = plot.resolve_query(key=f"{self.name}:plot:{plot.name}")
                queries[plot.name] = query
                effective = replace(query, filters=applied + query.filters)
                batch_key = repr(replace(effective, metrics=()))
                existing_query = batches.get(batch_key)
                batches[batch_key] = replace(effective, metrics=tuple(dict.fromkeys(
                    (existing_query.metrics if existing_query else ()) + effective.metrics)))
        for query in batches.values():
            engine.query(query)
        for plot in visible:
            kwargs = {"query": queries[plot.name]} if isinstance(plot, XYPlot) else {}
            plot.render(engine, applied, key=f"{self.name}:plot:{plot.name}", **kwargs)

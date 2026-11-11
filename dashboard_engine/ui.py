"""Streamlit orchestration; analytics live in engine.py."""
from dataclasses import dataclass

from .models import Predicate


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
        label = self.label or self.column
        if self.widget in {"selectbox", "multiselect"}:
            options = list(self.options if self.options is not None else engine.filter_options(self.column))
            if self.widget == "multiselect":
                value = st.multiselect(label, options, default=options if self.default is None else self.default, key=key)
                return Predicate(self.column, "in", tuple(value), scope=self.scope)
            index = options.index(self.default) if self.default in options else None
            value = st.selectbox(label, options, index=index, key=key)
            return Predicate(self.column, "eq", value, scope=self.scope)
        if self.widget == "boolean":
            options = [None, True, False]
            value = st.selectbox(label, options, index=options.index(self.default),
                                 format_func=lambda v: "All" if v is None else str(v), key=key)
            return Predicate(self.column, "eq", value, scope=self.scope)
        if self.widget in {"numeric_range", "date_range"}:
            low, high = engine.filter_options(self.column, "range")
            if low is None:
                st.caption(f"{label}: no values")
                return Predicate(self.column, "range", None, scope=self.scope)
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
                value = st.slider(label, min_value=low, max_value=high, value=tuple(default), key=key)
            return Predicate(self.column, "range", tuple(value), scope=self.scope)
        raise ValueError(f"Unknown filter widget: {self.widget}")


@dataclass
class FilterGroup:
    name: str
    filters: tuple[Filter, ...]
    apply_button: bool = True
    title: str | None = None

    def render(self, engine, *, key):
        import streamlit as st
        state_key = f"{key}:applied"
        st.subheader(self.title or self.name)

        def widgets():
            return tuple(f.render(engine, f"{key}:{i}") for i, f in enumerate(self.filters))

        if self.apply_button:
            with st.form(f"{key}:form"):
                draft = widgets()
                submitted = st.form_submit_button("Apply filters")
        else:
            draft, submitted = widgets(), True
        if all(p is not None for p in draft) and (submitted or state_key not in st.session_state):
            st.session_state[state_key] = draft
        return st.session_state.get(state_key, ())


class Dashboard:
    def __init__(self, name, dataset, metrics, *, filters=(), plots=(), engine_options=None):
        self.name, self.dataset = name, dataset
        self.metrics, self.filters, self.plots = tuple(metrics), tuple(filters), tuple(plots)
        self.engine_options = engine_options or {}
        for definitions in (self.filters, self.plots):
            if len({d.name for d in definitions}) != len(definitions):
                raise ValueError("Group and plot names must be unique within their collection")

    def render(self):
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
        for plot in self.plots:
            if plot.name in selected:
                plot.render(engine, applied, key=f"{self.name}:plot:{plot.name}")

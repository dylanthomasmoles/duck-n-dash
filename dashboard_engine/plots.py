"""Plotly templates accepting already aggregated Polars results."""
from dataclasses import dataclass, replace
from typing import Callable

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .models import BinSpec, QuerySpec


@dataclass
class XYPlot:
    name: str
    query: QuerySpec
    title: str | None = None
    controls: bool = False
    customise: Callable | None = None

    def figure(self, engine, filters=(), *, query=None):
        query = query or self.query
        query = replace(query, filters=tuple(filters) + query.filters)
        frame = engine.query(query)
        fig = go.Figure()
        x = query.x or engine.dataset.time_column
        if not x:
            raise ValueError("XYPlot requires an x column or dataset time_column")
        groups = frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): frame}
        for group, data in groups.items():
            suffix = " · ".join("Missing" if v is None else str(v) for v in group)
            for name in query.metrics:
                metric = engine.metrics[name]
                fig.add_scatter(x=data[x], y=data[name], mode="lines+markers", connectgaps=False,
                                name=metric.label + (f" · {suffix}" if suffix else ""),
                                hovertemplate=("%{x}<br>%{y:" + metric.format + "}<extra>%{fullData.name}</extra>") if metric.format else None)
        fig.update_layout(title=self.title or self.name, xaxis_title=x,
                          legend=dict(orientation="h"))
        if len(query.metrics) == 1 and engine.metrics[query.metrics[0]].format:
            fig.update_yaxes(tickformat=engine.metrics[query.metrics[0]].format)
        if self.customise:
            self.customise(fig)
        return fig

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        query = self.query
        if self.controls:
            with st.expander(f"{self.title or self.name} settings"):
                grains = ["daily", "weekly", "monthly", "annually"]
                grain = st.selectbox("Time grain", grains, index=grains.index(query.grain) if query.grain in grains else 0, key=f"{key}:grain")
                days = st.number_input("Rolling window (calendar days; 0 disables)", min_value=0,
                                       value=query.rolling_days or 0, key=f"{key}:rolling")
                query = replace(query, grain=grain, rolling_days=int(days) or None)
        st.plotly_chart(self.figure(engine, filters, query=query), key=key or self.name)


@dataclass
class OneWayPlot:
    name: str
    factor: str
    bar: str
    lines: tuple[str, ...] = ()
    bins: BinSpec | None = None
    levels: tuple | None = None
    max_categories: int = 20
    show_other: bool = True
    title: str | None = None
    customise: Callable | None = None
    other_control: bool = False

    def figure(self, engine, filters=(), *, show_other=None):
        frame = engine.one_way(self.factor, self.bar, self.lines, filters=filters,
                               bins=self.bins, levels=self.levels,
                               max_categories=self.max_categories,
                               show_other=self.show_other if show_other is None else show_other)
        # Separate internal identity from labels so a real category named Other is retained.
        x = ["Other" if r['is_other'] else ("Missing" if r['category'] is None else str(r['category'])) for r in frame.to_dicts()]
        keys = [f"category:{i}" for i in range(len(x))]
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        bar = engine.metrics[self.bar]
        fig.add_trace(go.Bar(x=keys, y=frame[self.bar], name=bar.label, opacity=.35,
                            customdata=x, hovertemplate="%{customdata}<br>%{y" +
                            (":" + bar.format if bar.format else "") + "}<extra>%{fullData.name}</extra>"), secondary_y=False)
        for name in self.lines:
            metric = engine.metrics[name]
            fig.add_trace(go.Scatter(x=keys, y=frame[name], name=engine.metrics[name].label,
                                    mode="lines+markers", connectgaps=False, customdata=x,
                                    hovertemplate="%{customdata}<br>%{y" +
                                    (":" + metric.format if metric.format else "") + "}<extra>%{fullData.name}</extra>"), secondary_y=True)
        fig.update_xaxes(title=self.factor, type="category", tickmode="array", tickvals=keys, ticktext=x)
        fig.update_yaxes(title_text=bar.label, tickformat=bar.format, secondary_y=False)
        if self.lines:
            line = engine.metrics[self.lines[0]]
            fig.update_yaxes(title_text=" / ".join(engine.metrics[m].label for m in self.lines),
                             tickformat=line.format, secondary_y=True)
        fig.update_layout(title=self.title or self.name, legend=dict(orientation="h"))
        if self.customise:
            self.customise(fig)
        return fig

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        show = self.show_other
        if self.other_control:
            show = st.checkbox("Show Other", value=show, key=f"{key}:other")
        st.plotly_chart(self.figure(engine, filters, show_other=show), key=key or self.name)

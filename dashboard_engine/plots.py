"""Plotly templates accepting already aggregated Polars results."""
from dataclasses import dataclass, replace
from typing import Callable

import plotly.graph_objects as go
from plotly.subplots import make_subplots
from plotly.colors import qualitative

from .models import BinSpec, Predicate, QuerySpec, Control
from datetime import date


def _metric_names(value, *, required=False):
    names = (value,) if isinstance(value, str) else tuple(value)
    if (required and not names) or len(set(names)) != len(names) or any(not isinstance(n, str) or not n for n in names):
        raise ValueError("Expected unique metric names" + (" (at least one)" if required else ""))
    return names


def _layout(figure, title):
    """Shared Plotly defaults; each wrapper owns its own figure and data preparation."""
    figure.update_layout(title=title, legend=dict(orientation="h", y=-.3, yanchor="top"),
                         margin=dict(b=160), height=550)
    figure.update_xaxes(automargin=True, title_standoff=20)
    figure.update_yaxes(automargin=True)


def _xy_figure_from_data(plot, frame, metrics, *, query=None, x=None):
    """Build a figure from precomputed Polars data; no queries are executed."""
    query = query or plot.query
    fig = go.Figure()
    x = x or query.x
    if not x:
        raise ValueError("Plot requires an x column or dataset time_column")
    groups = frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): frame}
    for group, data in groups.items():
        suffix = " · ".join("Missing" if v is None else str(v) for v in group)
        for name in query.metrics:
            metric = metrics[name]
            fig.add_scatter(x=data[x], y=data[name], mode="lines+markers", connectgaps=False,
                            name=metric.label + (f" · {suffix}" if suffix else ""),
                            hovertemplate=("%{x}<br>%{y:" + metric.format + "}<extra>%{fullData.name}</extra>") if metric.format else None)
    fig.update_xaxes(title=x)
    if len(query.metrics) == 1 and metrics[query.metrics[0]].format:
        fig.update_yaxes(tickformat=metrics[query.metrics[0]].format)
    _layout(fig, plot.title or plot.name)
    if plot.customise:
        plot.customise(fig)
    return fig


@dataclass
class TimeSeriesPlot:
    name: str
    x: str | None = None
    y: tuple[str, ...] | str = ()
    grain: str | Control = "daily"
    group_by: tuple[str, ...] = ()
    filters: tuple[Predicate, ...] = ()
    start: date | None = None
    end: date | None = None
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        self.y = _metric_names(self.y, required=True)
        if not isinstance(self.grain, Control):
            if self.grain == "overall":
                raise ValueError("TimeSeriesPlot requires a calendar grain; use XYPlot for overall aggregation")
            self.query  # validate concrete settings

    @property
    def query(self):
        """Internal data request; callers configure x/y and aggregation settings directly."""
        return QuerySpec(metrics=self.y, x=self.x, grain=self.grain, group_by=tuple(self.group_by),
                         filters=tuple(self.filters), start=self.start, end=self.end)

    def figure(self, engine, filters=(), *, query=None):
        query = query or self.query
        query = replace(query, filters=tuple(filters) + query.filters)
        frame = engine.query(query)
        return self.figure_from_data(frame, engine.metrics, query=query,
                                     x=query.x or engine.dataset.time_column)

    def figure_from_data(self, frame, metrics, *, query=None, x=None):
        """Build from aggregated data without executing queries."""
        return _xy_figure_from_data(self, frame, metrics, query=query, x=x)

    def render(self, engine, filters=(), *, key=None, query=None):
        import streamlit as st
        query = query or self.query
        st.plotly_chart(self.figure(engine, filters, query=query), key=key or self.name)


@dataclass
class XYPlot:
    """Aggregate metrics by an explicit, non-calendar-bucketed x axis."""
    name: str
    x: str
    y: tuple[str, ...] | str = ()
    group_by: tuple[str, ...] = ()
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        if not self.x:
            raise ValueError("XYPlot requires an explicit x column")
        self.y = _metric_names(self.y, required=True)
        self.query

    @property
    def query(self):
        return QuerySpec(metrics=self.y, x=self.x, group_by=tuple(self.group_by),
                         filters=tuple(self.filters))

    def figure(self, engine, filters=(), *, query=None):
        query = query or self.query
        query = replace(query, filters=tuple(filters) + query.filters)
        frame = engine.query(query)
        return self.figure_from_data(frame, engine.metrics, query=query,
                                     x=query.x or engine.dataset.time_column)

    def figure_from_data(self, frame, metrics, *, query=None, x=None):
        """Build from aggregated data without executing queries."""
        return _xy_figure_from_data(self, frame, metrics, query=query, x=x)

    def render(self, engine, filters=(), *, key=None, query=None):
        import streamlit as st
        query = query or self.query
        st.plotly_chart(self.figure(engine, filters, query=query), key=key or self.name)



@dataclass
class OneWayPlot:
    name: str
    x: str
    bar: str
    y: tuple[str, ...] | str = ()
    bins: BinSpec | None = None
    levels: tuple | None = None
    max_categories: int = 20
    show_other: bool = True
    title: str | None = None
    customise: Callable | None = None
    other_control: bool = False
    group_by: tuple[str, ...] | str = ()
    shared_bars: bool = False

    def __post_init__(self):
        self.y = _metric_names(self.y)
        self.group_by = (self.group_by,) if isinstance(self.group_by, str) else tuple(self.group_by)

    def figure(self, engine, filters=(), *, show_other=None):
        frame = engine.one_way(self.x, self.bar, self.y, filters=filters,
                               bins=self.bins, levels=self.levels, group_by=self.group_by,
                               max_categories=self.max_categories,
                               show_other=self.show_other if show_other is None else show_other)
        bar_frame = None
        if self.shared_bars and self.group_by:
            bar_frame = engine.one_way(self.x, self.bar, filters=filters,
                                       bins=self.bins, levels=self.levels,
                                       max_categories=self.max_categories,
                                       show_other=self.show_other if show_other is None else show_other)
        return self.figure_from_data(frame, engine.metrics, bar_frame=bar_frame)

    def figure_from_data(self, frame, metrics, *, bar_frame=None):
        """Build from engine.one_way() output: category, is_other, and metric columns."""
        # Use shared category identities so sparse groups align, and real Other remains distinct.
        categories = list(dict.fromkeys((row['category'], row['is_other']) for row in frame.to_dicts()))
        x = ["Other" if other else ("Missing" if category is None else str(category)) for category, other in categories]
        keys = [f"category:{i}" for i in range(len(x))]
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        bar = metrics[self.bar]
        shared = self.shared_bars and bool(self.group_by)
        if shared:
            if bar_frame is None:
                raise ValueError("Shared bars require an ungrouped bar_frame from engine.one_way()")
            pooled_rows = bar_frame.to_dicts()
            pooled = {(r['category'], r['is_other']): r[self.bar] for r in pooled_rows}
            if len(pooled) != len(pooled_rows):
                raise ValueError("bar_frame must have one row per category")
            fig.add_trace(go.Bar(x=keys, y=[pooled.get(category) for category in categories],
                                name=f"{bar.label} · Overall", opacity=.35, marker_color="#808080",
                                legendgroup="overall", offsetgroup="overall", customdata=x,
                                hovertemplate="%{customdata}<br>%{y" +
                                (":" + bar.format if bar.format else "") + "}<extra>%{fullData.name}</extra>"), secondary_y=False)
        groups = frame.partition_by(list(self.group_by), as_dict=True) if self.group_by else {(): frame}
        dashes = ("solid", "dash", "dot", "dashdot", "longdash", "longdashdot")
        for index, (group, data) in enumerate(groups.items()):
            suffix = " · ".join(f"{column}={'Missing' if value is None else value}" for column, value in zip(self.group_by, group))
            legendgroup = f"group:{index}"
            colour = qualitative.Plotly[index % len(qualitative.Plotly)] if self.group_by else None
            rows = {(r['category'], r['is_other']): r for r in data.to_dicts()}
            def values(metric):
                return [rows.get(category, {}).get(metric) for category in categories]
            def label(metric):
                return metric.label + (f" · {suffix}" if suffix else "")
            def hover(metric):
                return "%{customdata}<br>%{y" + (":" + metric.format if metric.format else "") + "}<extra>%{fullData.name}</extra>"
            if not shared:
                fig.add_trace(go.Bar(x=keys, y=values(self.bar), name=label(bar), opacity=.35,
                                    marker_color=colour, legendgroup=legendgroup, offsetgroup=legendgroup,
                                    customdata=x, hovertemplate=hover(bar)), secondary_y=False)
            for metric_index, name in enumerate(self.y):
                metric = metrics[name]
                fig.add_trace(go.Scatter(x=keys, y=values(name), name=label(metric),
                                        line=dict(color=colour, dash=dashes[metric_index % len(dashes)]),
                                        legendgroup=legendgroup, mode="lines+markers", connectgaps=False,
                                        customdata=x, hovertemplate=hover(metric)), secondary_y=True)
        fig.update_layout(barmode="group")
        fig.update_xaxes(title=self.x, type="category", tickmode="array", tickvals=keys, ticktext=x)
        fig.update_yaxes(title_text=bar.label, tickformat=bar.format, secondary_y=False)
        if self.y:
            line = metrics[self.y[0]]
            fig.update_yaxes(title_text=" / ".join(metrics[m].label for m in self.y),
                             tickformat=line.format, secondary_y=True)
        _layout(fig, self.title or self.name)
        if self.customise:
            self.customise(fig)
        return fig

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        show = self.show_other
        if self.other_control:
            show = st.checkbox("Show Other", value=show, key=f"{key}:other")
        st.plotly_chart(self.figure(engine, filters, show_other=show), key=key or self.name)


def _group_columns(value):
    columns = (value,) if isinstance(value, str) else tuple(value)
    if len(set(columns)) != len(columns) or any(not isinstance(c, str) or not c for c in columns):
        raise ValueError("Expected unique grouping column names")
    return columns


def _group_label(group, columns, fallback):
    return ' · '.join(f"{column}={'Missing' if value is None else value}"
                      for column, value in zip(columns, group)) or fallback


def _grouped_frames(frame, columns):
    return frame.partition_by(list(columns), as_dict=True) if columns else ({(): frame} if frame.height else {})


def _ordered_groups(*group_maps):
    groups = set().union(*(mapping.keys() for mapping in group_maps))
    return sorted(groups, key=lambda group: tuple((value is None, value) for value in group))


def _box_traces(frame, columns, groups, fallback, *, showlegend=True):
    """Use Plotly's precomputed horizontal-box signature; never attach samples."""
    summaries = _grouped_frames(frame, columns)
    for index, group in enumerate(groups):
        if group not in summaries:
            continue
        summary = summaries[group].row(0, named=True)
        label = _group_label(group, columns, fallback)
        yield go.Box(
            name=label, orientation='h', y=[f'group:{index}'],
            q1=[summary['q1']], median=[summary['median']], q3=[summary['q3']],
            lowerfence=[summary['lower_fence']], upperfence=[summary['upper_fence']],
            boxpoints=False, marker_color=qualitative.Plotly[index % len(qualitative.Plotly)],
            legendgroup=f'group:{index}', showlegend=showlegend,
            customdata=[[summary[c] for c in ('count', 'q1', 'median', 'q3', 'lower_fence', 'upper_fence')]],
            hovertemplate=('%{fullData.name}<br>Count: %{customdata[0]}'
                           '<br>Q1: %{customdata[1]}<br>Median: %{customdata[2]}<br>Q3: %{customdata[3]}'
                           '<br>Whiskers: %{customdata[4]}–%{customdata[5]}<extra></extra>'),
        )


def _box_axis(figure, groups, columns, fallback, **subplot):
    figure.update_yaxes(type='category', tickmode='array',
                        tickvals=[f'group:{i}' for i in range(len(groups))],
                        ticktext=[_group_label(group, columns, fallback) for group in groups],
                        **subplot)


@dataclass
class BarPlot:
    name: str
    x: str
    y: str
    bins: BinSpec | None = None
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    levels: tuple | None = None
    max_categories: int = 20
    show_other: bool = True
    stacked: bool = False
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        if not isinstance(self.y, str) or not self.y:
            raise ValueError("BarPlot requires one metric name as y")
        self.group_by = _group_columns(self.group_by)

    def figure(self, engine, filters=()):
        frame = engine.one_way(self.x, self.y, filters=tuple(filters) + tuple(self.filters),
                               bins=self.bins, group_by=self.group_by, levels=self.levels,
                               max_categories=self.max_categories, show_other=self.show_other)
        return self.figure_from_data(frame, engine.metrics)

    def figure_from_data(self, frame, metrics):
        categories = list(dict.fromkeys((r['category'], r['is_other']) for r in frame.to_dicts()))
        labels = ['Other' if other else ('Missing' if value is None else str(value))
                  for value, other in categories]
        keys = [f'category:{i}' for i in range(len(categories))]
        metric = metrics[self.y]
        figure = go.Figure()
        partitions = _grouped_frames(frame, self.group_by)
        for index, group in enumerate(_ordered_groups(partitions)):
            rows = {(r['category'], r['is_other']): r[self.y] for r in partitions[group].to_dicts()}
            figure.add_bar(x=keys, y=[rows.get(category) for category in categories],
                           name=_group_label(group, self.group_by, metric.label),
                           marker_color=qualitative.Plotly[index % len(qualitative.Plotly)],
                           offsetgroup='stack' if self.stacked else f'group:{index}',
                           legendgroup=f'group:{index}', customdata=labels,
                           hovertemplate='%{customdata}<br>%{y' + (':' + metric.format if metric.format else '') + '}<extra>%{fullData.name}</extra>')
        figure.update_layout(barmode='relative' if self.stacked else 'group')
        figure.update_xaxes(title=self.x, type='category', tickmode='array', tickvals=keys, ticktext=labels)
        figure.update_yaxes(title=metric.label, tickformat=metric.format)
        _layout(figure, self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)


@dataclass
class HistogramPlot:
    name: str
    x: str
    bins: BinSpec = BinSpec(n=10)
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    stacked: bool = False
    normalization: str = 'count'
    marginal: str | None = None
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        self.group_by = _group_columns(self.group_by)
        if self.normalization not in ('count', 'probability_density'):
            raise ValueError("Histogram normalization must be count or probability_density")
        if self.marginal not in (None, 'box'):
            raise ValueError("Histogram marginal must be None or box")

    def figure(self, engine, filters=()):
        filters = tuple(filters) + tuple(self.filters)
        frame = engine.histogram(self.x, filters=filters, bins=self.bins, group_by=self.group_by)
        boxes = engine.box_summary(self.x, filters=filters, group_by=self.group_by) if self.marginal else None
        return self.figure_from_data(frame, box_frame=boxes)

    def figure_from_data(self, frame, metrics=None, *, box_frame=None):
        if self.marginal and box_frame is None:
            raise ValueError("Histogram box margins require a separate box_frame")
        figure = (make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[.22, .78],
                                 vertical_spacing=.04) if self.marginal else go.Figure())
        partitions = _grouped_frames(frame, self.group_by)
        boxes = _grouped_frames(box_frame, self.group_by) if self.marginal else {}
        groups = _ordered_groups(partitions, boxes)
        for index, group in enumerate(groups):
            if group not in partitions:
                continue
            data = partitions[group].sort('bin_index')
            left, right, counts = data['bin_left'].to_list(), data['bin_right'].to_list(), data['count'].to_list()
            widths = [r - l for l, r in zip(left, right)]
            total = sum(counts)
            density = [count / (total * width) if total else 0 for count, width in zip(counts, widths)]
            trace = go.Bar(x=[l + width / 2 for l, width in zip(left, widths)], width=widths,
                           y=density if self.normalization == 'probability_density' else counts,
                           name=_group_label(group, self.group_by, self.x),
                           marker_color=qualitative.Plotly[index % len(qualitative.Plotly)],
                           opacity=1 if self.stacked else .5, legendgroup=f'group:{index}',
                           offsetgroup='distribution',
                           customdata=[[l, r, count, d, ']' if i == len(left)-1 else ')']
                                       for i, (l, r, count, d) in enumerate(zip(left, right, counts, density))],
                           hovertemplate='[%{customdata[0]}, %{customdata[1]}%{customdata[4]}<br>Count: %{customdata[2]}' +
                               ('<br>Density: %{customdata[3]}' if self.normalization == 'probability_density' else '') + '<extra>%{fullData.name}</extra>')
            if self.marginal:
                figure.add_trace(trace, row=2, col=1)
            else:
                figure.add_trace(trace)
        if self.marginal:
            for trace in _box_traces(box_frame, self.group_by, groups, self.x):
                # Groups without displayed histogram observations still have a box legend.
                trace.showlegend = trace.legendgroup not in {t.legendgroup for t in figure.data}
                figure.add_trace(trace, row=1, col=1)
            _box_axis(figure, groups, self.group_by, self.x, row=1, col=1)
            values = frame['bin_left'].to_list() + frame['bin_right'].to_list()
            for column in ('lower_fence', 'upper_fence', 'q1', 'q3'):
                values.extend(box_frame[column].to_list())
            if values:
                low, high = min(values), max(values)
                pad = (high - low) * .03 if high > low else .5
                figure.update_xaxes(range=[low-pad, high+pad])
            figure.update_xaxes(type='linear')
            figure.update_xaxes(title=self.x, row=2, col=1)
            figure.update_yaxes(title='Probability density' if self.normalization == 'probability_density' else 'Count', row=2, col=1)
        else:
            figure.update_xaxes(title=self.x, type='linear')
            figure.update_yaxes(title='Probability density' if self.normalization == 'probability_density' else 'Count')
        figure.update_layout(barmode='stack' if self.stacked else 'overlay', bargap=0,
                             legend_groupclick='togglegroup')
        _layout(figure, self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)


@dataclass
class BoxPlot:
    name: str
    x: str
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        self.group_by = _group_columns(self.group_by)

    def figure(self, engine, filters=()):
        frame = engine.box_summary(self.x, filters=tuple(filters) + tuple(self.filters), group_by=self.group_by)
        return self.figure_from_data(frame)

    def figure_from_data(self, frame, metrics=None):
        partitions = _grouped_frames(frame, self.group_by)
        groups = _ordered_groups(partitions)
        figure = go.Figure(list(_box_traces(frame, self.group_by, groups, self.x)))
        _box_axis(figure, groups, self.group_by, self.x)
        figure.update_xaxes(title=self.x, type='linear')
        _layout(figure, self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)

"""Plotly templates accepting already aggregated Polars results."""
from dataclasses import dataclass, replace
from typing import Callable

import plotly.graph_objects as go
from plotly.subplots import make_subplots
from plotly.colors import qualitative

from .models import BinSpec, Predicate, QuerySpec, Control, DateAnnotation, DatetimeAnnotation, time_bound_ns, ns_iso
from datetime import date, datetime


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


def _xy_figure_from_data(plot, frame, metrics, *, query=None, x=None, apply_customise=True):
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
            index = len(fig.data)
            fig.add_scatter(line=dict(color=qualitative.Plotly[index % len(qualitative.Plotly)]),
                            legendgroup=f'series:{index}', x=data[x], y=data[name], mode="lines+markers", connectgaps=False,
                            name=metric.label + (f" · {suffix}" if suffix else ""),
                            hovertemplate=("%{x}<br>%{y:" + metric.format + "}<extra>%{fullData.name}</extra>") if metric.format else None)
    fig.update_xaxes(title=x)
    if len(query.metrics) == 1 and metrics[query.metrics[0]].format:
        fig.update_yaxes(tickformat=metrics[query.metrics[0]].format)
    _layout(fig, plot.title or plot.name)
    if apply_customise and plot.customise:
        plot.customise(fig)
    return fig


@dataclass
class TimeSeriesPlot:
    name: str
    x: str | None = None
    y: tuple[str, ...] | str = ()
    grain: str | Control = "daily"
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    start: date | datetime | None = None
    end: date | datetime | None = None
    title: str | None = None
    customise: Callable | None = None
    annotations: tuple[DateAnnotation | DatetimeAnnotation, ...] = ()
    average_lines: bool = False

    def __post_init__(self):
        if isinstance(self.annotations, (DateAnnotation, DatetimeAnnotation)):
            self.annotations = (self.annotations,)
        else:
            self.annotations = tuple(self.annotations)
        if any(not isinstance(a, (DateAnnotation, DatetimeAnnotation)) for a in self.annotations):
            raise TypeError('Annotations must be DateAnnotation or DatetimeAnnotation objects')
        self.y = _metric_names(self.y, required=True)
        self.group_by = _group_columns(self.group_by)
        if not isinstance(self.grain, Control):
            if self.grain == "overall":
                raise ValueError("TimeSeriesPlot requires a calendar grain; use XYPlot for overall aggregation")
            self.query  # validate concrete settings

    @property
    def query(self):
        """Internal data request; callers configure x/y and aggregation settings directly."""
        return QuerySpec(metrics=self.y, x=self.x, grain=self.grain, group_by=tuple(self.group_by),
                         filters=tuple(self.filters), start=self.start, end=self.end)

    def data(self, engine, filters=(), *, query=None):
        query = query or self.query
        return engine.query(replace(query, filters=tuple(filters) + query.filters))

    def figure(self, engine, filters=(), *, query=None):
        query = query or self.query
        effective = replace(query, filters=tuple(filters) + query.filters)
        frame = self.data(engine, filters, query=query)
        average = engine.time_series_averages(effective) if self.average_lines else None
        bounds = engine.time_series_bounds(effective) if self.annotations else None
        return self.figure_from_data(frame, engine.metrics, query=query,
                                     x=query.x or engine.dataset.time_column,
                                     average_frame=average, reporting_bounds=bounds)

    def figure_from_data(self, frame, metrics, *, query=None, x=None, average_frame=None, reporting_bounds=None):
        query = query or self.query
        x = x or query.x
        if self.average_lines and average_frame is None:
            raise ValueError('average_frame is required when average_lines is enabled')
        figure = _xy_figure_from_data(self, frame, metrics, query=query, x=x, apply_customise=False)
        if self.average_lines:
            groups = frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): frame}
            references = average_frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): average_frame}
            index = 0
            for group, data in groups.items():
                reference = references.get(group)
                for name in query.metrics:
                    primary = figure.data[index]
                    index += 1
                    if reference is None or not reference.height:
                        continue
                    value = reference[name][0]
                    points = data.filter(data[name].is_not_null())
                    if value is None or not points.height:
                        continue
                    try:
                        label = format(value, metrics[name].format) if metrics[name].format else str(value)
                    except ValueError:
                        label = str(value)
                    coordinates = [points[x][0], points[x][-1]] if points.height > 1 else [points[x][0]]
                    figure.add_scatter(x=coordinates, y=[value]*len(coordinates),
                                       mode='lines+text' if len(coordinates)>1 else 'text',
                                       text=['', label] if len(coordinates)>1 else [label],
                                       texttemplate=(['', '%{y' + (':' + metrics[name].format if metrics[name].format else '') + '}']
                                                     if len(coordinates)>1 else ['%{y' + (':' + metrics[name].format if metrics[name].format else '') + '}']),
                                       textposition='top right', line=dict(color=primary.line.color, dash='solid'),
                                       textfont=dict(color=primary.line.color),
                                       legendgroup=primary.legendgroup, showlegend=False,
                                       name=f'{primary.name} · reference', hoverinfo='skip')
            figure.update_layout(legend_groupclick='togglegroup')
        if self.annotations and frame.height:
            bounds = [time_bound_ns(v, upper=i == 1) if v is not None and not isinstance(v, int) else v
                      for i, v in enumerate(reporting_bounds)] if reporting_bounds is not None else [None, None]
            lows, highs = [], []
            if query.start is not None:
                lows.append(time_bound_ns(query.start))
            if query.end is not None:
                highs.append(time_bound_ns(query.end, upper=True))
            for predicate in query.filters:
                if predicate.scope is None and predicate.column == x and predicate.operator == 'range' and predicate.value is not None:
                    lo, hi = predicate.value
                    if lo is not None:
                        lows.append(time_bound_ns(lo))
                    if hi is not None:
                        highs.append(time_bound_ns(hi, upper=True))
            if bounds[0] is None:
                bounds[0] = max(lows) if lows else time_bound_ns(frame[x].min())
            if bounds[1] is None:
                bounds[1] = min(highs) if highs else time_bound_ns(frame[x].max(), upper=True)
            combined = {}
            for annotation in self.annotations:
                coordinate = time_bound_ns(annotation.at)
                if bounds[0] <= coordinate <= bounds[1]:
                    combined.setdefault(coordinate, []).append(annotation.text)
            for coordinate, labels in combined.items():
                at = ns_iso(coordinate)
                figure.add_shape(type='line', x0=at, x1=at, y0=0, y1=1,
                                 xref='x', yref='paper', line=dict(color='#808080', dash='dash'))
                figure.add_annotation(x=at, y=1.04, xref='x', yref='paper', text='<br>'.join(labels),
                                      showarrow=False, font=dict(color='#808080'))
            figure.update_xaxes(range=[ns_iso(min(bounds[0], time_bound_ns(frame[x].min()))),
                                       ns_iso(max(bounds[1], time_bound_ns(frame[x].max())))])
        if self.annotations or self.average_lines:
            figure.update_layout(margin=dict(t=110, r=120))
        if self.customise:
            self.customise(figure)
        return figure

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

    def data(self, engine, filters=(), *, query=None):
        query = query or self.query
        return engine.query(replace(query, filters=tuple(filters) + query.filters))

    def figure(self, engine, filters=(), *, query=None):
        query = query or self.query
        return self.figure_from_data(self.data(engine, filters, query=query), engine.metrics, query=query,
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
    display_others: bool | Control = True
    title: str | None = None
    customise: Callable | None = None
    group_by: tuple[str, ...] | str = ()
    shared_bars: bool = False

    def __post_init__(self):
        self.y = _metric_names(self.y)
        self.group_by = (self.group_by,) if isinstance(self.group_by, str) else tuple(self.group_by)

    def data(self, engine, filters=(), *, display_others=None):
        return engine.one_way(self.x, self.bar, self.y, filters=filters,
                              bins=self.bins, levels=self.levels, group_by=self.group_by,
                              max_categories=self.max_categories,
                              show_other=self.display_others if display_others is None else display_others)

    def figure(self, engine, filters=(), *, display_others=None):
        frame = self.data(engine, filters, display_others=display_others)
        bar_frame = None
        if self.shared_bars and self.group_by:
            bar_frame = engine.one_way(self.x, self.bar, filters=filters,
                                       bins=self.bins, levels=self.levels,
                                       max_categories=self.max_categories,
                                       show_other=self.display_others if display_others is None else display_others)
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
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)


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

    def data(self, engine, filters=()):
        return engine.one_way(self.x, self.y, filters=tuple(filters) + tuple(self.filters),
                              bins=self.bins, group_by=self.group_by, levels=self.levels,
                              max_categories=self.max_categories, show_other=self.show_other)

    def figure(self, engine, filters=()):
        return self.figure_from_data(self.data(engine, filters), engine.metrics)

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

    def data(self, engine, filters=()):
        return engine.histogram(self.x, filters=tuple(filters) + tuple(self.filters), bins=self.bins, group_by=self.group_by)

    def figure(self, engine, filters=()):
        frame = self.data(engine, filters)
        boxes = engine.box_summary(self.x, filters=tuple(filters) + tuple(self.filters), group_by=self.group_by) if self.marginal else None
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

    def data(self, engine, filters=()):
        return engine.box_summary(self.x, filters=tuple(filters) + tuple(self.filters), group_by=self.group_by)

    def figure(self, engine, filters=()):
        return self.figure_from_data(self.data(engine, filters))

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


@dataclass
class HeatmapPlot:
    name: str
    x: str
    y: str
    z: str
    x_bins: BinSpec | None = None
    y_bins: BinSpec | None = None
    x_levels: tuple | None = None
    y_levels: tuple | None = None
    rank_by: str | None = None
    hover_metrics: tuple[str, ...] | str = ()
    max_categories: int = 20
    show_other: bool = True
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        if self.x == self.y:
            raise ValueError('Heatmap factors must be distinct')
        self.hover_metrics = _metric_names(self.hover_metrics)
        if self.rank_by is None and ((self.x_bins is None and self.x_levels is None) or
                                     (self.y_bins is None and self.y_levels is None)):
            raise ValueError('Automatic heatmap categories require an explicit rank_by metric')

    def data(self, engine, filters=()):
        return engine.heatmap(self.x, self.y, self.z, hover_metrics=self.hover_metrics,
                             x_bins=self.x_bins, y_bins=self.y_bins, x_levels=self.x_levels, y_levels=self.y_levels,
                             rank_by=self.rank_by, max_categories=self.max_categories, show_other=self.show_other,
                             filters=tuple(filters) + tuple(self.filters))

    def figure(self, engine, filters=()):
        return self.figure_from_data(self.data(engine, filters), engine.metrics)

    def figure_from_data(self, frame, metrics):
        axes = []
        for axis in ('x', 'y'):
            entries = {row[f'{axis}_order']: (row[f'{axis}_category'], row[f'{axis}_is_other'])
                       for row in frame.to_dicts()}
            axes.append([(order, 'Other' if other else ('Missing' if category is None else category))
                         for order, (category, other) in sorted(entries.items())])
        xs, ys = axes
        rows = {(row['x_order'], row['y_order']): row for row in frame.to_dicts()}
        z, custom = [], []
        for y_order, y_label in ys:
            z_row, custom_row = [], []
            for x_order, x_label in xs:
                row = rows.get((x_order, y_order), {})
                z_row.append(row.get(self.z))
                custom_row.append([x_label, y_label] + [row.get(name) for name in self.hover_metrics])
            z.append(z_row)
            custom.append(custom_row)
        metric = metrics[self.z]
        hover = '%{customdata[0]} · %{customdata[1]}<br>' + metric.label + ': %{z' + (':' + metric.format if metric.format else '') + '}'
        for index, name in enumerate(self.hover_metrics, 2):
            m = metrics[name]
            hover += '<br>' + m.label + ': %{customdata[' + str(index) + ']' + (':' + m.format if m.format else '') + '}'
        figure = go.Figure()
        if frame.height:
            figure.add_heatmap(x=[f'x:{order}' for order, _ in xs], y=[f'y:{order}' for order, _ in ys],
                               z=z, customdata=custom, hovertemplate=hover + '<extra></extra>', hoverongaps=False,
                               colorbar=dict(title=metric.label, tickformat=metric.format))
        figure.update_xaxes(title=self.x, type='category', tickmode='array',
                            tickvals=[f'x:{order}' for order, _ in xs], ticktext=[label for _, label in xs])
        figure.update_yaxes(title=self.y, type='category', tickmode='array',
                            tickvals=[f'y:{order}' for order, _ in ys], ticktext=[label for _, label in ys])
        _layout(figure, self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)


@dataclass
class DoubleLiftPlot:
    name: str
    actual: str
    base_prediction: str
    candidate_prediction: str
    exposure: str | None = None
    ranking: str = 'ratio'
    buckets: int = 10
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None

    def __post_init__(self):
        if self.ranking not in ('ratio', 'difference'):
            raise ValueError('Double lift ranking must be ratio or difference')
        if isinstance(self.buckets, bool) or not isinstance(self.buckets, int) or self.buckets < 1:
            raise ValueError('Double lift buckets must be a positive integer')

    def _result(self, engine, filters):
        return engine.double_lift(self.actual, self.base_prediction, self.candidate_prediction,
                                  exposure=self.exposure, ranking=self.ranking, buckets=self.buckets,
                                  filters=tuple(filters) + tuple(self.filters))

    def data(self, engine, filters=()):
        return self._result(engine, filters).buckets

    def diagnostics(self, engine, filters=()):
        return self._result(engine, filters).diagnostics

    def figure(self, engine, filters=()):
        result = self._result(engine, filters)
        return self.figure_from_data(result.buckets, diagnostics=result.diagnostics)

    def figure_from_data(self, frame, metrics=None, *, diagnostics=None):
        figure = make_subplots(specs=[[{"secondary_y": True}]])
        context = frame.select('score_min', 'score_max', 'row_count', 'exposure').rows()
        exposure_label = 'Exposure' if self.exposure is not None else 'Rows'
        figure.add_trace(go.Bar(
            x=frame['bucket'], y=frame['exposure'], name=exposure_label,
            marker_color='#808080', opacity=.35, customdata=context,
            hovertemplate='Bucket %{x}<br>Score: %{customdata[0]}–%{customdata[1]}'
                '<br>Rows: %{customdata[2]}<br>Exposure: %{y}<extra>%{fullData.name}</extra>',
        ), secondary_y=False)
        for index, (column, label) in enumerate((('actual', self.actual), ('base_prediction', self.base_prediction),
                                                 ('candidate_prediction', self.candidate_prediction))):
            figure.add_trace(go.Scatter(
                x=frame['bucket'], y=frame[column], name=label, mode='lines+markers',
                line=dict(color=qualitative.Plotly[index]), customdata=context,
                hovertemplate='Bucket %{x}<br>Score: %{customdata[0]}–%{customdata[1]}'
                    '<br>Rows: %{customdata[2]}<br>Exposure: %{customdata[3]}'
                    '<br>Mean: %{y}<extra>%{fullData.name}</extra>',
            ), secondary_y=True)
        figure.update_xaxes(title='Exposure bucket', type='linear')
        figure.update_yaxes(title=exposure_label, rangemode='tozero', secondary_y=False)
        figure.update_yaxes(title='Exposure-weighted mean', secondary_y=True)
        figure.update_layout(meta=dict(diagnostics or {}))
        _layout(figure, self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        result = self._result(engine, filters)
        figure = self.figure_from_data(result.buckets, diagnostics=result.diagnostics)
        st.plotly_chart(figure, key=key or self.name)
        d = result.diagnostics
        st.caption(f"Eligible rows: {d['eligible_rows']:,} · Excluded rows: {d['excluded_rows']:,} · "
                   f"Eligible exposure: {d['eligible_exposure']:g} · "
                   f"Excluded known exposure: {d['excluded_known_exposure']:g} · "
                   f"Unknown/non-finite exposure rows: {d['unknown_exposure_rows']:,}")

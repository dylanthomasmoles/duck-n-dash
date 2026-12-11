"""Aggregated XY, calendar, one-way and bar plots."""
from dataclasses import field, dataclass, replace
from datetime import date, datetime
from typing import Callable
from .ordering import order_frame
from .style import PlotStyle, AxisStyle, HeatmapStyle, finish

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..models import (BinSpec, Control, DataView, DateAnnotation, DatetimeAnnotation,
                      Predicate, QuerySpec, time_bound_ns, ns_iso, reference_modes, RollingMetric, CalendarWindow, DurationWindow)
from ..theme import series_color, trace_meta, neutral_color
from ..views import check_view_binding, view_results
from .base import (BasePlot, _metric_names, _layout, _group_columns, _group_label,
                   _grouped_frames, _ordered_groups)


def _xy_figure_from_data(plot, frame, metrics, *, query=None, x=None, apply_customise=True):
    """Build a figure from precomputed Polars data; no queries are executed."""
    query = query or plot.query
    fig = go.Figure()
    x = x or query.x
    if not x:
        raise ValueError("Plot requires an explicit x column")
    groups = frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): frame}
    for group, data in groups.items():
        suffix = " · ".join("Missing" if v is None else str(v) for v in group)
        for name in query.metrics:
            metric = metrics[name]
            index = len(fig.data)
            fig.add_scatter(line=dict(color=series_color(index)),
                            meta=trace_meta('metric',metric=name,source=x,group=zip(query.group_by,group)),
                            legendgroup=f'series:{index}', x=data[x], y=data[name], mode="lines+markers", connectgaps=False,
                            name=metric.label + (f" · {suffix}" if suffix else ""),
                            hovertemplate=("%{x}<br>%{y:" + metric.format + "}<extra>%{fullData.name}</extra>") if metric.format else None)
    fig.update_xaxes(title=x)
    if len(query.metrics) == 1 and metrics[query.metrics[0]].format:
        fig.update_yaxes(tickformat=metrics[query.metrics[0]].format)
    _layout(fig, plot.title or plot.name)
    if apply_customise:
        finish(plot, fig, metrics)
    return fig



@dataclass
class TimeSeriesPlot(BasePlot):
    name: str
    x: str | None
    y: tuple[str, ...] | str = ()
    grain: str | Control = "daily"
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    start: date | datetime | None = None
    end: date | datetime | None = None
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    point_labels: bool = field(default=False, kw_only=True)
    annotations: tuple[DateAnnotation | DatetimeAnnotation, ...] = ()
    average_lines: bool | str | dict[str, str] | Control = False
    _data_view: DataView | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if not isinstance(self.x, str) or not self.x.strip():
            raise ValueError('TimeSeriesPlot requires an explicit x column')
        if isinstance(self.annotations, (DateAnnotation, DatetimeAnnotation)):
            self.annotations = (self.annotations,)
        else:
            self.annotations = tuple(self.annotations)
        if any(not isinstance(a, (DateAnnotation, DatetimeAnnotation)) for a in self.annotations):
            raise TypeError('Annotations must be DateAnnotation or DatetimeAnnotation objects')
        self.y = _metric_names(self.y, required=True)
        self.group_by = _group_columns(self.group_by)
        if not isinstance(self.average_lines, Control):
            reference_modes(self.average_lines, self.y)
        if not isinstance(self.grain, Control):
            if self.grain == "overall":
                raise ValueError("TimeSeriesPlot requires a calendar grain; use XYPlot for overall aggregation")
            self.query  # validate concrete settings

    @classmethod
    def from_view(cls, name, view, *, y, **options):
        """Plot selected metrics from a calendar DataView."""
        check_view_binding(view, options, {'x', 'grain', 'group_by', 'filters', 'start', 'end'})
        spec = view.query
        if spec.grain == 'overall':
            raise ValueError("TimeSeriesPlot requires a calendar DataView")
        return cls(name, x=spec.x, y=y, grain=spec.grain, group_by=spec.group_by, _data_view=view, **options)

    @property
    def query(self):
        """Internal data request; callers configure x/y and aggregation settings directly."""
        return QuerySpec(metrics=self.y, x=self.x, grain=self.grain, group_by=tuple(self.group_by),
                         filters=tuple(self.filters), start=self.start, end=self.end)

    def data(self, engine, filters=(), *, query=None):
        if self._data_view is not None:
            return view_results(engine, filters).frame(self._data_view, self.y)
        query = query or self.query
        return engine.query(replace(query, filters=tuple(filters) + query.filters))

    def figure(self, engine, filters=(), *, query=None):
        if self._data_view is not None:
            views = view_results(engine, filters)
            query = effective = views.spec(self._data_view, self.y)
            reference_engine = views.engine
            engine = views
        else:
            query = query or self.query
            effective = replace(query, filters=tuple(filters) + query.filters)
            reference_engine = engine
        frame = self.data(engine, filters, query=query)
        modes = reference_modes(self.average_lines, query.metrics)
        average = reference_engine.time_series_averages(effective, modes=modes) if modes else None
        bounds = reference_engine.time_series_bounds(effective) if self.annotations else None
        return self.figure_from_data(frame, engine.metrics, query=query,
                                     x=query.x,
                                     average_frame=average, reporting_bounds=bounds)

    def figure_from_data(self, frame, metrics, *, query=None, x=None, average_frame=None, reporting_bounds=None):
        query = query or self.query
        x = x or query.x
        modes = reference_modes(self.average_lines, query.metrics)
        if modes and average_frame is None:
            raise ValueError('average_frame is required when average_lines is enabled')
        figure = _xy_figure_from_data(self, frame, metrics, query=query, x=x, apply_customise=False)
        if modes:
            groups = frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): frame}
            references = average_frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): average_frame}
            index = 0
            for group, data in groups.items():
                reference = references.get(group)
                for name in query.metrics:
                    primary = figure.data[index]
                    index += 1
                    if name not in modes:
                        continue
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
                    source = metrics[name]
                    source_grain = query.grain
                    if isinstance(source, RollingMetric):
                        if isinstance(source.window, CalendarWindow):
                            source_grain = dict(days='daily',weeks='weekly',months='monthly',years='annually')[source.window.grain]
                        elif isinstance(source.window, DurationWindow):
                            source_grain = dict(seconds='second',minutes='minute',hours='hourly')[source.window.unit]
                        source = metrics[source.metric]
                    description = (f'Mean {source_grain} source {source.label}' if modes[name] == 'mean'
                                   else f'Overall source {source.label}')
                    format_spec = ':' + metrics[name].format if metrics[name].format else ''
                    figure.add_scatter(x=coordinates, y=[value]*len(coordinates),
                                       mode='lines+text' if len(coordinates)>1 else 'text',
                                       text=['', label] if len(coordinates)>1 else [label],
                                       texttemplate=(['', '%{y' + (':' + metrics[name].format if metrics[name].format else '') + '}']
                                                     if len(coordinates)>1 else ['%{y' + (':' + metrics[name].format if metrics[name].format else '') + '}']),
                                       textposition='top left', line=dict(color=primary.line.color, dash='solid'),
                                       textfont=dict(color=primary.line.color),
                                       legendgroup=primary.legendgroup, showlegend=False,
                                       meta={**primary.meta, 'role':'reference', 'reference_mode':modes[name],
                                             'source_grain':source_grain if modes[name] == 'mean' else None},
                                       name=f'{primary.name} · reference · {description}',
                                       hovertemplate=description + '<br>%{y' + format_spec + '}<extra></extra>')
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
                                 xref='x', yref='paper', line=dict(color=neutral_color(), dash='dash'))
                figure.add_annotation(x=at, y=1.04, xref='x', yref='paper', text='<br>'.join(labels),
                                      showarrow=False)
            figure.update_xaxes(range=[ns_iso(min(bounds[0], time_bound_ns(frame[x].min()))),
                                       ns_iso(max(bounds[1], time_bound_ns(frame[x].max())))])
        if self.annotations or self.average_lines:
            figure.update_layout(margin=dict(t=110, r=120))
        return finish(self, figure, metrics)

    def render(self, engine, filters=(), *, key=None, query=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters, query=query), key=key or self.name)



@dataclass
class XYPlot(BasePlot):
    """Aggregate metrics by an explicit, non-calendar-bucketed x axis."""
    name: str
    x: str
    y: tuple[str, ...] | str = ()
    group_by: tuple[str, ...] = ()
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    point_labels: bool = field(default=False, kw_only=True)
    _data_view: DataView | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if not self.x:
            raise ValueError("XYPlot requires an explicit x column")
        self.y = _metric_names(self.y, required=True)
        self.query

    @classmethod
    def from_view(cls, name, view, *, y, **options):
        """Plot selected metrics along the DataView's x axis."""
        check_view_binding(view, options, {'x', 'group_by', 'filters'})
        if not view.query.x:
            raise ValueError("XYPlot requires a DataView with an explicit x axis")
        return cls(name, x=view.query.x, y=y, group_by=view.query.group_by, _data_view=view, **options)

    @property
    def query(self):
        return QuerySpec(metrics=self.y, x=self.x, group_by=tuple(self.group_by),
                         filters=tuple(self.filters))

    def data(self, engine, filters=(), *, query=None):
        if self._data_view is not None:
            return view_results(engine, filters).frame(self._data_view, self.y)
        query = query or self.query
        return engine.query(replace(query, filters=tuple(filters) + query.filters))

    def figure(self, engine, filters=(), *, query=None):
        query = query or self.query
        return self.figure_from_data(self.data(engine, filters, query=query), engine.metrics, query=query,
                                     x=query.x)

    def figure_from_data(self, frame, metrics, *, query=None, x=None):
        """Build from aggregated data without executing queries."""
        return _xy_figure_from_data(self, frame, metrics, query=query, x=x)

    def render(self, engine, filters=(), *, key=None, query=None):
        import streamlit as st
        query = query or self.query
        st.plotly_chart(self.figure(engine, filters, query=query), key=key or self.name)



@dataclass
class OneWayPlot(BasePlot):
    name: str
    x: str
    bar: str
    y: tuple[str, ...] | str = ()
    bins: BinSpec | None = None
    levels: tuple | None = None
    max_categories: int | None = 20
    display_others: bool | Control = True
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    bar_labels: str | None = field(default=None, kw_only=True)
    point_labels: bool = field(default=False, kw_only=True)
    group_by: tuple[str, ...] | str = ()
    shared_bars: bool = False
    series_style_by: str = field(default="metric", kw_only=True)

    order_by: str | None = field(default=None, kw_only=True)
    ascending: bool = field(default=True, kw_only=True)
    category_weight: str | None = field(default=None, kw_only=True)
    min_category_share: float | None = field(default=None, kw_only=True)
    category_coverage: float | None = field(default=None, kw_only=True)

    order_using: str = field(default='value', kw_only=True)
    order_by_group: dict | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if self.series_style_by not in ("metric", "group"):
            raise ValueError("series_style_by must be metric or group")
        self.y = _metric_names(self.y)
        self.group_by = (self.group_by,) if isinstance(self.group_by, str) else tuple(self.group_by)

    def data(self, engine, filters=(), *, display_others=None):
        frame = engine.one_way(self.x, self.bar, self.y, filters=filters,
                              bins=self.bins, levels=self.levels, group_by=self.group_by,
                              max_categories=self.max_categories, category_weight=self.category_weight,
                              min_category_share=self.min_category_share, category_coverage=self.category_coverage,
                              show_other=self.display_others if display_others is None else display_others)

        bar_frame = None
        if self.shared_bars and self.group_by and (self.order_using == 'bar' or self.order_by == self.bar):
            bar_frame = engine.one_way(self.x, self.bar, filters=filters, bins=self.bins,
                levels=self.levels, max_categories=self.max_categories,
                category_weight=self.category_weight, min_category_share=self.min_category_share,
                category_coverage=self.category_coverage,
                show_other=self.display_others if display_others is None else display_others)
        return order_frame(self, frame, bar_frame)

    def figure(self, engine, filters=(), *, display_others=None):
        frame = self.data(engine, filters, display_others=display_others)
        bar_frame = None
        if self.shared_bars and self.group_by:
            bar_frame = engine.one_way(self.x, self.bar, filters=filters,
                                       bins=self.bins, levels=self.levels,
                                       max_categories=self.max_categories, category_weight=self.category_weight,
                              min_category_share=self.min_category_share, category_coverage=self.category_coverage,
                                       show_other=self.display_others if display_others is None else display_others)
        return self.figure_from_data(frame, engine.metrics, bar_frame=bar_frame)

    def figure_from_data(self, frame, metrics, *, bar_frame=None):
        """Build from engine.one_way() output: category, is_other, and metric columns."""
        frame = order_frame(self, frame, bar_frame)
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
                                name=f"{bar.label} · Overall", opacity=.65, marker_color=neutral_color(),
                                meta=trace_meta('exposure',metric=self.bar,source=self.x),
                                legendgroup="overall", offsetgroup="overall", customdata=x,
                                hovertemplate="%{customdata}<br>%{y" +
                                (":" + bar.format if bar.format else "") + "}<extra>%{fullData.name}</extra>"), secondary_y=False)
        groups = frame.partition_by(list(self.group_by), as_dict=True) if self.group_by else {(): frame}
        for index, group in enumerate(_ordered_groups(groups)):
            data = groups[group]
            suffix = " · ".join(f"{column}={'Missing' if value is None else value}" for column, value in zip(self.group_by, group))
            legendgroup = f"group:{index}"
            colour = series_color(index)
            linked_bars = bool(self.group_by) and len(self.y) == 1
            bar_colour = colour if linked_bars or not self.y else neutral_color()
            rows = {(r['category'], r['is_other']): r for r in data.to_dicts()}
            def values(metric):
                return [rows.get(category, {}).get(metric) for category in categories]
            def label(metric):
                return metric.label + (f" · {suffix}" if suffix else "")
            def hover(metric):
                return "%{customdata}<br>%{y" + (":" + metric.format if metric.format else "") + "}<extra>%{fullData.name}</extra>"
            if not shared:
                fig.add_trace(go.Bar(x=keys, y=values(self.bar), name=label(bar), opacity=.65,
                                    marker_color=bar_colour, legendgroup=legendgroup, offsetgroup=legendgroup,
                                    meta=trace_meta('exposure',metric=self.bar,source=self.x,group=zip(self.group_by,group)),
                                    customdata=x, hovertemplate=hover(bar)), secondary_y=False)
            for metric_index, name in enumerate(self.y):
                metric = metrics[name]
                multiple = len(self.y) > 1
                colour_by_metric = multiple and (not self.group_by or self.series_style_by == 'group')
                line_colour = series_color(metric_index if colour_by_metric else index)
                style_index = (index if self.series_style_by == 'group' else metric_index) if multiple and self.group_by else 0
                dashes = ('solid', 'dash', 'dot', 'dashdot', 'longdash', 'longdashdot')
                symbols = ('circle', 'square', 'diamond', 'cross', 'triangle-up', 'x')
                fig.add_trace(go.Scatter(x=keys, y=values(name), name=label(metric),
                                        line=dict(color=line_colour, dash=dashes[style_index % len(dashes)]),
                                        marker=dict(color=line_colour, symbol=symbols[style_index % len(symbols)]),
                                        meta=trace_meta('metric',metric=name,source=self.x,group=zip(self.group_by,group)),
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
        return finish(self, fig, metrics)

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)



@dataclass
class BarPlot(BasePlot):
    name: str
    x: str | None
    y: str
    bins: BinSpec | None = None
    group_by: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    levels: tuple | None = None
    max_categories: int | None = 20
    show_other: bool = True
    stacked: bool = False
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    bar_labels: str | None = field(default=None, kw_only=True)
    stack_totals: bool = field(default=False, kw_only=True)

    order_by: str | None = field(default=None, kw_only=True)
    ascending: bool = field(default=True, kw_only=True)
    category_weight: str | None = field(default=None, kw_only=True)
    min_category_share: float | None = field(default=None, kw_only=True)
    category_coverage: float | None = field(default=None, kw_only=True)
    _data_view: DataView | None = field(default=None, kw_only=True)
    _rank_by: str | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if not isinstance(self.y, str) or not self.y:
            raise ValueError("BarPlot requires one metric name as y")
        self.group_by = _group_columns(self.group_by)

    @classmethod
    def from_view(cls, name, view, *, y, x=None, max_categories=None, rank_by=None, **options):
        """Display categories from a DataView, optionally keeping only the top N."""
        check_view_binding(view, options, {'group_by', 'filters', 'bins', 'levels', 'show_other',
                                           'category_weight', 'min_category_share',
                                           'category_coverage', 'order_by', 'ascending'})
        spec = view.query
        if spec.x is not None:
            if x is not None and x != spec.x:
                raise ValueError("BarPlot x must match the DataView's x axis")
            x = spec.x
        elif x is None and len(spec.group_by) == 1:
            x = spec.group_by[0]
        elif x is None or x not in spec.group_by:
            raise ValueError("BarPlot requires a DataView x axis or a selected grouping column")
        if max_categories is not None and (type(max_categories) is not int or max_categories < 1):
            raise ValueError("max_categories must be a positive integer")
        if rank_by is not None and (not isinstance(rank_by, str) or rank_by not in spec.metrics):
            raise ValueError(f"rank_by must name an output metric of DataView {view.name!r}")
        groups = tuple(column for column in spec.group_by if column != x)
        return cls(name, x=x, y=y, group_by=groups, max_categories=max_categories,
                   _data_view=view, _rank_by=rank_by, **options)

    def data(self, engine, filters=()):
        if self._data_view is not None:
            import polars as pl

            rank_by = self._rank_by or self.y
            names = (self.y,) if rank_by == self.y else (self.y, rank_by)
            frame = view_results(engine, filters).frame(self._data_view, names)
            if self.max_categories is not None:
                value = pl.col(rank_by)
                dtype = frame.schema[rank_by]
                if dtype.is_float():
                    value = value.fill_nan(None)
                if dtype == pl.Null:
                    value = value.cast(pl.Float64)
                if dtype != pl.Null and not (dtype.is_numeric() or dtype == pl.Boolean):
                    raise ValueError(f"BarPlot ranking requires a numeric metric: {rank_by!r}")
                scores = frame.group_by(self.x, maintain_order=True).agg(
                    pl.when(value.count() > 0).then(value.sum()).alias('__de_rank')
                )
                selected = scores.sort('__de_rank', descending=True, nulls_last=True,
                                       maintain_order=True).head(self.max_categories)
                frame = frame.join(selected.select(self.x), on=self.x, how='semi',
                                   nulls_equal=True, maintain_order='left')
            return frame.select(self.x, *self.group_by, self.y)
        frame = engine.one_way(self.x, self.y, filters=tuple(filters) + tuple(self.filters),
                              bins=self.bins, group_by=self.group_by, levels=self.levels,
                              max_categories=self.max_categories, category_weight=self.category_weight,
                              min_category_share=self.min_category_share, category_coverage=self.category_coverage, show_other=self.show_other)

        return order_frame(self, frame)

    def figure(self, engine, filters=()):
        return self.figure_from_data(self.data(engine, filters), engine.metrics)

    def figure_from_data(self, frame, metrics):
        if self._data_view is None:
            frame = order_frame(self, frame)

        def category(row):
            return (row[self.x], False) if self._data_view is not None else (row['category'], row['is_other'])

        categories = list(dict.fromkeys(category(row) for row in frame.iter_rows(named=True)))
        labels = ['Other' if other else ('Missing' if value is None else str(value))
                  for value, other in categories]
        keys = [f'category:{i}' for i in range(len(categories))]
        metric = metrics[self.y]
        figure = go.Figure()
        partitions = _grouped_frames(frame, self.group_by)
        for index, group in enumerate(_ordered_groups(partitions)):
            rows = {category(row): row[self.y] for row in partitions[group].iter_rows(named=True)}
            figure.add_bar(x=keys, y=[rows.get(category) for category in categories],
                           name=_group_label(group, self.group_by, metric.label),
                           marker_color=series_color(index),
                           meta=trace_meta('metric',metric=self.y,source=self.x,group=zip(self.group_by,group)),
                           offsetgroup='stack' if self.stacked else f'group:{index}',
                           legendgroup=f'group:{index}', customdata=labels,
                           hovertemplate='%{customdata}<br>%{y' + (':' + metric.format if metric.format else '') + '}<extra>%{fullData.name}</extra>')
        figure.update_layout(barmode='relative' if self.stacked else 'group')
        figure.update_xaxes(title=self.x, type='category', tickmode='array', tickvals=keys, ticktext=labels)
        figure.update_yaxes(title=metric.label, tickformat=metric.format)
        _layout(figure, self.title or self.name)
        return finish(self, figure, metrics)

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)


"""Aggregated XY, calendar, one-way and bar plots."""
from dataclasses import field, dataclass, replace
from datetime import date, datetime
from typing import Callable, Iterable, Mapping
from .ordering import order_frame
from .style import PlotStyle, AxisStyle, HeatmapStyle, finish

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..models import (BinSpec, Control, DataView, DateAnnotation, DatetimeAnnotation,
                      Predicate, QuerySpec, time_bound_ns, ns_iso, reference_grain, reference_modes, validate_reference_boundaries, DerivedMetric, RollingMetric, CalendarWindow, DurationWindow)
from ..theme import annotation_colours, series_color, trace_meta, neutral_color
from ..views import aggregate, check_view_binding, operation
from .base import (BasePlot, _metric_names, _layout, _group_columns, _group_label,
                   _grouped_frames, _ordered_groups)


_PERIOD_OFFSETS = {'second': '1s', 'minute': '1m', 'hourly': '1h', 'daily': '1d',
                   'weekly': '1w', 'monthly': '1mo', 'annually': '1y'}

_Annotation = DateAnnotation | DatetimeAnnotation
_Events = Mapping[date | datetime, str] | Iterable[_Annotation]


def _event_annotations(events, name):
    if isinstance(events, Mapping):
        if any(not isinstance(at, date) or not isinstance(label, str) for at, label in events.items()):
            raise TypeError(f'{name} must map dates or datetimes to labels, for example '
                            '{date(2026, 4, 1): "Pricing launch"}')
        return tuple((DatetimeAnnotation if isinstance(at, datetime) else DateAnnotation)(at, label)
                     for at, label in events.items())
    if isinstance(events, _Annotation):
        return (events,)
    message = f'{name} must contain DateAnnotation or DatetimeAnnotation objects'
    try:
        entries = tuple(events)
    except TypeError as error:
        raise TypeError(message) from error
    if any(not isinstance(event, _Annotation) for event in entries):
        raise TypeError(message)
    return entries


def _reference_description(source, mode, grain, metrics):
    if mode == 'mean':
        return f'Mean {grain} {source.label.lower()}'
    from sqlglot import exp, parse_one

    # Name the operands when the declaration is a simple ratio of totals.
    formula = parse_one(source.formula, read='duckdb').unnest()
    if isinstance(formula, exp.Div):
        numerator, denominator = formula.this.unnest(), formula.expression.unnest()
        if isinstance(denominator, exp.Nullif):
            denominator = denominator.this.unnest()
        if all(isinstance(term, exp.Column) and term.name in metrics for term in (numerator, denominator)):
            operands = (metrics[numerator.name], metrics[denominator.name])
            if all(not isinstance(metric, (DerivedMetric, RollingMetric))
                   and isinstance(parse_one(metric.formula, read='duckdb').unnest(), (exp.Sum, exp.Count))
                   for metric in operands):
                return f'Total {operands[0].label.lower()} ÷ total {operands[1].label.lower()}'
    return f'{source.label} over reporting period'


def _with_period_gaps(axis, series, grain, metric):
    offset = _PERIOD_OFFSETS[grain]
    next_period = axis.dt.offset_by(offset)
    gaps = (next_period < axis.shift(-1)).fill_null(False)
    if not gaps.any():
        return axis, series
    previous_period = axis.dt.offset_by('-' + offset)
    points_x, points_y = [], []
    fill = None if isinstance(metric, (DerivedMetric, RollingMetric)) else getattr(metric, 'null_value', None)
    for i, (x, y) in enumerate(zip(axis, series)):
        points_x.append(x)
        points_y.append(y)
        if gaps[i]:
            points_x.append(next_period[i])
            points_y.append(fill)
            if fill is not None and previous_period[i + 1] > next_period[i]:
                points_x.append(previous_period[i + 1])
                points_y.append(fill)
    return points_x, points_y


def _reference_badge(figure, x, value, text, legendgroup, *, inward_right):
    # Match the fixed monospace label font. Pixel coordinates keep the padding
    # and radius stable across axis zoom, responsive resizing and SVG export.
    width = 7.3 * len(text) + 8
    left, right = (0, width) if inward_right else (-width, 0)
    bottom, top, radius = -2, 19, 4
    path = (f'M {left+radius},{bottom} H {right-radius} Q {right},{bottom} {right},{bottom+radius} '
            f'V {top-radius} Q {right},{top} {right-radius},{top} H {left+radius} '
            f'Q {left},{top} {left},{top-radius} V {bottom+radius} '
            f'Q {left},{bottom} {left+radius},{bottom} Z')
    figure.add_shape(name='Reference value background', type='path', path=path,
                     xref='x', yref='y', xsizemode='pixel', ysizemode='pixel',
                     xanchor=x, yanchor=value, fillcolor='rgba(140,140,140,0.40)', line=dict(width=0),
                     layer='between', legendgroup=legendgroup, showlegend=False)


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
            points_x, points_y = data[x], data[name]
            if query.grain in _PERIOD_OFFSETS:
                points_x, points_y = _with_period_gaps(points_x, points_y, query.grain, metric)
            fig.add_scatter(line=dict(color=series_color(index)),
                            meta=trace_meta('metric',metric=name,source=x,group=zip(query.group_by,group)),
                            legendgroup=f'series:{index}', x=points_x, y=points_y, mode="lines+markers", connectgaps=False,
                            name=suffix if suffix and len(query.metrics) == 1 else metric.label + (f" · {suffix}" if suffix else ""),
                            hovertemplate=("%{x}<br>" + metric.label + ": %{y"
                                           + (":" + metric.format if metric.format else "")
                                           + "}<extra>%{fullData.name}</extra>"))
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
    annotations: _Events | _Annotation = ()
    average_lines: bool | str | dict[str, str] | Control = False
    reference_periods: _Events | None = field(default=None, kw_only=True)
    _data_view: DataView | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if not isinstance(self.x, str) or not self.x.strip():
            raise ValueError('TimeSeriesPlot requires an explicit x column')
        self.annotations = _event_annotations(self.annotations, 'annotations')
        low = time_bound_ns(self.start) if self.start is not None and not isinstance(self.start, Control) else None
        high = time_bound_ns(self.end, upper=True) if self.end is not None and not isinstance(self.end, Control) else None
        if low is not None and high is not None and low > high:
            raise ValueError("start must precede end")
        self.y = _metric_names(self.y, required=True)
        self.group_by = _group_columns(self.group_by)
        if self.reference_periods is not None:
            events = _event_annotations(self.reference_periods, 'reference_periods')
            self.reference_periods = tuple(sorted(events, key=lambda event: time_bound_ns(event.at)))
            dates = tuple(event.at for event in self.reference_periods)
            if len({time_bound_ns(at) for at in dates}) != len(dates):
                raise ValueError('reference_periods contains duplicate start dates. Give each period a unique date.')
            if not isinstance(self.grain, Control):
                validate_reference_boundaries(dates, self.grain)
        if not isinstance(self.average_lines, Control):
            reference_modes(self.average_lines, self.y)
        if not isinstance(self.grain, Control):
            if self.grain == "overall":
                raise ValueError("TimeSeriesPlot requires a calendar grain; use XYPlot for overall aggregation")
            self.query  # validate concrete settings

    @classmethod
    def from_view(cls, name, view, *, y, **options):
        """Plot selected metrics from a calendar DataView."""
        check_view_binding(view, options, {'x', 'grain', 'group_by', 'filters'})
        spec = view.query
        if spec.grain == 'overall':
            raise ValueError("TimeSeriesPlot requires a calendar DataView")
        return cls(name, x=spec.x, y=y, grain=spec.grain, group_by=spec.group_by, _data_view=view, **options)

    @property
    def query(self):
        """Internal data request; callers configure x/y and aggregation settings directly."""
        return QuerySpec(metrics=self.y, x=self.x, grain=self.grain, group_by=tuple(self.group_by),
                         filters=tuple(self.filters))

    def data_requests(self, *, chart=True, query=None):
        series = aggregate(query or self.query, self._data_view, self.y)
        requests = {'series': series}
        if chart:
            projection = series.projection(series.query)
            modes = reference_modes(self.average_lines, projection.metrics)
            if modes:
                # Normalize references to the metrics they actually consume.
                names = tuple(sorted(modes))
                reference = replace(projection, metrics=names)
                selected = {name: modes[name] for name in names}
                if self.reference_periods:
                    requests['reference_segments'] = operation('time_series_reference_periods', reference,
                        modes=selected, boundaries=tuple((event.at, event.text) for event in self.reference_periods))
                else:
                    requests['references'] = operation('time_series_averages', reference, modes=selected)
            if self.annotations:
                requests['bounds'] = operation('time_series_bounds', replace(projection, metrics=()))
        return requests

    def prepare_data(self, results, metrics):
        return results['series']

    def figure_from_results(self, frame, results, metrics):
        query = results.queries['series']
        return self.figure_from_data(frame, metrics, query=query, x=query.x,
                                     average_frame=results.get('references'), reporting_bounds=results.get('bounds'),
                                     reference_segments=results.get('reference_segments'))

    def figure_from_data(self, frame, metrics, *, query=None, x=None, average_frame=None, reporting_bounds=None, reference_segments=None):
        query = query or self.query
        x = x or query.x
        viewport = (time_bound_ns(self.start) if self.start is not None else None,
                    time_bound_ns(self.end, upper=True) if self.end is not None else None)
        zoomed = viewport != (None, None)
        modes = reference_modes(self.average_lines, query.metrics, metrics)
        if modes and average_frame is None and reference_segments is None:
            raise ValueError('average_frame is required when average_lines is enabled')
        figure = _xy_figure_from_data(self, frame, metrics, query=query, x=x, apply_customise=False)
        if len(figure.data) < 2:
            figure.layout.showlegend = False
        label_colour, label_background = annotation_colours() if modes or self.annotations else (None, None)
        if modes:
            descriptions = {}
            for name, mode in modes.items():
                metric = metrics[name]
                grain = reference_grain(metric, query.grain)
                source = metrics[metric.metric] if isinstance(metric, RollingMetric) else metric
                descriptions[name] = (_reference_description(source, mode, grain, metrics), grain)
            groups = frame.partition_by(list(query.group_by), as_dict=True) if query.group_by else {(): frame}
            segments = reference_segments if reference_segments is not None else ((None, None, None, average_frame),)
            references = [(start, stop, label, refs.partition_by(list(query.group_by), as_dict=True)
                           if query.group_by else {(): refs}) for start, stop, label, refs in segments]
            primary_traces = iter(figure.data)
            for group, data in groups.items():
                for name in query.metrics:
                    primary = next(primary_traces)
                    if name not in modes:
                        continue
                    points = data.filter(data[name].is_not_null())
                    if not points.height:
                        continue
                    for start, stop, period_label, by_group in references:
                        reference = by_group.get(group)
                        if reference is None or not reference.height or reference[name][0] is None:
                            continue
                        value = reference[name][0]
                        try:
                            label = format(value, metrics[name].format) if metrics[name].format else str(value)
                        except ValueError:
                            label = str(value)
                        coordinates = [points[x][0], points[x][-1]] if points.height > 1 else [points[x][0]]
                        inward_right = True
                        if zoomed or reference_segments is not None:
                            left, right = map(time_bound_ns, (coordinates[0], coordinates[-1]))
                            start_ns = time_bound_ns(start) if start is not None else None
                            stop_ns = time_bound_ns(stop) - 1 if stop is not None else None
                            if start_ns is not None:
                                left = max(left, start_ns)
                            if stop_ns is not None:
                                right = min(right, stop_ns)
                            if reference_segments is not None and not any(left <= time_bound_ns(point) <= right for point in data[x]):
                                continue
                            if viewport[0] is not None:
                                left = max(left, viewport[0])
                            if viewport[1] is not None:
                                right = min(right, viewport[1])
                            if left > right:
                                continue
                            coordinates = [ns_iso(left), ns_iso(right)] if left < right else [ns_iso(right)]
                            if left == right == viewport[1] and left != viewport[0]:
                                inward_right = False
                        description, grain = descriptions[name]
                        if period_label:
                            description += f' · {period_label}'
                        format_spec = ':' + metrics[name].format if metrics[name].format else ''
                        figure.add_scatter(x=coordinates, y=[value]*len(coordinates),
                                           mode='lines+text' if len(coordinates)>1 else 'text',
                                           text=[label, ''] if len(coordinates)>1 else [label],
                                           textposition='top right' if inward_right else 'top left',
                                           line=dict(color=primary.line.color, dash='dot'),
                                           textfont=dict(color=label_colour, family='monospace', size=12),
                                           legendgroup=primary.legendgroup, showlegend=False,
                                           meta={**primary.meta, 'role':'reference', 'reference_mode':modes[name],
                                                 'source_grain':grain if modes[name] == 'mean' else None,
                                                 'reference_period':period_label},
                                           name=f'{primary.name} · reference · {description}',
                                           hovertemplate=description + '<br>%{y' + format_spec + '}<extra></extra>')
                        _reference_badge(figure, coordinates[0], value, label, primary.legendgroup,
                                         inward_right=inward_right)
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
                if (bounds[0] <= coordinate <= bounds[1]
                        and (viewport[0] is None or viewport[0] <= coordinate)
                        and (viewport[1] is None or coordinate <= viewport[1])):
                    key = (coordinate, annotation.position, annotation.vertical)
                    combined.setdefault(key, []).append(annotation.text)
            for coordinate in dict.fromkeys(key[0] for key in combined):
                at = ns_iso(coordinate)
                figure.add_shape(type='line', x0=at, x1=at, y0=0, y1=1,
                                 xref='x', yref='paper', line=dict(color=neutral_color(), dash='dash'))
            for (coordinate, position, vertical), labels in combined.items():
                top = position == 'top'
                figure.add_annotation(x=ns_iso(coordinate), y=1 if top else 0, xref='x', yref='paper',
                                      yanchor='bottom' if top else 'top',
                                      yshift=3 if top else -3, textangle=-90 if vertical else 0,
                                      text='<br>'.join(labels), showarrow=False, borderpad=3,
                                      font=dict(color=label_colour), bgcolor=label_background)
            figure.update_xaxes(range=[ns_iso(min(bounds[0], time_bound_ns(frame[x].min()))),
                                       ns_iso(max(bounds[1], time_bound_ns(frame[x].max())))])
        if self.annotations:
            vertical_top = any(a.vertical and a.position == 'top' for a in self.annotations)
            vertical_bottom = any(a.vertical and a.position == 'bottom' for a in self.annotations)
            figure.update_layout(margin=dict(t=110 if vertical_top else 76, b=124 if vertical_bottom else 96))
        if zoomed:
            axis_range = [ns_iso(value) if value is not None else None for value in viewport]
            figure.update_xaxes(range=axis_range, autorange='min' if self.start is None
                                else 'max' if self.end is None else False)
        return finish(self, figure, metrics)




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

    def data_requests(self, *, chart=True, query=None):
        return {'series': aggregate(query or self.query, self._data_view, self.y)}

    def prepare_data(self, results, metrics):
        return results['series']

    def figure_from_results(self, frame, results, metrics):
        query = results.queries['series']
        return self.figure_from_data(frame, metrics, query=query, x=query.x)

    def figure_from_data(self, frame, metrics, *, query=None, x=None):
        """Build from aggregated data without executing queries."""
        return _xy_figure_from_data(self, frame, metrics, query=query, x=x)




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
    bar_label_orientation: str = field(default="auto", kw_only=True)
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

    def data_requests(self, *, chart=True, display_others=None):
        options = dict(bins=self.bins, levels=self.levels, max_categories=self.max_categories,
                       category_weight=self.category_weight, min_category_share=self.min_category_share,
                       category_coverage=self.category_coverage,
                       show_other=self.display_others if display_others is None else display_others)
        requests = {'series': operation('one_way', self.x, self.bar, self.y,
                                        group_by=self.group_by, **options)}
        if self.shared_bars and self.group_by and (chart or self.order_using == 'bar' or self.order_by == self.bar):
            requests['shared_bars'] = operation('one_way', self.x, self.bar, (), group_by=(), **options)
        return requests

    def prepare_data(self, results, metrics):
        return order_frame(self, results['series'], results.get('shared_bars'))

    def figure_from_results(self, frame, results, metrics):
        return self.figure_from_data(frame, metrics, bar_frame=results.get('shared_bars'))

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
    bar_label_orientation: str = field(default="auto", kw_only=True)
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

    def data_requests(self, *, chart=True):
        if self._data_view is not None:
            names = tuple(dict.fromkeys((self.y, self._rank_by or self.y)))
            return {'bars': aggregate(None, self._data_view, names)}
        return {'bars': operation(
            'one_way', self.x, self.y, (), filters=self.filters, bins=self.bins,
            group_by=self.group_by, levels=self.levels, max_categories=self.max_categories,
            category_weight=self.category_weight, min_category_share=self.min_category_share,
            category_coverage=self.category_coverage, show_other=self.show_other)}

    def prepare_data(self, results, metrics):
        frame = results['bars']
        if self._data_view is not None:
            import polars as pl

            rank_by = self._rank_by or self.y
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
        return order_frame(self, frame)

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

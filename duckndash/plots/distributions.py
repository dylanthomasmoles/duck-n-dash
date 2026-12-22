"""Server-aggregated histograms and box summaries."""
from ..models import GroupBy, group_names, validate_bin_axis
from dataclasses import field, dataclass
from typing import Callable
from .style import PlotStyle, AxisStyle, HeatmapStyle, finish

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..views import operation
from ..models import BinSpec, Predicate
from ..theme import series_color, trace_meta
from .base import (BasePlot, _layout, _group_columns, _group_label,
                   _grouped_frames, _ordered_groups)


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
            boxpoints=False, marker_color=series_color(index),
            meta=trace_meta('box',source=fallback,group=zip(columns,group)),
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
class HistogramPlot(BasePlot):
    supports_scopes = False
    name: str
    x: str
    bins: BinSpec = BinSpec(n=10)
    group_by: GroupBy = ()
    filters: tuple[Predicate, ...] = ()
    stacked: bool = False
    normalization: str = 'count'
    marginal: str | None = None
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    bar_labels: str | None = field(default=None, kw_only=True)
    bar_label_orientation: str = field(default="auto", kw_only=True)

    def __post_init__(self):
        validate_bin_axis(self.x, self.bins)
        self.group_by = _group_columns(self.group_by)
        if self.normalization not in ('count', 'probability_density'):
            raise ValueError("Histogram normalization must be count or probability_density")
        if self.marginal not in (None, 'box'):
            raise ValueError("Histogram marginal must be None or box")

    def data_requests(self, *, chart=True):
        requests = {'histogram': operation('histogram', self.x, bins=self.bins,
                                           group_by=self.group_by, filters=self.filters)}
        if chart and self.marginal:
            requests['boxes'] = operation('box_summary', self.x, group_by=self.group_by, filters=self.filters)
        return requests

    def prepare_data(self, results, metrics):
        return results['histogram']

    def figure_from_results(self, frame, results, metrics):
        return self.figure_from_data(frame, box_frame=results.get('boxes'))

    def figure_from_data(self, frame, metrics=None, *, box_frame=None):
        if self.marginal and box_frame is None:
            raise ValueError("Histogram box margins require a separate box_frame")
        figure = (make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[.22, .78],
                                 vertical_spacing=.04) if self.marginal else go.Figure())
        partitions = _grouped_frames(frame, self.group_by)
        boxes = _grouped_frames(box_frame, self.group_by) if self.marginal else {}
        groups = _ordered_groups(partitions, boxes, columns=self.group_by)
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
                           name=_group_label(group, group_names(self.group_by), self.x),
                           marker_color=series_color(index),
                           meta=trace_meta('histogram',source=self.x,group=zip(group_names(self.group_by),group)),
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
            for trace in _box_traces(box_frame, group_names(self.group_by), groups, self.x):
                # Groups without displayed histogram observations still have a box legend.
                trace.showlegend = trace.legendgroup not in {t.legendgroup for t in figure.data}
                figure.add_trace(trace, row=1, col=1)
            _box_axis(figure, groups, group_names(self.group_by), self.x, row=1, col=1)
            values = frame['bin_left'].to_list() + frame['bin_right'].to_list()
            for column in ('lower_fence', 'upper_fence', 'q1', 'q3'):
                values.extend(box_frame[column].to_list())
            if values:
                low, high = float(min(values)), float(max(values))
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
        return finish(self, figure, metrics)




@dataclass
class BoxPlot(BasePlot):
    supports_scopes = False
    name: str
    x: str
    group_by: GroupBy = ()
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)

    def __post_init__(self):
        self.group_by = _group_columns(self.group_by)

    def data_requests(self, *, chart=True):
        return {'boxes': operation('box_summary', self.x, group_by=self.group_by, filters=self.filters)}

    def prepare_data(self, results, metrics):
        return results['boxes']

    def figure_from_data(self, frame, metrics=None):
        partitions = _grouped_frames(frame, self.group_by)
        groups = _ordered_groups(partitions, columns=self.group_by)
        figure = go.Figure(list(_box_traces(frame, group_names(self.group_by), groups, self.x)))
        _box_axis(figure, groups, group_names(self.group_by), self.x)
        figure.update_xaxes(title=self.x, type='linear')
        _layout(figure, self.title or self.name)
        return finish(self, figure, metrics)

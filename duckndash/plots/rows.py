"""Individual-row displays; no aggregation, sampling or implicit row cap."""
from dataclasses import field, dataclass
from typing import Callable
from .style import PlotStyle, AxisStyle, HeatmapStyle, finish

import plotly.graph_objects as go

from ..models import Predicate
from .base import BasePlot, _group_columns, _layout, _metric_names
from ..theme import series_color, trace_meta


@dataclass
class ScatterPlot(BasePlot):
    name: str
    x: str
    y: tuple[str, ...] | str
    group_by: tuple[str, ...] | str = ()
    hover_columns: tuple[str, ...] | str = ()
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    point_labels: bool = field(default=False, kw_only=True)
    supports_scopes = False
    mode = 'markers'

    def __post_init__(self):
        if not isinstance(self.x, str) or not self.x:
            raise ValueError('Row plots require an x column')
        self.y = _metric_names(self.y, required=True)
        self.group_by = _group_columns(self.group_by)
        self.hover_columns = _group_columns(self.hover_columns)

    def data(self, engine, filters=()):
        columns = tuple(dict.fromkeys((self.x,) + self.y + self.group_by + self.hover_columns))
        order_by = ()
        if self.mode == 'lines':
            columns = tuple(dict.fromkeys(columns + self.order_by))
            order_by = tuple(dict.fromkeys(self.group_by + (self.x,) + self.order_by))
        return engine.rows(columns, filters=tuple(filters) + tuple(self.filters),
                           order_by=order_by, non_null=(self.x,))

    def figure(self, engine, filters=()):
        return self.figure_from_data(self.data(engine, filters), engine.metrics)

    def figure_from_data(self, frame, metrics=None):
        figure = go.Figure()
        groups = frame.partition_by(list(self.group_by), as_dict=True, maintain_order=True) if self.group_by else {(): frame}
        for group, data in groups.items():
            suffix = ' · '.join('Missing' if value is None else str(value) for value in group)
            for column in self.y:
                hover = '<br>'.join(f'{name}: %{{customdata[{i}]}}' for i, name in enumerate(self.hover_columns))
                figure.add_scatter(x=data[self.x], y=data[column], mode=self.mode, connectgaps=False,
                    line=dict(color=series_color(len(figure.data))),marker=dict(color=series_color(len(figure.data))),
                    meta=trace_meta('row',source=column,group=zip(self.group_by,group)),
                    name=column + (f' · {suffix}' if suffix else ''),
                    customdata=data.select(self.hover_columns).rows() if self.hover_columns else None,
                    hovertemplate='%{x}<br>%{y}' + ('<br>' + hover if hover else '') + '<extra>%{fullData.name}</extra>')
        figure.update_xaxes(title=self.x)
        if len(self.y) == 1:
            figure.update_yaxes(title=self.y[0])
        _layout(figure, self.title or self.name)
        return finish(self, figure, metrics)


@dataclass
class LinePlot(ScatterPlot):
    order_by: tuple[str, ...] | str = ()
    mode = 'lines'

    def __post_init__(self):
        super().__post_init__()
        self.order_by = _group_columns(self.order_by)

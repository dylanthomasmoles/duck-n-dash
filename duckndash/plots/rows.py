"""Individual-row displays with optional chart-only scatter sampling."""
from ..models import BinSpec, GroupBy, group_name, group_names
from dataclasses import field, dataclass
from typing import Callable
from .style import PlotStyle, AxisStyle, HeatmapStyle, finish

import plotly.graph_objects as go

from ..views import operation
from ..models import Predicate
from .base import BasePlot, _group_columns, _column_names, _grouped_frames, _layout, _metric_names
from ..theme import series_color, trace_meta


@dataclass
class ScatterPlot(BasePlot):
    name: str
    x: str
    y: tuple[str, ...] | str
    group_by: GroupBy = ()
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
    max_rows: int | None = field(default=None, kw_only=True)
    supports_scopes = False
    mode = 'markers'

    def __post_init__(self):
        if self.max_rows is not None and (type(self.max_rows) is not int or self.max_rows < 1):
            raise ValueError('ScatterPlot.max_rows must be a positive integer or None')
        if not isinstance(self.x, str) or not self.x:
            raise ValueError('Row plots require an x column')
        self.y = _metric_names(self.y, required=True)
        self.group_by = _group_columns(self.group_by)
        if any(isinstance(group, BinSpec) and group_name(group).lower() in
               {name.lower() for name in (self.x, *self.y)} for group in self.group_by):
            raise ValueError('Inline grouping must differ from row-plot axes')
        self.hover_columns = _column_names(self.hover_columns)

    def data_requests(self, *, chart=True):
        columns = tuple(dict.fromkeys((self.x,) + self.y + group_names(self.group_by) + self.hover_columns))
        order_by = ()
        if self.mode == 'lines':
            columns = tuple(dict.fromkeys(columns + self.order_by))
            order_by = tuple(dict.fromkeys(group_names(self.group_by) + (self.x,) + self.order_by))
        options = {'_sample': (self.max_rows, 42)} if chart and self.chart_uses_own_primary else {}
        return {'rows': operation('rows', columns, filters=self.filters,
                                  order_by=order_by, non_null=(self.x,), group_by=self.group_by, **options)}

    @property
    def chart_uses_own_primary(self):
        return self.mode == 'markers' and self.max_rows is not None

    def figure_from_results(self, frame, results, metrics):
        if self.chart_uses_own_primary and frame.height > self.max_rows:
            figure = self.figure_from_data(frame.head(self.max_rows), metrics)
            title = figure.layout.title.text or self.name
            return figure.update_layout(title_text=f'{title} · Sample of {self.max_rows:,} observations')
        return self.figure_from_data(frame, metrics)

    def prepare_data(self, results, metrics):
        return results['rows']

    def figure_from_data(self, frame, metrics=None):
        figure = go.Figure()
        groups = _grouped_frames(frame, self.group_by) if self.group_by else {(): frame}
        for group, data in groups.items():
            suffix = ' · '.join('Missing' if value is None else str(value) for value in group)
            for column in self.y:
                hover = '<br>'.join(f'{name}: %{{customdata[{i}]}}' for i, name in enumerate(self.hover_columns))
                figure.add_scatter(x=data[self.x], y=data[column], mode=self.mode, connectgaps=False,
                    line=dict(color=series_color(len(figure.data))),marker=dict(color=series_color(len(figure.data))),
                    meta=trace_meta('row',source=column,group=zip(group_names(self.group_by),group)),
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
    max_rows: None = field(default=None, init=False, repr=False)
    mode = 'lines'

    def __post_init__(self):
        super().__post_init__()
        self.order_by = _column_names(self.order_by)

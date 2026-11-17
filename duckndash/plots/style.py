"""Typed, optional presentation settings for built-in plots."""
from dataclasses import dataclass, field
from math import isfinite, log10
from typing import Mapping

import plotly.graph_objects as go
from plotly.colors import get_colorscale, validate_colorscale


def _positive(value, name):
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0):
        raise ValueError(f'{name} must be positive and finite')


def _bounds(value):
    if value is not None and (len(value) != 2 or any(v is None for v in value) or value[0] >= value[1]):
        raise ValueError('bounds must contain an increasing pair')


def _palette(value):
    if value is not None:
        if isinstance(value, str) or not value:
            raise ValueError('palette must be a nonempty sequence of colours')
        for colour in value:
            go.scatter.Line(color=colour)


@dataclass
class LineStyle:
    colour: str | None = None
    dash: str | None = None
    width: float | None = None

    def __post_init__(self):
        _positive(self.width, 'line width')
        go.scatter.Line(color=self.colour, dash=self.dash, width=self.width)


@dataclass
class MarkerStyle:
    show: bool | None = None
    size: float | None = None

    def __post_init__(self):
        _positive(self.size, 'marker size')
        if self.show is not None and not isinstance(self.show, bool):
            raise TypeError('marker show must be boolean')


@dataclass
class SeriesSelector:
    metric: str | None = None
    source: str | tuple | None = None
    group: Mapping | None = None
    role: str | None = None

    def matches(self, meta):
        return all(value is None or meta.get(key) == value for key, value in
                   (('metric', self.metric), ('source', self.source), ('role', self.role))) and all(
                       meta.get('group', {}).get(key) == value and key in meta.get('group', {})
                       for key, value in (self.group or {}).items())


    def __post_init__(self):
        if self.group is not None and not isinstance(self.group, Mapping):
            raise TypeError('selector group must be a mapping')


@dataclass
class SeriesStyle:
    selector: SeriesSelector
    colour: str | None = None
    line: LineStyle | None = None
    marker: MarkerStyle | None = None
    label: str | None = None

    def __post_init__(self):
        if not isinstance(self.selector, SeriesSelector):
            raise TypeError('selector must be SeriesSelector')
        if self.colour is not None:
            go.scatter.Line(color=self.colour)
        if self.line is not None and not isinstance(self.line, LineStyle):
            raise TypeError('line must be LineStyle')
        if self.marker is not None and not isinstance(self.marker, MarkerStyle):
            raise TypeError('marker must be MarkerStyle')


@dataclass
class AxisStyle:
    label: str | None = None
    bounds: tuple | None = None
    log: bool = False
    tick_angle: float | None = None

    def __post_init__(self):
        _bounds(self.bounds)
        if not isinstance(self.log, bool):
            raise TypeError('log must be boolean')
        if self.tick_angle is not None:
            go.layout.XAxis(tickangle=self.tick_angle)
        if self.log and self.bounds is not None and self.bounds[0] <= 0:
            raise ValueError('log axis bounds must be positive')


@dataclass
class LegendStyle:
    show: bool | None = None
    position: str | None = None

    def __post_init__(self):
        if self.show is not None and not isinstance(self.show, bool):
            raise TypeError('legend show must be boolean')
        if self.position not in (None, 'top', 'bottom', 'left', 'right'):
            raise ValueError('legend position must be top, bottom, left or right')


@dataclass
class PlotStyle:
    palette: tuple[str, ...] | None = None
    series: tuple[SeriesStyle, ...] = ()
    line: LineStyle = field(default_factory=LineStyle)
    marker: MarkerStyle = field(default_factory=MarkerStyle)
    legend: LegendStyle = field(default_factory=LegendStyle)
    x_axis: AxisStyle = field(default_factory=AxisStyle)
    y_axis: AxisStyle = field(default_factory=AxisStyle)
    secondary_y_axis: AxisStyle = field(default_factory=AxisStyle)
    height: int | None = None

    def __post_init__(self):
        _palette(self.palette)
        _positive(self.height, 'height')
        if self.height is not None and (not isinstance(self.height, int) or self.height < 10):
            raise ValueError('height must be an integer of at least 10 pixels')
        for value, cls in ((self.line, LineStyle), (self.marker, MarkerStyle), (self.legend, LegendStyle),
                           (self.x_axis, AxisStyle), (self.y_axis, AxisStyle), (self.secondary_y_axis, AxisStyle)):
            if not isinstance(value, cls):
                raise TypeError(f'Expected {cls.__name__}')
        if any(not isinstance(item, SeriesStyle) for item in self.series):
            raise TypeError('series must contain SeriesStyle objects')


@dataclass
class BarLabels:
    position: str = 'inside_top'

    def __post_init__(self):
        if self.position not in ('inside_top', 'inside_bottom', 'inside_center', 'outside'):
            raise ValueError('Invalid bar label position')


@dataclass
class StackTotals:
    pass


@dataclass
class PointLabels:
    pass


@dataclass
class HeatmapStyle:
    show_scale: bool | None = None
    palette: str | tuple | None = None
    bounds: tuple[float, float] | None = None
    midpoint: float | None = None
    show_values: bool = False

    def __post_init__(self):
        if self.show_scale is not None and not isinstance(self.show_scale, bool):
            raise TypeError('show_scale must be boolean')
        if not isinstance(self.show_values, bool):
            raise TypeError('show_values must be boolean')
        _bounds(self.bounds)
        if self.midpoint is not None and not isfinite(self.midpoint):
            raise ValueError('midpoint must be finite')
        if self.bounds is not None:
            if not all(isfinite(v) for v in self.bounds):
                raise ValueError('heatmap bounds must be finite')
            if self.midpoint is not None and not self.bounds[0] < self.midpoint < self.bounds[1]:
                raise ValueError('midpoint must lie strictly within bounds')
        if self.palette is not None:
            self.colorscale()

    def colorscale(self):
        if self.palette is None or isinstance(self.palette, str):
            return get_colorscale(self.palette or 'RdBu')
        _palette(self.palette)
        if len(self.palette) < 2:
            raise ValueError('heatmap palette needs at least two colours')
        scale = [[i / (len(self.palette)-1), c] for i, c in enumerate(self.palette)]
        validate_colorscale(scale)
        return scale


def _colour(trace, colour):
    if trace.type == 'scatter':
        trace.line.color = colour
        trace.marker.color = colour
        trace.textfont.color = colour if (trace.meta or {}).get('role') == 'reference' else trace.textfont.color
    elif trace.type in ('bar', 'box'):
        trace.marker.color = colour


def _trace_style(trace, line=None, marker=None):
    if trace.type != 'scatter':
        return
    if line:
        if line.colour is not None:
            _colour(trace, line.colour)
        trace.line.update({k: v for k, v in dict(color=line.colour, dash=line.dash, width=line.width).items() if v is not None})
    if marker:
        if marker.size is not None:
            trace.marker.size = marker.size
        if marker.show is not None:
            modes = set((trace.mode or 'lines').split('+')) - {'none'}
            if marker.show:
                modes.add('markers')
            else:
                modes.discard('markers')
            trace.mode = '+'.join(m for m in ('lines', 'markers', 'text') if m in modes) or 'none'


def _axis(axis, style):
    if style.label is not None:
        axis.title.text = style.label
    if style.log:
        if axis.type == 'category':
            raise ValueError('Log scale cannot be applied to a categorical axis')
        axis.type = 'log'
    if style.bounds is not None:
        axis.range = [log10(v) for v in style.bounds] if style.log else style.bounds
        axis.autorange = False
    if style.tick_angle is not None:
        axis.tickangle = style.tick_angle


def _format(trace, metrics):
    metric = (metrics or {}).get((trace.meta or {}).get('metric'))
    return getattr(metric, 'format', '') or ''


def _template(coordinate, spec):
    return '%{' + coordinate + (':' + spec if spec else '') + '}'


def _valid(value):
    return value is not None and isfinite(value)


def finish(plot, figure, metrics=None):
    """Apply opt-in presentation settings, then invoke the user override once."""
    option_types = dict(style=PlotStyle, bar_labels=BarLabels, point_labels=PointLabels,
                        stack_totals=StackTotals, heatmap_style=HeatmapStyle)
    for name, cls in option_types.items():
        value = getattr(plot, name, None)
        if value is not None and not isinstance(value, cls):
            raise TypeError(f'{name} must be {cls.__name__}')
    style = getattr(plot, 'style', None)
    if style:
        links = {}
        palette_index = 0
        neutral = {'reference', 'chance', 'exposure'}
        for trace in figure.data:
            meta = trace.meta or {}
            role = meta.get('role')
            if trace.type != 'heatmap' and role not in neutral:
                # Existing colour identity preserves one-way pairs and marginal boxes.
                old = trace.line.color if trace.type == 'scatter' else trace.marker.color
                if style.palette:
                    if old not in links:
                        links[old] = style.palette[palette_index % len(style.palette)]
                        palette_index += 1
                    _colour(trace, links[old])
                _trace_style(trace, style.line, style.marker)
        # Propagate primary styles to companion traces before targeted overrides.
        for trace in figure.data:
            meta = trace.meta or {}
            if meta.get('role') == 'reference':
                peer = next((t for t in figure.data if t.legendgroup == trace.legendgroup and (t.meta or {}).get('role') == 'metric'), None)
                if peer is not None:
                    _colour(trace, peer.line.color)
            elif meta.get('role') == 'exposure':
                peer = next((t for t in figure.data if t.legendgroup == trace.legendgroup and (t.meta or {}).get('role') == 'metric'), None)
                if peer is not None:
                    _colour(trace, peer.line.color)
        for rule in style.series:
            for trace in figure.data:
                if rule.selector.matches(trace.meta or {}):
                    if rule.colour is not None:
                        _colour(trace, rule.colour)
                    _trace_style(trace, rule.line, rule.marker)
                    if rule.label is not None:
                        trace.name = rule.label
                    if (trace.meta or {}).get('role') not in neutral:
                        for peer in figure.data:
                            if peer is trace or peer.legendgroup != trace.legendgroup:
                                continue
                            pm = peer.meta or {}
                            if pm.get('role') == 'reference' or (peer.type == 'box' and trace.type == 'bar') or ({pm.get('role'), (trace.meta or {}).get('role')} == {'metric', 'exposure'}):
                                colour = rule.colour or (rule.line.colour if rule.line else None)
                                if colour:
                                    _colour(peer, colour)
        _axis(figure.layout.xaxis, style.x_axis)
        _axis(figure.layout.yaxis, style.y_axis)
        secondary = style.secondary_y_axis
        if secondary != AxisStyle():
            if 'yaxis2' not in figure.layout or figure.layout.yaxis2.overlaying != 'y':
                raise ValueError('secondary_y_axis requires a secondary y axis')
            _axis(figure.layout.yaxis2, secondary)
        if style.height is not None:
            figure.layout.height = style.height
        if style.legend.show is not None:
            figure.layout.showlegend = style.legend.show
        positions = dict(top=dict(orientation='h', x=0, y=1.12, xanchor='left', yanchor='bottom'),
                         bottom=dict(orientation='h', x=0, y=-.3, xanchor='left', yanchor='top'),
                         left=dict(orientation='v', x=-.15, y=1, xanchor='right', yanchor='top'),
                         right=dict(orientation='v', x=1.02, y=1, xanchor='left', yanchor='top'))
        if style.legend.position:
            figure.update_layout(legend=positions[style.legend.position])
    bars = getattr(plot, 'bar_labels', None)
    points = getattr(plot, 'point_labels', None)
    stacked = getattr(plot, 'stacked', False)
    if bars:
        if stacked and bars.position == 'outside':
            raise ValueError('Stacked bar labels must be inside; use stack_totals for outside totals')
        for trace in figure.data:
            if trace.type != 'bar':
                continue
            trace.text = ['' if not _valid(v) else v for v in trace.y]
            # Explicit text values omit nonfinite values while retaining D3 formatting.
            trace.texttemplate = _template('text', _format(trace, metrics))
            trace.textposition = 'outside' if bars.position == 'outside' else 'inside'
            trace.insidetextanchor = dict(inside_top='end', inside_bottom='start', inside_center='middle').get(bars.position, 'end')
            trace.textangle = 0
            trace.textfont.size = 12
            trace.constraintext = 'both'
            if bars.position == 'outside':
                trace.cliponaxis = False
        figure.update_layout(uniformtext=dict(minsize=12, mode='hide'))
    if points:
        for trace in figure.data:
            if trace.type != 'scatter' or (trace.meta or {}).get('role') in ('reference', 'chance', 'stack_total'):
                continue
            trace.text = [v if _valid(v) else '' for v in trace.y]
            trace.texttemplate = _template('text', _format(trace, metrics))
            trace.textposition = 'top center'
            trace.mode = (trace.mode + '+text') if trace.mode and trace.mode != 'none' and 'text' not in trace.mode else ('text' if not trace.mode or trace.mode == 'none' else trace.mode)
            trace.textfont.size = 12
    totals = getattr(plot, 'stack_totals', None)
    if totals:
        if not stacked:
            raise ValueError('stack_totals requires stacked=True')
        sums = {}
        traces = [t for t in figure.data if t.type == 'bar']
        for trace in traces:
            for x, y in zip(trace.x, trace.y):
                if _valid(y):
                    key = (x, y < 0)
                    sums[key] = sums.get(key, 0) + y
        for negative in (False, True):
            items = [(x, y) for (x, sign), y in sums.items() if sign == negative]
            if items:
                figure.add_scatter(x=[x for x, _ in items], y=[y for _, y in items], mode='text',
                                   text=[y for _, y in items], texttemplate=_template('text', _format(traces[0], metrics)),
                                   textposition='bottom center' if negative else 'top center', textfont_size=12,
                                   cliponaxis=False, showlegend=False, hoverinfo='skip', name='Stack total', meta=dict(role='stack_total', metric=plot.y, source=plot.x, group={}))
    heat = getattr(plot, 'heatmap_style', None)
    if heat:
        for trace in figure.data:
            if trace.type != 'heatmap':
                continue
            if heat.show_scale is not None:
                trace.showscale = heat.show_scale
            if heat.palette is not None or heat.midpoint is not None:
                scale = heat.colorscale()
                if heat.bounds and heat.midpoint is not None:
                    fraction = (heat.midpoint - heat.bounds[0]) / (heat.bounds[1] - heat.bounds[0])
                    # Include the original centre colour even for two-colour palettes.
                    from plotly.colors import sample_colorscale
                    centre = sample_colorscale(scale, [.5])[0]
                    scale = sorted([*scale, [.5, centre]], key=lambda item: item[0])
                    scale = [[2*p*fraction if p <= .5 else fraction + 2*(p-.5)*(1-fraction), c] for p, c in scale]
                trace.colorscale = scale
            if heat.bounds:
                trace.zmin, trace.zmax = heat.bounds
            elif heat.midpoint is not None:
                trace.zmid = heat.midpoint
            if heat.show_values:
                trace.text = [[v if _valid(v) else '' for v in row] for row in trace.z]
                trace.texttemplate = _template('text', _format(trace, metrics))
    if plot.customise:
        plot.customise(figure)
    return figure

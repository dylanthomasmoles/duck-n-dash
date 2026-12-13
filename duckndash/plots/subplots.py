"""Validate and compose finished Plotly figures as single-axis panels."""
from collections import defaultdict
from collections.abc import Mapping

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..base import BaseDisplay
from ..theme import series_color, template
from .style import _apply_legend


# These options can be copied only once because they apply to the whole group.
_SHARED = {
    'barmode', 'bargap', 'bargroupgap', 'boxmode', 'boxgap', 'boxgroupgap',
    'violinmode', 'violingap', 'violingroupgap', 'uniformtext', 'hovermode',
    'dragmode', 'font', 'plot_bgcolor', 'paper_bgcolor', 'separators',
    'hoverlabel', 'calendar', 'waterfallmode', 'waterfallgap', 'waterfallgroupgap',
    'funnelmode', 'funnelgap', 'funnelgroupgap', 'selectionrevision',
    'uirevision', 'datarevision', 'modebar', 'clickmode',
}
_PANEL = {'xaxis', 'yaxis', 'shapes', 'annotations', 'title', 'height'}
_GROUP = {'template', 'margin', 'width', 'autosize', 'legend', 'showlegend'}
_AXES = ('x', 'y')
_REFS = {None, 'paper', 'x', 'y', 'x domain', 'y domain'}
_AXIS_LINKS = ('anchor', 'scaleanchor', 'matches', 'overlaying')
_COLORBAR_BY_DEFAULT = {'heatmap', 'contour', 'histogram2d', 'histogram2dcontour'}
_TRACE_SETTINGS = {
    'bar': {'bar', 'histogram'}, 'box': {'box'}, 'violin': {'violin'},
    'waterfall': {'waterfall'}, 'funnel': {'funnel'},
}
_LAYOUT_DEFAULTS = {
    'hovermode': 'closest', 'dragmode': 'zoom', 'barmode': 'group',
    'boxmode': 'overlay', 'violinmode': 'overlay',
    'waterfallmode': 'group', 'funnelmode': 'stack', 'clickmode': 'event',
}


def _unsupported(issues):
    raise ValueError('Unsupported subplot displays: ' + '; '.join(issues)
                     + '. Turn off as_subplots or move them to another PlotGroup.')


def validate_members(plots):
    issues = []
    for plot in plots:
        if not isinstance(plot, BaseDisplay) or not callable(getattr(plot, 'figure_from_results', None)):
            issues.append(f'{getattr(plot, "name", type(plot).__name__)} (does not produce a Plotly figure)')
            continue
        if getattr(plot, 'secondary_y_axis', None) is not None:
            issues.append(f'{plot.name} (declares secondary_y_axis)')
        if getattr(plot, 'marginal', None) == 'box':
            issues.append(f'{plot.name} (declares a marginal box panel)')
        callback = getattr(plot, 'customise', None)
        if callback is not None and not callable(callback):
            issues.append(f'{plot.name} (customise must be callable)')
    if issues:
        _unsupported(issues)


def _trace_value(trace, key):
    return trace[key] if key in trace else None


def _figure_issues(figure):
    if not isinstance(figure, go.Figure):
        return ['expected a Plotly Figure']
    issues = []
    if figure.frames:
        issues.append('animation frames')
    layout = figure.layout.to_plotly_json()
    themed = layout.get('template', {}).get('layout', {})
    for key in ('annotations', 'shapes', 'images'):
        if themed.get(key):
            issues.append(f'template {key}')
    for key in sorted(layout.keys() - _PANEL - _SHARED - _GROUP):
        if key.startswith(('xaxis', 'yaxis')):
            issues.append(f'additional axis {key}')
        else:
            issues.append(f'layout setting {key}')
    for name in _AXES:
        axis = layout.get(name + 'axis', {})
        if axis.get('domain') not in (None, [0, 1], (0, 1)) or axis.get('position') is not None:
            issues.append(f'custom {name}-axis domain or position')
        if any(axis.get(key) not in (None, False, *_AXES) for key in _AXIS_LINKS):
            issues.append(f'unsupported {name}-axis link')
        if axis.get('rangeslider', {}).get('visible') or 'rangeselector' in axis:
            issues.append(f'{name}-axis range controls')
    for trace in figure.data:
        if not all(key in trace for key in ('xaxis', 'yaxis')):
            issues.append(f'non-Cartesian trace {trace.type}')
        elif trace.xaxis not in (None, 'x') or trace.yaxis not in (None, 'y'):
            issues.append(f'{trace.type} trace on an additional axis')
        if _trace_value(trace, 'legend') not in (None, 'legend'):
            issues.append('multiple legends')
        marker = _trace_value(trace, 'marker') or {}
        for item in (trace, marker, _trace_value(trace, 'line') or {}, _trace_value(marker, 'line') or {}):
            if _trace_value(item, 'coloraxis') is not None:
                issues.append('shared color axes')
            if (_trace_value(item, 'showscale') is True
                    or (item is trace and trace.type in _COLORBAR_BY_DEFAULT
                        and _trace_value(item, 'showscale') is not False)):
                issues.append('colorbars')
    for item in (*figure.layout.shapes, *figure.layout.annotations):
        if item.xref not in _REFS or item.yref not in _REFS:
            issues.append('shape or annotation on an additional axis')
        if any(_trace_value(item, key) not in _REFS | {'pixel'} for key in ('axref', 'ayref')):
            issues.append('annotation arrow on an additional axis')
        if _trace_value(item, 'legend') not in (None, 'legend'):
            issues.append('multiple legends')
    return list(dict.fromkeys(issues))


def _setting_applies(key, figure):
    if key == 'uniformtext':
        return any(trace.type in ('bar', 'funnel', 'waterfall')
                   and trace.textposition not in (None, 'none') for trace in figure.data)
    for prefix, types in _TRACE_SETTINGS.items():
        if key.startswith(prefix):
            return any(trace.type in types for trace in figure.data)
    return True


def _layout_value(layout, key):
    value = layout[key]
    return (value.to_plotly_json() or None) if hasattr(value, 'to_plotly_json') else value


def _validate_figures(panels):
    issues = []
    settings = defaultdict(list)
    for plot, figure in panels:
        problems = _figure_issues(figure)
        if problems:
            issues.append(f'{plot.name} ({", ".join(problems)})')
            continue
        for key in sorted(_SHARED | {'template'}):
            if not _setting_applies(key, figure):
                continue
            authored = _layout_value(figure.layout, key)
            inherited = None if key == 'template' else _layout_value(figure.layout.template.layout, key)
            # A partial object inherits its remaining fields from the template.
            if isinstance(authored, dict) and isinstance(inherited, dict):
                effective = {**inherited, **authored}
            elif authored is not None:
                effective = authored
            else:
                effective = inherited if inherited is not None else _LAYOUT_DEFAULTS.get(key)
            settings[key].append((plot.name, authored, effective))
    for key, entries in settings.items():
        if any(value != entries[0][2] for _, _, value in entries[1:]):
            names = ', '.join(name for name, _, _ in entries)
            values = [value for _, _, value in entries]
            choices = ', '.join(dict.fromkeys(str(value) for value in values)) if all(
                isinstance(value, (str, bool, int, float)) for value in values) else ''
            issues.append(f'{names} (conflicting {key}' + (f' values {choices})' if choices else ')'))
    if issues:
        _unsupported(issues)
    return {key: authored for key, entries in settings.items() for _, authored, _ in entries
            if authored is not None}


def _meta(trace):
    return trace.meta if isinstance(trace.meta, Mapping) else {}


def _grouping(meta):
    group = meta.get('group')
    return group if isinstance(group, Mapping) else {}


def _measure(meta):
    if isinstance(meta.get('metric'), str):
        return 'metric', meta['metric']
    if meta.get('source') is not None:
        return 'column', repr(meta['source'])
    return None


def _series_key(trace, panel, index, multi_measures, metrics):
    meta = _meta(trace)
    measure = _measure(meta)
    grouping = _grouping(meta)
    if grouping:
        group_key = tuple(sorted((key, repr(value)) for key, value in grouping.items()))
        qualify = measure in multi_measures[tuple(sorted(grouping))]
        group_label = ' · '.join('Missing' if value is None else str(value)
                                 for _, value in sorted(grouping.items()))
        if qualify:
            metric = (metrics or {}).get(measure[1]) if measure[0] == 'metric' else None
            group_label = f'{metric.label if metric else meta.get("metric") or meta.get("source")} · {group_label}'
        return ('group', group_key, measure if qualify else None), group_label
    if measure is not None:
        return measure, trace.name
    return ('local', panel, trace.legendgroup or index), trace.name


def _recolor(trace, number, default_colors):
    # Normalize generated palette colors while leaving explicitly styled colors intact.
    if trace.type in ('bar', 'scatter', 'scattergl') and isinstance(trace.marker.color, str):
        if trace.marker.color in default_colors:
            trace.marker.color = series_color(number)
    if trace.type in ('scatter', 'scattergl') and trace.line.color in default_colors:
        trace.line.color = series_color(number)


def _panel_ref(ref, axis, axes):
    if ref == 'paper':
        return axis + ' domain'
    if ref is None:
        return axis
    if ref == 'pixel':
        return ref
    return axes[ref[0]] + ref[1:]


def compose(group, panels, metrics=None):
    panels = tuple(panels)
    if not panels:
        return None
    shared = _validate_figures(panels)
    plots, figures = zip(*panels)
    multi_measures = defaultdict(set)
    for figure in figures:
        measures = defaultdict(set)
        for trace in figure.data:
            meta = _meta(trace)
            measure = _measure(meta)
            grouping = tuple(sorted(_grouping(meta)))
            if measure is not None and grouping and meta.get('role') not in ('reference', 'stack_total'):
                measures[grouping].add(measure)
        for grouping, keys in measures.items():
            if len(keys) > 1:
                multi_measures[grouping].update(keys)

    cols = min(group.max_columns, len(plots))
    rows = (len(plots) + cols - 1) // cols
    heights = [max(figure.layout.height or 500 for figure in figures[i:i + cols])
               for i in range(0, len(figures), cols)]
    gap = .2 / cols
    remaining = len(plots) % cols
    specs = [[{} for _ in range(cols)] for _ in range(rows)]
    if remaining:
        specs[-1][remaining:] = [None] * (cols - remaining)
    result = make_subplots(rows=rows, cols=cols, horizontal_spacing=gap,
                           specs=specs,
                           subplot_titles=[f.layout.title.text or p.name for p, f in panels],
                           row_heights=heights, vertical_spacing=min(.14, .40 / rows))
    for annotation, figure in zip(result.layout.annotations, figures):
        annotation.font.update(figure.layout.title.font)
    if remaining:
        width = (1 - gap * (remaining - 1)) / remaining
        for col, panel in enumerate(range(len(plots) - remaining, len(plots))):
            left = col * (width + gap)
            right = 1 if col == remaining - 1 else left + width
            result.layout[f'xaxis{panel + 1}'].domain = [left, right]
            result.layout.annotations[panel].x = (left + right) / 2
    identities = {}
    entries = set()
    color_template = go.Layout(template=template()).template
    default_colors = set(color_template.layout.colorway or ())
    for panel, figure in enumerate(figures, start=1):
        row, col = divmod(panel - 1, cols)
        suffix = str(panel) if panel > 1 else ''
        axes = {axis: axis + suffix for axis in _AXES}
        series = {}
        trace_keys = {}
        for index, trace in enumerate(figure.data):
            if _meta(trace).get('role') in ('reference', 'stack_total'):
                continue
            identity, label = _series_key(trace, panel, index, multi_measures, metrics)
            number = identities.setdefault(identity, len(identities))
            trace_keys[index] = (number, label)
            if trace.legendgroup:
                series[trace.legendgroup] = number
        for index, original in enumerate(figure.data):
            result.add_trace(original, row=row + 1, col=col + 1)
            trace = result.data[-1]
            role = _meta(trace).get('role')
            if role == 'stack_total':
                continue
            if role == 'reference' and trace.legendgroup in series:
                number, label = series[trace.legendgroup], trace.name
            elif index in trace_keys:
                number, label = trace_keys[index]
            else:
                continue
            trace.name = label
            trace.legendgroup = f'series:{number}'
            trace.showlegend = role != 'reference' and trace.showlegend is not False and number not in entries
            if trace.showlegend:
                entries.add(number)
            if _meta(trace):
                _recolor(trace, number, default_colors)
        for axis in _AXES:
            props = figure.layout[axis + 'axis'].to_plotly_json()
            props.pop('domain', None)
            for key in _AXIS_LINKS:
                if props.get(key) in axes:
                    props[key] = axes[props[key]]
            result.layout[axis + 'axis' + suffix].update(props)
        for items, add in ((figure.layout.shapes, result.add_shape),
                           (figure.layout.annotations, result.add_annotation)):
            for item in items:
                props = item.to_plotly_json()
                for axis in _AXES:
                    ref = axis + 'ref'
                    props[ref] = _panel_ref(props.get(ref), axes[axis], axes)
                    if 'a' + ref in props:
                        props['a' + ref] = _panel_ref(props['a' + ref], axes[axis], axes)
                if props.get('legendgroup'):
                    identity = ('local', panel, props['legendgroup'])
                    number = series.get(props['legendgroup'])
                    if number is None:
                        number = identities.setdefault(identity, len(identities))
                    props['legendgroup'] = f'series:{number}'
                add(**props)
    shared.setdefault('template', color_template)
    result.update_layout(**shared, height=sum(heights),
        margin=dict(t=70, b=95, l=55, r=36),
        legend=dict(orientation='h', x=0, y=-.10, groupclick='togglegroup'))
    _apply_legend(result, group.legend)
    if group.legend is None or group.legend.position in (None, 'bottom'):
        result.update_layout(legend=dict(yref='container', y=.02, yanchor='bottom'))
    return result

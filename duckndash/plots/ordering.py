"""Category ordering shared by plot data and prepared-frame rendering."""
from ..models import group_names
from math import isfinite
from collections.abc import Mapping
import warnings
import polars as pl
from .base import _grouped_frames, _ordered_groups


def order_frame(plot, frame, bar_frame=None):
    bar = getattr(plot, 'bar', None) or plot.y
    metrics = (bar,) + (tuple(plot.y) if hasattr(plot, 'bar') else ())
    metric = plot.order_by
    if metric is not None and metric not in metrics:
        raise ValueError('order_by must name a metric supplied to the plot')
    if not isinstance(plot.ascending, bool):
        raise TypeError('ascending must be boolean')
    using = getattr(plot, 'order_using', 'value')
    if using not in ('value', 'bar'):
        raise ValueError('order_using must be value or bar')
    selected = getattr(plot, 'order_by_group', None)
    if metric is not None and using == 'bar':
        warnings.warn('order_by takes precedence over order_using="bar"', UserWarning, stacklevel=2)
    if selected is not None:
        if not plot.group_by or metric is None or metric == bar:
            raise ValueError('order_by_group requires grouped line-metric ordering')
        if not isinstance(selected, Mapping) or set(selected) != set(group_names(plot.group_by)):
            raise ValueError('order_by_group must specify every grouping column')
    if metric is None and using == 'value':
        return frame
    metric = metric or bar
    rows = frame.to_dicts()
    keys = list(dict.fromkeys((r['category'], r['is_other']) for r in rows))
    values = {}
    if metric == bar:
        source = frame
        if getattr(plot, 'shared_bars', False) and plot.group_by:
            if bar_frame is None:
                raise ValueError('Shared bar ordering requires bar_frame')
            source = bar_frame
        for r in source.to_dicts():
            v = r[metric]
            if v is not None and isfinite(v):
                key = (r['category'], r['is_other'])
                values[key] = values.get(key, 0) + v
    else:
        groups = _ordered_groups(_grouped_frames(frame, plot.group_by), columns=plot.group_by)
        group = tuple(selected[c] for c in group_names(plot.group_by)) if selected is not None else (groups[0] if groups else ())
        if selected is not None and group not in groups:
            raise ValueError('order_by_group is unavailable in the filtered data')
        for r in rows:
            if tuple(r[c] for c in group_names(plot.group_by)) == group:
                v = r[metric]
                if v is not None and isfinite(v):
                    values[(r['category'], r['is_other'])] = v
    order = {key: i for i, key in enumerate(sorted(keys, key=lambda key: (
        key[1], key not in values, (values.get(key, 0) if plot.ascending else -values.get(key, 0)), keys.index(key))))}
    rows.sort(key=lambda r: order[(r['category'], r['is_other'])])
    return pl.DataFrame(rows, schema=frame.schema) if rows else frame

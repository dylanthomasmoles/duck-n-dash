"""Plot extension contract and shared frame/layout helpers."""
from ..base import BaseDisplay
from ..models import normalize_groups, group_names
import polars as pl
from ..theme import template
from ..views import ViewResults


class BasePlot(BaseDisplay):
    customise = None

    def __new__(cls, *args, **kwargs):
        if cls.figure is not BasePlot.figure:
            raise TypeError(f'{cls.__name__}.figure() is a legacy execution override. '
                            'Migrate to figure_from_results() or figure_from_data().')
        return super().__new__(cls, *args, **kwargs)

    def figure(self, engine, filters=(), **options):
        return self.figure_from_results(*ViewResults(engine).prepare(self, filters, **options))

    def figure_from_results(self, frame, results, metrics):
        return self.figure_from_data(frame, metrics)

    def figure_from_data(self, frame, metrics=None):
        """Build a Plotly figure from the prepared frame and metric registry."""
        raise TypeError(f'{type(self).__name__} must implement figure_from_data() or figure_from_results().')

    def render_from_results(self, frame, results, metrics, *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure_from_results(frame, results, metrics), key=key or self.name)

    def report_from_results(self, frame, results, metrics):
        from ..reports import ReportSection
        figure = self.figure_from_results(frame, results, metrics)
        return (ReportSection(self.title or self.name, 'chart', figure.to_json()),)


def _metric_names(value, *, required=False):
    names = (value,) if isinstance(value, str) else tuple(value)
    if (required and not names) or len(set(names)) != len(names) or any(not isinstance(n, str) or not n for n in names):
        raise ValueError("Expected unique metric names" + (" (at least one)" if required else ""))
    return names



def _layout(figure, title):
    """Shared Plotly defaults; each wrapper owns its own figure and data preparation."""
    figure.update_layout(template=template(), title=title, legend=dict(orientation="h", y=-.18, yanchor="top"),
                         margin=dict(t=56, b=96, l=55, r=36), height=500)
    figure.update_xaxes(automargin=True, title_standoff=12)
    figure.update_yaxes(automargin=True)



def _group_columns(value):
    return normalize_groups(value)


def _column_names(value):
    columns = (value,) if isinstance(value, str) else tuple(value)
    if len(set(columns)) != len(columns) or any(not isinstance(c, str) or not c for c in columns):
        raise ValueError("Expected unique column names")
    return columns


def _group_label(group, columns, fallback):
    return ' · '.join(f"{column}={'Missing' if value is None else value}"
                      for column, value in zip(columns, group)) or fallback



def _grouped_frames(frame, columns):
    names = group_names(columns)
    if not names:
        return {(): frame} if frame.height else {}
    parts = frame.partition_by(list(names), as_dict=True)
    if any(isinstance(frame.schema[name], pl.Enum) for name in names):
        return {group: parts[group] for group in _ordered_groups(parts, columns=names)}
    return parts


def _ordered_groups(*group_maps, columns=()):
    groups = set().union(*(mapping.keys() for mapping in group_maps))
    ranks = {}
    for mapping in group_maps:
        if mapping:
            frame = next(iter(mapping.values()))
            for i, name in enumerate(group_names(columns)):
                dtype = frame.schema[name]
                if isinstance(dtype, pl.Enum):
                    ranks[i] = dict(zip(dtype.categories.to_list(), range(len(dtype.categories))))
    def key(group):
        return tuple((value is None, ranks[index].get(value, len(ranks[index])) if index in ranks else value)
                     for index, value in enumerate(group))
    return sorted(groups, key=key)

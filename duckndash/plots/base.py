"""Plot extension contract and shared frame/layout helpers."""
from abc import abstractmethod

from ..base import BaseDisplay
from ..theme import template


class BasePlot(BaseDisplay):
    customise = None

    @abstractmethod
    def data(self, engine, filters=()):
        """Return the primary Polars frame, also used by DataTable.from_plot."""

    @abstractmethod
    def figure_from_data(self, frame, metrics=None):
        """Build a Plotly figure from a primary frame without querying."""

    def figure(self, engine, filters=()):
        figure = self.figure_from_data(self.data(engine, filters), engine.metrics)
        figure.update_layout(template=template(),title=self.title or self.name)
        if self.customise:
            self.customise(figure)
        return figure

    def render(self, engine, filters=(), *, key=None):
        import streamlit as st
        st.plotly_chart(self.figure(engine, filters), key=key or self.name)



def _metric_names(value, *, required=False):
    names = (value,) if isinstance(value, str) else tuple(value)
    if (required and not names) or len(set(names)) != len(names) or any(not isinstance(n, str) or not n for n in names):
        raise ValueError("Expected unique metric names" + (" (at least one)" if required else ""))
    return names



def _layout(figure, title):
    """Shared Plotly defaults; each wrapper owns its own figure and data preparation."""
    figure.update_layout(template=template(), title=title, legend=dict(orientation="h", y=-.3, yanchor="top"),
                         margin=dict(b=160), height=550)
    figure.update_xaxes(automargin=True, title_standoff=20)
    figure.update_yaxes(automargin=True)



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


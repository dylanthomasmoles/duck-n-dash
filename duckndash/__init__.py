"""Code-first Streamlit dashboards, powered by DuckDB.

Authoring guide:
https://github.com/dylanthomasmoles/duck-n-dash/blob/826b2af89b4ec90ed470b59478b94fea85169c48/docs/authoring.md

Offline: the installed duckndash/quickstart.py is a complete dashboard.
Copy it to your project and run it with Streamlit.
"""
from .models import (
    BinSpec, CalendarWindow, Column, Control, Dataset, DataView, DateAnnotation,
    DatetimeAnnotation, DerivedMetric, DoubleLiftResult, DurationWindow,
    Metric, NumericWindow, Predicate, QuerySpec, ROCResult, RollingMetric,
)
from . import metrics
from .base import BaseDisplay
from .views import Aggregate, operation
from .engine import DuckDBEngine
from .plots import (
    BasePlot, BarPlot, BoxPlot, DoubleLiftPlot, HeatmapPlot, HistogramPlot,
    LinePlot, OneWayPlot, ROCPlot, ScatterPlot, TimeSeriesPlot, XYPlot,
)
from .displays import BootstrapDisplay, DataTable, KPICard, ScenarioTable
from .bootstrap import BootstrapSpec, BootstrapResult
from .ui import ControlGroup, Dashboard, Filter, FilterGroup, Markdown, PlotGroup, Row
from .app import run

__all__ = [
    "Aggregate", "operation", "BootstrapSpec", "BootstrapResult", "BootstrapDisplay",
    "run", "ROCPlot", "ROCResult", "BaseDisplay", "BasePlot", "ScatterPlot",
    "LinePlot", "Column", "metrics", "DateAnnotation", "DatetimeAnnotation",
    "DurationWindow", "DoubleLiftResult", "HeatmapPlot", "DoubleLiftPlot",
    "DataTable", "ScenarioTable", "KPICard", "Dataset", "DataView", "Metric", "DerivedMetric",
    "RollingMetric", "CalendarWindow", "NumericWindow", "Predicate", "QuerySpec",
    "BinSpec", "DuckDBEngine", "BarPlot", "HistogramPlot", "BoxPlot", "PlotGroup",
    "Control", "ControlGroup", "TimeSeriesPlot", "XYPlot", "OneWayPlot", "Filter",
    "FilterGroup", "Dashboard", "Markdown", "Row",
]

from .plots.style import (
    PlotStyle, LineStyle, MarkerStyle, SeriesStyle, AxisStyle, LegendStyle, HeatmapStyle
)

__all__ += ['PlotStyle', 'LineStyle', 'MarkerStyle', 'SeriesStyle', 'AxisStyle', 'LegendStyle', 'HeatmapStyle']

from .theme import ThemeColour

__all__ += ["ThemeColour"]

from .reports import ReportSection, ReportSnapshot

__all__ += ["ReportSection", "ReportSnapshot"]

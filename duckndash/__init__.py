"""Code-first Streamlit dashboards, powered by DuckDB."""
from .models import (
    BinSpec, CalendarWindow, Column, Control, Dataset, DateAnnotation,
    DatetimeAnnotation, DerivedMetric, DoubleLiftResult, DurationWindow,
    Metric, NumericWindow, Predicate, QuerySpec, ROCResult, RollingMetric,
)
from . import metrics
from .base import BaseDisplay
from .engine import DuckDBEngine
from .plots import (
    BasePlot, BarPlot, BoxPlot, DoubleLiftPlot, HeatmapPlot, HistogramPlot,
    LinePlot, OneWayPlot, ROCPlot, ScatterPlot, TimeSeriesPlot, XYPlot,
)
from .displays import DataTable, KPICard, ScenarioTable
from .ui import ControlGroup, Dashboard, Filter, FilterGroup, PlotGroup
from .app import run

__all__ = [
    "run", "ROCPlot", "ROCResult", "BaseDisplay", "BasePlot", "ScatterPlot",
    "LinePlot", "Column", "metrics", "DateAnnotation", "DatetimeAnnotation",
    "DurationWindow", "DoubleLiftResult", "HeatmapPlot", "DoubleLiftPlot",
    "DataTable", "ScenarioTable", "KPICard", "Dataset", "Metric", "DerivedMetric",
    "RollingMetric", "CalendarWindow", "NumericWindow", "Predicate", "QuerySpec",
    "BinSpec", "DuckDBEngine", "BarPlot", "HistogramPlot", "BoxPlot", "PlotGroup",
    "Control", "ControlGroup", "TimeSeriesPlot", "XYPlot", "OneWayPlot", "Filter",
    "FilterGroup", "Dashboard",
]

from .plots.style import (
    PlotStyle, LineStyle, MarkerStyle, SeriesStyle, SeriesSelector, AxisStyle, LegendStyle, BarLabels, StackTotals, PointLabels, HeatmapStyle
)

__all__ += ['PlotStyle', 'LineStyle', 'MarkerStyle', 'SeriesStyle', 'SeriesSelector', 'AxisStyle', 'LegendStyle', 'BarLabels', 'StackTotals', 'PointLabels', 'HeatmapStyle']

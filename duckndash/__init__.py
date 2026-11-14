"""Code-first Streamlit dashboards, powered by DuckDB."""
from .models import DateAnnotation, DatetimeAnnotation, DurationWindow, DoubleLiftResult, Control, BinSpec, Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow, NumericWindow, Predicate, QuerySpec
from .engine import DuckDBEngine
from .plots import OneWayPlot, XYPlot, TimeSeriesPlot, BarPlot, HistogramPlot, BoxPlot, HeatmapPlot, DoubleLiftPlot
from .displays import DataTable, ScenarioTable, KPICard
from .ui import Dashboard, Filter, FilterGroup, ControlGroup, PlotGroup

__all__ = ["DateAnnotation", "DatetimeAnnotation", "DurationWindow", "DoubleLiftResult", "HeatmapPlot", "DoubleLiftPlot", "DataTable", "ScenarioTable", "KPICard", "Dataset", "Metric", "DerivedMetric", "RollingMetric", "CalendarWindow", "NumericWindow", "Predicate", "QuerySpec", "BinSpec", "DuckDBEngine",
           "BarPlot", "HistogramPlot", "BoxPlot", "PlotGroup", "Control", "ControlGroup", "TimeSeriesPlot", "XYPlot", "OneWayPlot", "Filter", "FilterGroup", "Dashboard"]

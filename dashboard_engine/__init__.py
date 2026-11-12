"""Code-first Streamlit dashboards, powered by DuckDB."""
from .models import Control, BinSpec, Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow, NumericWindow, Predicate, QuerySpec
from .engine import DuckDBEngine
from .plots import OneWayPlot, XYPlot, TimeSeriesPlot, BarPlot, HistogramPlot, BoxPlot
from .ui import Dashboard, Filter, FilterGroup, ControlGroup, PlotGroup

__all__ = ["Dataset", "Metric", "DerivedMetric", "RollingMetric", "CalendarWindow", "NumericWindow", "Predicate", "QuerySpec", "BinSpec", "DuckDBEngine",
           "BarPlot", "HistogramPlot", "BoxPlot", "PlotGroup", "Control", "ControlGroup", "TimeSeriesPlot", "XYPlot", "OneWayPlot", "Filter", "FilterGroup", "Dashboard"]

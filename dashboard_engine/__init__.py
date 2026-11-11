"""Code-first Streamlit dashboards, powered by DuckDB."""
from .models import BinSpec, Dataset, Metric, DerivedMetric, RollingMetric, CalendarWindow, NumericWindow, Predicate, QuerySpec
from .engine import DuckDBEngine
from .plots import OneWayPlot, XYPlot
from .ui import Dashboard, Filter, FilterGroup

__all__ = ["Dataset", "Metric", "DerivedMetric", "RollingMetric", "CalendarWindow", "NumericWindow", "Predicate", "QuerySpec", "BinSpec", "DuckDBEngine",
           "XYPlot", "OneWayPlot", "Filter", "FilterGroup", "Dashboard"]

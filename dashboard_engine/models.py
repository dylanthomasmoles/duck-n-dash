"""Declarative, Streamlit-independent dashboard specifications."""
from dataclasses import dataclass
from datetime import date
from glob import glob
from pathlib import Path
from math import isfinite, isnan
from typing import Any, Literal


@dataclass(frozen=True)
class Control:
    """An author variable exposed as a dashboard input."""
    name: str
    widget: str
    default: Any
    label: str | None = None
    options: tuple | None = None


def resolve_controls(value, values):
    """Copy definitions, substituting applied values without mutating authors' objects."""
    from dataclasses import fields, is_dataclass, replace
    if isinstance(value, Control):
        if value.name not in values:
            raise ValueError(f"Unregistered control: {value.name}")
        return values[value.name]
    if is_dataclass(value) and not isinstance(value, type):
        return replace(value, **{f.name: resolve_controls(getattr(value, f.name), values)
                                 for f in fields(value) if f.init})
    if isinstance(value, tuple):
        return tuple(resolve_controls(v, values) for v in value)
    if isinstance(value, list):
        return [resolve_controls(v, values) for v in value]
    return value


def has_control(value):
    from dataclasses import fields, is_dataclass
    if isinstance(value, Control):
        return True
    if is_dataclass(value):
        return any(has_control(getattr(value, f.name)) for f in fields(value))
    if isinstance(value, (tuple, list)):
        return any(has_control(v) for v in value)
    return False


@dataclass(frozen=True)
class Dataset:
    paths: str | tuple[str, ...]
    preparation_sql: str = "SELECT * FROM source"
    time_column: str | None = None
    missing_dates: Literal["unknown", "no_activity"] = "unknown"

    def __post_init__(self):
        if self.missing_dates not in {"unknown", "no_activity"}:
            raise ValueError("missing_dates must be unknown or no_activity")

    def files(self):
        patterns = (self.paths,) if isinstance(self.paths, str) else self.paths
        files = sorted({str(Path(p).resolve()) for pattern in patterns for p in glob(pattern)})
        if not files:
            raise FileNotFoundError(f"No Parquet files match {patterns!r}")
        return files

    def version(self):
        return tuple((p, Path(p).stat().st_size, Path(p).stat().st_mtime_ns) for p in self.files())

    def schema(self):
        from .engine import DuckDBEngine
        with DuckDBEngine(self) as engine:
            return engine.schema()


@dataclass(frozen=True)
class Metric:
    name: str
    formula: str
    alias: str | None = None
    format: str | None = None  # Plotly/D3 tick and hover format
    null_value: float | None = None
    additive: bool = False
    scope: str | None = None

    def __post_init__(self):
        if not self.name or self.name.startswith("__de_"):
            raise ValueError("Metric name must be nonempty and cannot start with __de_")
        if self.null_value is not None and not isfinite(self.null_value):
            raise ValueError("null_value must be finite")

    @property
    def label(self):
        return self.alias or self.name


@dataclass(frozen=True)
class DerivedMetric(Metric):
    """Scalar SQL expression referencing other registered metric names."""

    def __post_init__(self):
        super().__post_init__()
        if self.scope is not None:
            raise ValueError("Derived metrics inherit scopes from their dependencies")


@dataclass(frozen=True)
class CalendarWindow:
    grain: Literal["days", "weeks", "months", "years"] | Control = "days"
    periods: int | Control | None = None
    column: str | None = None

    def __post_init__(self):
        if has_control(self):
            return
        defaults = {"days": 7, "weeks": 4, "months": 3, "years": 2}
        if self.grain not in defaults:
            raise ValueError("CalendarWindow grain must be days, weeks, months or years")
        if self.periods is None:
            object.__setattr__(self, "periods", defaults[self.grain])
        if isinstance(self.periods, bool) or not isinstance(self.periods, int) or self.periods < 1:
            raise ValueError("CalendarWindow periods must be a positive integer")


@dataclass(frozen=True)
class NumericWindow:
    width: float | Control
    column: str | None = None

    def __post_init__(self):
        if has_control(self):
            return
        if isinstance(self.width, bool) or not isfinite(self.width) or self.width <= 0:
            raise ValueError("NumericWindow width must be positive and finite")


@dataclass(frozen=True)
class RollingMetric:
    metric: Metric | str
    window: CalendarWindow | NumericWindow = CalendarWindow()
    name: str | None = None
    alias: str | None = None
    format: str | None = None
    null_value: float | None = None
    additive: bool | None = None

    def __post_init__(self):
        if not isinstance(self.metric, (Metric, str)) or isinstance(self.metric, str) and not self.metric:
            raise ValueError("RollingMetric source must be a Metric, DerivedMetric or registered name")
        if not isinstance(self.window, (CalendarWindow, NumericWindow)):
            raise ValueError("RollingMetric requires a CalendarWindow or NumericWindow")
        source = self.metric.name if isinstance(self.metric, Metric) else self.metric
        if has_control(self.window):
            if self.name is None:
                raise ValueError("Configurable rolling metrics require an explicit name")
            Metric(self.name, "", null_value=self.null_value)
            return
        suffix = (f"{self.window.periods}{self.window.grain[0]}" if isinstance(self.window, CalendarWindow)
                  else f"range{self.window.width:g}")
        if self.name is None:
            object.__setattr__(self, "name", f"{source}_{suffix}")
        Metric(self.name, "", null_value=self.null_value)  # common name/value validation

    @property
    def scope(self):
        return None  # dependencies retain their own scopes

    @property
    def label(self):
        return self.alias or self.name


@dataclass(frozen=True)
class Predicate:
    column: str
    operator: Literal["eq", "in", "range"]
    value: Any
    scope: str | None = None


@dataclass(frozen=True)
class QuerySpec:
    metrics: tuple[str, ...]
    x: str | None = None
    grain: Literal["daily", "weekly", "monthly", "annually", "overall"] = "overall"
    group_by: tuple[str, ...] = ()
    filters: tuple[Predicate, ...] = ()
    start: date | None = None
    end: date | None = None

    def __post_init__(self):
        if self.grain not in {"daily", "weekly", "monthly", "annually", "overall"}:
            raise ValueError("Unsupported grain")
        if self.start and self.end and self.start > self.end:
            raise ValueError("start must precede end")


@dataclass(frozen=True)
class BinSpec:
    mode: Literal["equal_width", "quantile", "explicit"] = "equal_width"
    n: int = 10
    inner_fraction: float = .98
    edges: tuple[float, ...] = ()
    labels: tuple[str, ...] = ()

    def __post_init__(self):
        if self.mode not in {"equal_width", "quantile", "explicit"}:
            raise ValueError("Unsupported bin mode")
        if self.n < 1 or not 0 < self.inner_fraction <= 1:
            raise ValueError("Invalid bin count or inner_fraction")
        if self.mode == "explicit":
            if len(self.edges) < 2 or any(isnan(v) for v in self.edges) or any(a >= b for a, b in zip(self.edges, self.edges[1:])):
                raise ValueError("Explicit edges must be strictly increasing")
            if self.labels and len(self.labels) != len(self.edges) - 1:
                raise ValueError("Supply one label per interval")
        if len(set(self.labels)) != len(self.labels):
            raise ValueError("Bin labels must be unique")
        if "Outside bins" in self.labels:
            raise ValueError("Outside bins is a reserved bin label")


@dataclass(frozen=True)
class DoubleLiftResult:
    """Aggregate buckets plus population diagnostics; no source observations."""
    buckets: Any
    diagnostics: dict

    def clone(self):
        return DoubleLiftResult(self.buckets.clone(), dict(self.diagnostics))

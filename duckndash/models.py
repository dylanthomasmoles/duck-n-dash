"""Declarative, Streamlit-independent dashboard specifications."""
from __future__ import annotations
from dataclasses import dataclass, field
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, time, timedelta
from glob import glob
from pathlib import Path
from math import isfinite, isnan
from decimal import Decimal
from typing import Any, Iterable, Literal


_render_manifest = ContextVar('dataset_render_manifest', default=None)


@contextmanager
def _dataset_render(dataset):
    # Resolve lazily so source I/O runs under the dashboard's spinner.
    token = _render_manifest.set([dataset, None])
    try:
        yield
    finally:
        _render_manifest.reset(token)


def naive_datetime(value):
    import re
    if isinstance(value, str):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?', value):
            raise ValueError('Expected a timezone-free ISO datetime with a time component')
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.tzinfo is not None:
        raise ValueError('Expected a timezone-free datetime')
    return value


@dataclass(frozen=True)
class _NanosecondBound:
    """An exact, inclusive internal query bound."""

    value: int


def time_bound_ns(value, *, upper=False):
    if isinstance(value, _NanosecondBound):
        return value.value
    if isinstance(value, datetime):
        instant = naive_datetime(value)
    elif isinstance(value, date):
        instant = datetime.combine(value, time())
    else:
        raise ValueError('Time bounds must be date or timezone-free datetime values')
    delta = instant - datetime(1970, 1, 1)
    result = (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000
    return result + (86_400_000_000_000 - 1 if upper and not isinstance(value, datetime) else 0)


def ns_iso(value):
    seconds, fraction = divmod(int(value), 1_000_000_000)
    return (datetime(1970, 1, 1) + timedelta(seconds=seconds)).isoformat() + f'.{fraction:09d}'


def _validate_annotation_style(position, vertical, max_width):
    if position not in ('top', 'bottom', 'inside top', 'inside bottom'):
        raise ValueError("Annotation position must be 'top', 'bottom', 'inside top', or 'inside bottom'")
    if not isinstance(vertical, bool):
        raise TypeError("Annotation vertical must be boolean")
    if max_width is not None:
        if isinstance(max_width, bool) or not isinstance(max_width, int):
            raise TypeError("Annotation max_width must be a positive integer in pixels or None")
        if max_width <= 0:
            raise ValueError("Annotation max_width must be positive")


@dataclass(frozen=True)
class DateAnnotation:
    at: date | str
    text: str
    position: Literal["top", "bottom", "inside top", "inside bottom"] = field(default="top", kw_only=True)
    vertical: bool = field(default=False, kw_only=True)
    max_width: int | None = field(default=None, kw_only=True)

    def __post_init__(self):
        _validate_annotation_style(self.position, self.vertical, self.max_width)
        import re
        value = self.at
        if isinstance(value, str):
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                raise ValueError('DateAnnotation requires yyyy-mm-dd')
            value = date.fromisoformat(value)
        if not isinstance(value, date) or isinstance(value, datetime):
            raise ValueError('DateAnnotation requires a date, not a datetime')
        object.__setattr__(self, 'at', value)


@dataclass(frozen=True)
class DatetimeAnnotation:
    at: datetime | str
    text: str
    position: Literal["top", "bottom", "inside top", "inside bottom"] = field(default="top", kw_only=True)
    vertical: bool = field(default=False, kw_only=True)
    max_width: int | None = field(default=None, kw_only=True)

    def __post_init__(self):
        _validate_annotation_style(self.position, self.vertical, self.max_width)
        object.__setattr__(self, 'at', naive_datetime(self.at))


@dataclass(frozen=True)
class DurationWindow:
    seconds: int | None = None
    minutes: int | None = None
    hours: int | None = None
    column: str | None = None

    def __post_init__(self):
        selected = [v for v in (self.seconds, self.minutes, self.hours) if v is not None]
        if len(selected) != 1:
            raise ValueError('DurationWindow requires exactly one of seconds, minutes or hours')
        value = selected[0]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError('Duration must be a positive integer')

    @property
    def unit(self):
        return next(unit for unit in ('seconds', 'minutes', 'hours') if getattr(self, unit) is not None)

    @property
    def periods(self):
        return getattr(self, self.unit)

    @property
    def nanoseconds(self):
        return self.periods * {'seconds': 1, 'minutes': 60, 'hours': 3600}[self.unit] * 1_000_000_000


@dataclass(frozen=True)
class Column:
    """SQL or a column-bound BinSpec evaluated in declaration order."""
    name: str
    expression: str | BinSpec

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip() or self.name.lower().startswith('__de_'):
            raise ValueError('Column requires a nonempty, non-reserved name')
        if isinstance(self.expression, BinSpec):
            if self.expression.column is None:
                raise ValueError('Column requires a column-bound BinSpec')
        elif not isinstance(self.expression, str) or not self.expression.strip():
            raise ValueError('Column requires a SQL expression or column-bound BinSpec')


@dataclass(frozen=True)
class Dataset:
    paths: str | tuple[str, ...]
    preparation_sql: str = "SELECT * FROM source"
    columns: tuple[Column, ...] = ()
    post_filter_columns: tuple[Column, ...] = ()

    def __post_init__(self):
        for stage in ('columns', 'post_filter_columns'):
            definitions = tuple(getattr(self, stage))
            if any(not isinstance(c, Column) for c in definitions):
                raise TypeError(f'Dataset.{stage} must contain Column definitions')
            object.__setattr__(self, stage, definitions)
        names = [c.name.lower() for c in self.columns + self.post_filter_columns]
        if len(set(names)) != len(names):
            raise ValueError('Column names must be unique across both stages')

    def files(self):
        patterns = (self.paths,) if isinstance(self.paths, str) else self.paths
        files = sorted({str(Path(p).resolve(strict=True)) for pattern in patterns for p in glob(pattern)})
        if not files:
            raise FileNotFoundError(f"No Parquet files match {patterns!r}")
        return files

    def version(self):
        records = []
        for path in self.files():
            stat = Path(path).stat()
            records.append((path, stat.st_size, stat.st_mtime_ns))
        return tuple(records)

    def _manifest(self):
        render = _render_manifest.get()
        if render is None or render[0] != self:
            return self.version()
        if render[1] is None:
            render[1] = self.version()
        return render[1]

    def _invalidate_render_manifest(self):
        render = _render_manifest.get()
        if render is not None and render[0] == self:
            render[1] = None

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
    scope: str | None = None
    fill: Literal['activity', 'all'] = 'activity'
    exclude_group_by: tuple[str, ...] = field(default=(), kw_only=True)

    def __post_init__(self):
        if not self.name or self.name.startswith("__de_"):
            raise ValueError("Metric name must be nonempty and cannot start with __de_")
        if self.null_value is not None and not isfinite(self.null_value):
            raise ValueError("null_value must be finite")
        if self.fill not in ('activity', 'all'):
            raise ValueError('fill must be activity or all')
        groups = ((self.exclude_group_by,) if isinstance(self.exclude_group_by, str)
                  else tuple(self.exclude_group_by))
        if any(not isinstance(group, str) or not group.strip() for group in groups):
            raise ValueError('exclude_group_by requires nonempty column names')
        if len(set(groups)) != len(groups):
            raise ValueError('exclude_group_by column names must be unique')
        object.__setattr__(self, 'exclude_group_by', groups)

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
        if self.exclude_group_by:
            raise ValueError("Set exclude_group_by on a derived metric's base metrics")


@dataclass(frozen=True)
class CalendarWindow:
    grain: Literal["days", "weeks", "months", "years"] = "days"
    periods: int | None = None
    column: str | None = None

    def __post_init__(self):
        defaults = {"days": 7, "weeks": 4, "months": 3, "years": 2}
        if self.grain not in defaults:
            raise ValueError("CalendarWindow grain must be days, weeks, months or years")
        if self.periods is None:
            object.__setattr__(self, "periods", defaults[self.grain])
        if isinstance(self.periods, bool) or not isinstance(self.periods, int) or self.periods < 1:
            raise ValueError("CalendarWindow periods must be a positive integer")


@dataclass(frozen=True)
class NumericWindow:
    width: float
    column: str | None = None

    def __post_init__(self):
        if isinstance(self.width, bool) or not isfinite(self.width) or self.width <= 0:
            raise ValueError("NumericWindow width must be positive and finite")


@dataclass(frozen=True)
class RollingMetric:
    metric: Metric | str
    window: CalendarWindow | NumericWindow | DurationWindow = CalendarWindow()
    name: str | None = None
    alias: str | None = None
    format: str | None = None
    fill: Literal['activity', 'all'] | None = None

    def __post_init__(self):
        if self.fill is not None and self.fill not in ('activity', 'all'):
            raise ValueError('fill must be activity or all')
        if not isinstance(self.metric, (Metric, str)) or isinstance(self.metric, str) and not self.metric:
            raise ValueError("RollingMetric source must be a Metric, DerivedMetric or registered name")
        if not isinstance(self.window, (CalendarWindow, NumericWindow, DurationWindow)):
            raise ValueError("RollingMetric requires a CalendarWindow, DurationWindow or NumericWindow")
        source = self.metric.name if isinstance(self.metric, Metric) else self.metric
        suffix = (f"{self.window.periods}{self.window.grain[0]}" if isinstance(self.window, CalendarWindow)
                  else (f"{self.window.periods}{dict(seconds='s', minutes='min', hours='h')[self.window.unit]}"
                        if isinstance(self.window, DurationWindow) else f"range{self.window.width:g}"))
        if self.name is None:
            object.__setattr__(self, "name", f"{source}_{suffix}")
        Metric(self.name, "")  # common name/value validation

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
    grain: Literal["second", "minute", "hourly", "daily", "weekly", "monthly", "annually", "overall"] = "overall"
    group_by: GroupBy = ()
    filters: tuple[Predicate, ...] = ()
    start: date | datetime | None = None
    end: date | datetime | None = None
    _bands: tuple[BinSpec, ...] = field(default=(), kw_only=True)

    def __post_init__(self):
        object.__setattr__(self, 'group_by', normalize_groups(self.group_by))
        if self.grain not in {"second", "minute", "hourly", "daily", "weekly", "monthly", "annually", "overall"}:
            raise ValueError("Unsupported grain")
        if self.grain != 'overall' and (not isinstance(self.x, str) or not self.x.strip()):
            raise ValueError('Temporal queries require an explicit x column')
        if self.grain == 'overall' and (self.start is not None or self.end is not None):
            raise ValueError('Overall queries do not accept start/end; use a range Predicate on an explicit date column')
        if self.start is not None:
            time_bound_ns(self.start)
        if self.end is not None:
            time_bound_ns(self.end, upper=True)
        if self.start and self.end and time_bound_ns(self.start) > time_bound_ns(self.end, upper=True):
            raise ValueError("start must precede end")


@dataclass(frozen=True)
class DataView:
    """A reusable query over the dashboard's master dataset."""

    name: str
    query: QuerySpec

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("DataView requires a nonempty name")
        if not isinstance(self.query, QuerySpec):
            raise TypeError("DataView requires a QuerySpec")
        if not self.query.metrics or len(set(self.query.metrics)) != len(self.query.metrics):
            raise ValueError("DataView requires at least one metric, without duplicates")


def reference_grain(metric, grain):
    if isinstance(metric, RollingMetric):
        window = metric.window
        if isinstance(window, CalendarWindow):
            return dict(days='daily', weeks='weekly', months='monthly', years='annually')[window.grain]
        if isinstance(window, DurationWindow):
            return dict(seconds='second', minutes='minute', hours='hourly')[window.unit]
    return grain


def validate_reference_boundaries(boundaries, grain):
    for boundary in boundaries:
        ns = time_bound_ns(boundary)
        quantum = {'second': 1_000_000_000, 'minute': 60_000_000_000,
                   'hourly': 3_600_000_000_000}.get(grain, 86_400_000_000_000)
        aligned = (ns % quantum == 0
                   and (grain != 'weekly' or boundary.weekday() == 0)
                   and (grain != 'monthly' or boundary.day == 1)
                   and (grain != 'annually' or (boundary.month, boundary.day) == (1, 1)))
        if not aligned:
            raise ValueError(f"Reference period {boundary} must align to {grain} grain")


def reference_modes(value, names, metrics=None):
    """Validate public modes and resolve effective calculations when a registry is available."""
    from collections.abc import Mapping
    if value is False:
        return {}
    if value is True:
        value = 'period'
    if isinstance(value, str):
        value = dict.fromkeys(names, value)
    if not isinstance(value, Mapping):
        raise ValueError('average_lines must be False, True, mean, period, or a metric-to-mode mapping')
    if set(value).difference(names):
        raise ValueError(f'Unknown reference metrics: {set(value).difference(names)}')
    if any(mode == 'overall' for mode in value.values()):
        raise ValueError("Reference mode 'overall' was removed. Use 'period' for a whole-period derived metric "
                         "or 'mean' for an average of source periods.")
    if any(mode not in ('mean', 'period') for mode in value.values()):
        raise ValueError('Reference mode must be mean or period')
    selected = {}
    for name in names:
        if name not in value:
            continue
        mode = value[name]
        if metrics is not None:
            source = metrics[name]
            if isinstance(source, RollingMetric):
                source = metrics[source.metric]
            if not isinstance(source, DerivedMetric):
                mode = 'mean'
        selected[name] = mode
    return selected


@dataclass(frozen=True)
class BinSpec:
    """Numeric intervals for a plot axis or a named/inline grouping column."""
    mode: Literal["equal_width", "quantile", "explicit"] = "equal_width"
    n: int = 10
    lower_quantile: float = .01
    upper_quantile: float = .99
    show_tails: bool = True
    edges: tuple[int | float | Decimal, ...] = ()
    labels: tuple[str, ...] = ()
    column: str | None = field(default=None, kw_only=True)
    _edge_types: tuple[type, ...] = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, 'edges', tuple(self.edges))
        object.__setattr__(self, '_edge_types', tuple(type(edge) for edge in self.edges))
        object.__setattr__(self, 'labels', tuple(self.labels))
        if self.column is not None and (not isinstance(self.column, str) or not self.column.strip()
                                        or self.column.lower().startswith('__de_')):
            raise ValueError('BinSpec.column must be a nonempty, non-reserved column name')
        if any(not isinstance(label, str) for label in self.labels):
            raise TypeError('Bin labels must be strings')
        if self.mode not in {"equal_width", "quantile", "explicit"}:
            raise ValueError("Unsupported bin mode")
        if (isinstance(self.n, bool) or not isinstance(self.n, int) or self.n < 1
                or isinstance(self.lower_quantile, bool) or isinstance(self.upper_quantile, bool)
                or not 0 <= self.lower_quantile < self.upper_quantile <= 1):
            raise ValueError("Invalid bin count or quantile bounds")
        if not isinstance(self.show_tails, bool):
            raise TypeError('show_tails must be boolean')
        if self.mode == "explicit":
            if (self.lower_quantile, self.upper_quantile) != (.01, .99):
                raise ValueError('Explicit bins cannot specify quantile bounds')
            if len(self.edges) < 2 or any(isnan(v) for v in self.edges) or any(a >= b for a, b in zip(self.edges, self.edges[1:])):
                raise ValueError("Explicit edges must be strictly increasing")
            if self.labels and len(self.labels) != len(self.edges) - 1:
                raise ValueError("Supply one label per interval")
        if len(set(self.labels)) != len(self.labels):
            raise ValueError("Bin labels must be unique")
        if self.labels and self.mode != 'explicit':
            raise ValueError('Custom labels require explicit bin edges')


GroupBy = str | BinSpec | Iterable[str | BinSpec]


def validate_bin_axis(column, spec):
    if spec is not None and spec.column is not None and spec.column != column:
        raise ValueError(f'BinSpec source {spec.column!r} does not match {column!r}')


def group_name(group):
    return group if isinstance(group, str) else f'{group.column}_band'


def group_names(groups):
    return tuple(group_name(group) for group in groups)


def normalize_groups(value):
    groups = (value,) if isinstance(value, (str, BinSpec)) else tuple(value)
    if any(not ((isinstance(group, str) and group.strip()) or
                (isinstance(group, BinSpec) and group.column is not None)) for group in groups):
        raise ValueError('Expected column names or column-bound BinSpec groupings')
    names = [name.lower() for name in group_names(groups)]
    if len(set(names)) != len(names):
        raise ValueError('Duplicate grouping column names; declare distinct named bands')
    if any(name.startswith('__de_') for name in names):
        raise ValueError('Grouping column names cannot be reserved')
    return groups


@dataclass(frozen=True)
class DoubleLiftResult:
    """Aggregate buckets plus population diagnostics; no source observations."""
    buckets: Any
    diagnostics: dict

    def clone(self):
        return DoubleLiftResult(self.buckets.clone(), dict(self.diagnostics))


@dataclass(frozen=True)
class ROCResult:
    """Exact tied-threshold curves, separate per-model AUC and diagnostics."""
    curves: Any
    auc: Any
    diagnostics: dict

    def clone(self):
        from copy import deepcopy
        return ROCResult(self.curves.clone(), self.auc.clone(), deepcopy(self.diagnostics))

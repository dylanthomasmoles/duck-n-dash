"""Shared, render-local access to DataView results."""
from dataclasses import replace

from duckdb import OutOfMemoryException

from .models import DataView


class ViewResults:
    def __init__(self, engine, filters):
        self.engine = engine
        self.filters = tuple(filters)
        self.frames = {}

    @property
    def metrics(self):
        return self.engine.metrics

    def spec(self, view, metrics=None):
        spec = replace(view.query, filters=self.filters + tuple(view.query.filters))
        if metrics is None:
            return spec
        missing = set(metrics).difference(spec.metrics)
        if missing:
            raise ValueError(f"DataView {view.name!r} does not return: {', '.join(sorted(missing))}")
        return replace(spec, metrics=metrics)

    def frame(self, view, metrics=None):
        projection = self.spec(view, metrics)
        spec = self.spec(view) if metrics is not None else projection
        key = repr(spec)
        if key not in self.frames:
            try:
                self.frames[key] = self.engine.query(spec)
            except OutOfMemoryException as error:
                raise OutOfMemoryException(
                    f"DataView {view.name!r} exceeded the memory limit. Narrow its metrics, date range, or grouping. {error}"
                ) from error
        axis = (projection.x,) if projection.x is not None else ()
        return self.frames[key].select(*axis, *projection.group_by, *projection.metrics)


def view_results(engine, filters):
    return engine if isinstance(engine, ViewResults) else ViewResults(engine, filters)


def check_view_binding(view, options=(), query_options=()):
    if not isinstance(view, DataView):
        raise TypeError("Expected a DataView object")
    conflicts = sorted(set(options).intersection(query_options))
    if conflicts:
        raise TypeError(f"Unsupported options for a view-backed display: {', '.join(conflicts)}")

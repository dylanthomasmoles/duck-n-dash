"""Public non-Plotly display contract."""
from abc import ABC, abstractmethod


class BaseDisplay(ABC):
    name: str
    title: str | None = None
    supports_scopes = True

    @abstractmethod
    def render(self, engine, filters=(), *, key=None):
        """Render under the dashboard's applied filters and unique widget key."""



def __getattr__(name):
    # Preserve the original extension import without a plotting-package cycle.
    if name == "BasePlot":
        from .plots.base import BasePlot
        return BasePlot
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["BaseDisplay", "BasePlot"]

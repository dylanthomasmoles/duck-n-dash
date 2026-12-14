"""Request and presentation contract for displays."""
from .views import ViewResults


class BaseDisplay:
    name: str
    title: str | None = None
    supports_scopes = True
    # Opt in when chart=True declares a complete replacement for primary data.
    chart_uses_own_primary = False

    def __new__(cls, *args, **kwargs):
        for name, replacement in (
            ('data', 'data_requests() and prepare_data()'),
            ('render', 'render_from_results()'),
            ('report_sections', 'report_from_results()'),
        ):
            if getattr(cls, name) is not getattr(BaseDisplay, name):
                raise TypeError(f'{cls.__name__}.{name}() is a legacy execution override. '
                                f'Migrate to {replacement}.')
        return super().__new__(cls)

    def data_requests(self, *, chart=True):
        """Declare named requests. With chart=False, request only primary data."""
        return {}

    def prepare_data(self, results, metrics):
        """Return the primary frame used by the requested presentation."""
        return None

    def data(self, engine, filters=(), **options):
        frame, _, _ = ViewResults(engine).prepare(self, filters, chart=False, **options)
        return frame

    def render(self, engine, filters=(), *, key=None, **options):
        return self.render_from_results(*ViewResults(engine).prepare(self, filters, **options), key=key)

    def report_sections(self, engine, filters=()):
        return self.report_from_results(*ViewResults(engine).prepare(self, filters))

    def render_from_results(self, frame, results, metrics, *, key=None):
        raise TypeError(f'{type(self).__name__} must implement render_from_results().')

    def report_from_results(self, frame, results, metrics):
        raise TypeError(f'Display {self.name!r} does not support report export. Implement report_from_results().')


def __getattr__(name):
    # Preserve the original extension import without a plotting-package cycle.
    if name == "BasePlot":
        from .plots.base import BasePlot
        return BasePlot
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["BaseDisplay", "BasePlot"]

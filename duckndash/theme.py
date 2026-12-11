"""Use Streamlit's own render-time palette, with native Plotly outside an app."""
from dataclasses import dataclass

import plotly.io as pio
from contextlib import contextmanager
from contextvars import ContextVar

_report = ContextVar('report_theme', default=False)


_group_legend = ContextVar('group_legend', default=None)


@contextmanager
def legend_defaults(style):
    token = _group_legend.set(style)
    try:
        yield
    finally:
        _group_legend.reset(token)


def group_legend():
    return _group_legend.get()


def annotation_colours():
    active = _report.get()
    theme = active if isinstance(active, ReportTheme) else current_report_theme()
    background = theme.background
    if background.startswith('#') and len(background) == 7:
        try:
            r, g, b = (int(background[i:i+2], 16) for i in (1, 3, 5))
            background = f'rgba({r},{g},{b},0.85)'
        except ValueError:
            pass
    return theme.text, background


@contextmanager
def report_theme(theme=None):
    token = _report.set(theme or True)
    try:
        yield
    finally:
        _report.reset(token)



def _in_streamlit():
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    return get_script_run_ctx(suppress_warning=True) is not None


def template():
    if isinstance(_report.get(), ReportTheme):
        return _report.get().plotly_template()
    return 'streamlit' if not _report.get() and _in_streamlit() and 'streamlit' in pio.templates else 'plotly'


def series_color(index):
    # The Streamlit template's colour tokens are resolved in the browser from
    # TOML/chart settings, including light/dark changes. Do not hardcode its tokens.
    active = template()
    colors = (pio.templates[active] if isinstance(active, str) else active).layout.colorway
    return colors[index % len(colors)]


def trace_meta(role, *, metric=None, source=None, group=None):
    return dict(role=role,metric=metric,source=source,group=dict(group or {}))


@dataclass(frozen=True)
class ThemeColour:
    """A zero-based position in the active chart palette, resolved per figure."""
    index: int

    def __post_init__(self):
        if isinstance(self.index, bool) or not isinstance(self.index, int) or self.index < 0:
            raise ValueError('ThemeColour index must be a nonnegative integer')


def resolve_colour(colour):
    return series_color(colour.index) if isinstance(colour, ThemeColour) else colour


def neutral_color():
    """Mid-grey stays visible on both backgrounds without internal theme tokens."""
    return '#737373' if template() == 'streamlit' else '#808080'


@dataclass(frozen=True)
class ReportTheme:
    base: str = 'light'
    background: str = '#ffffff'
    secondary_background: str = '#f0f2f6'
    text: str = '#31333f'
    primary: str = '#ff4b4b'
    border: str = '#d6d6d9'
    font: str = 'sans-serif'
    categorical: tuple[str, ...] = ('#0068c9', '#83c9ff', '#ff2b2b', '#ffabab', '#29b09d', '#7defa1', '#ff8700', '#ffd16a', '#6d3fc0', '#d5dae5')
    sequential: tuple[str, ...] = ()

    def plotly_template(self):
        import plotly.graph_objects as go
        result = go.layout.Template(pio.templates['plotly_dark' if self.base == 'dark' else 'plotly_white'])
        result.layout.update(paper_bgcolor=self.background, plot_bgcolor=self.background,
                             font=dict(color=self.text, family=self.font), colorway=self.categorical)
        for axis in (result.layout.xaxis, result.layout.yaxis):
            axis.update(gridcolor=self.border, linecolor=self.border, zerolinecolor=self.border)
        if self.sequential:
            scale = [[i / max(1, len(self.sequential)-1), color] for i, color in enumerate(self.sequential)]
            if len(scale) == 1:
                scale = [[0, self.sequential[0]], [1, self.sequential[0]]]
            result.layout.colorscale.update(sequential=scale, sequentialminus=scale)
        return result


def current_report_theme():
    """Freeze configured theme values, using the viewer's reported light/dark mode."""
    import streamlit as st
    base = st.context.theme.type if _in_streamlit() else st.get_option('theme.base')
    base = base if base in ('light', 'dark') else 'light'
    def option(name):
        # Mode-specific values override the shared theme configuration.
        return st.get_option(f'theme.{base}.{name}') or st.get_option(f'theme.{name}')
    dark = base == 'dark'
    defaults = ReportTheme()
    return ReportTheme(
        base=base,
        background=option('backgroundColor') or ('#0e1117' if dark else defaults.background),
        secondary_background=option('secondaryBackgroundColor') or ('#262730' if dark else defaults.secondary_background),
        text=option('textColor') or ('#fafafa' if dark else defaults.text),
        primary=option('primaryColor') or defaults.primary,
        border=option('borderColor') or ('#46474f' if dark else defaults.border),
        font={'sans serif':'sans-serif', 'monospace':'monospace', 'serif':'serif'}.get(option('font'), option('font') or 'sans-serif'),
        categorical=tuple(option('chartCategoricalColors') or (('#83c9ff', '#0068c9', '#ffabab', '#ff2b2b', '#7defa1', '#29b09d', '#ffd16a', '#ff8700', '#6d3fc0', '#d5dae5') if dark else defaults.categorical)),
        sequential=tuple(option('chartSequentialColors') or ()),
    )

"""Use Streamlit's own render-time palette, with native Plotly outside an app."""
from dataclasses import dataclass

import plotly.io as pio


def _in_streamlit():
    from streamlit.runtime.scriptrunner import get_script_run_ctx
    return get_script_run_ctx(suppress_warning=True) is not None


def template():
    return 'streamlit' if _in_streamlit() and 'streamlit' in pio.templates else 'plotly'


def series_color(index):
    # The Streamlit template's colour tokens are resolved in the browser from
    # TOML/chart settings, including light/dark changes. Do not hardcode its tokens.
    colors = pio.templates[template()].layout.colorway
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
    """Use Streamlit's browser-resolved neutral token without hardcoding it."""
    if template() == 'streamlit':
        from streamlit.elements.lib.streamlit_plotly_theme import FADED_TEXT_05
        return FADED_TEXT_05
    return '#808080'

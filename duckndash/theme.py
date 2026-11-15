"""Use Streamlit's own render-time palette, with native Plotly outside an app."""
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

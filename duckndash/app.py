"""In-app runner; Streamlit still owns process startup, sessions and themes."""
import logging

import duckdb

from .ui import Dashboard


def run(dashboard, *, page_title=None, page_icon=None, caption=None, layout='wide',
        missing_data_message=None):
    """Render a Dashboard or zero-argument factory with consistent error handling."""
    import streamlit as st
    from streamlit.errors import StreamlitAPIException
    try:
        st.set_page_config(page_title=page_title or (dashboard.name if isinstance(dashboard,Dashboard) else 'DuckNDash'),
                           page_icon=page_icon,layout=layout)
        if caption:
            st.caption(caption)
        resolved = dashboard() if callable(dashboard) else dashboard
        if not isinstance(resolved,Dashboard):
            raise TypeError('run expects a Dashboard or a zero-argument factory returning one')
        resolved.render()
    except FileNotFoundError as error:
        st.error(missing_data_message or f'Dashboard data unavailable: {error}')
    except (ValueError,TypeError,duckdb.Error,StreamlitAPIException) as error:
        st.error(f'Dashboard configuration/data error: {error}')
    except Exception:
        # Streamlit stop/rerun exceptions derive from BaseException and propagate.
        logging.exception('Dashboard failed')
        st.error('Unable to load dashboard. Check the application logs for details.')

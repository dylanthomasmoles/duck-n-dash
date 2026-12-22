"""Exercise overlapping Apply requests in a real Streamlit browser session."""
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from urllib.request import urlopen

import polars as pl
from streamlit.testing.v1 import AppTest
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
from websockets.sync.client import connect


class RapidFilterRerunTests(unittest.TestCase):
    def wait_for(self, condition, *, timeout=10, diagnostic=lambda: ''):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if condition():
                return
            sleep(.01)
        self.fail(f'Timed out waiting for Streamlit.\n{diagnostic()}')

    @staticmethod
    def send_rerun(ws, state=None, selection=None, *, segment="All", action="Channel:Apply filters", show=True):
        message = BackMsg()
        request = message.rerun_script
        request.SetInParent()
        if selection is not None:
            request.page_script_hash = state['page_hash']
            widgets = request.widget_states.widgets
            widgets.add(id=state['Channel']).string_value = selection
            if segment != "All":
                widgets.add(id=state['Segment']).string_value = segment
            widgets.add(id=state[action]).trigger_value = True
            widgets.add(id=state['Show extra']).bool_value = show
            widgets.add(id=state['Displays']).string_array_value.data.extend(
                ('Quotes', 'Extra') if show else ('Quotes',))
        ws.send(message.SerializeToString())

    def receive_render(self, ws, state):
        state['metric_labels'] = []
        deadline = monotonic() + 15
        while monotonic() < deadline:
            message = ForwardMsg.FromString(ws.recv(timeout=max(.01, deadline - monotonic())))
            kind = message.WhichOneof('type')
            if kind == 'new_session':
                state['page_hash'] = message.new_session.page_script_hash
            elif kind == 'delta' and message.delta.HasField('new_element'):
                element = message.delta.new_element
                widget = element.WhichOneof('type')
                if widget in ('selectbox', 'multiselect', 'button', 'checkbox', 'download_button'):
                    item = getattr(element, widget)
                    if widget == 'button' and 'FormSubmitter:' in item.id:
                        group = item.id.split(':filter:')[1].split(':')[0]
                        state[f'{group}:{item.label}'] = item.id
                    else:
                        state[item.label] = item.id
                elif widget == 'metric':
                    state['metric_labels'].append(element.metric.label)
                    if element.metric.label != 'Extra':
                        state['metric'] = element.metric.body
                elif widget == 'exception':
                    self.fail(element.exception.message)
            elif kind == 'script_finished':
                if message.script_finished == ForwardMsg.FINISHED_EARLY_FOR_RERUN:
                    continue
                self.assertEqual(message.script_finished, ForwardMsg.FINISHED_SUCCESSFULLY)
                return
        self.fail('No completed render received')

    def receive_spinner(self, ws, text):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            message = ForwardMsg.FromString(ws.recv(timeout=max(.01, deadline - monotonic())))
            if (message.WhichOneof('type') == 'delta'
                    and message.delta.HasField('new_transient')
                    and any(text in e.spinner.text for e in message.delta.new_transient.elements)):
                return
        self.fail(f'No spinner containing {text!r} while query blocked')

    def test_failed_engine_replacement_preserves_previous_engine(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "quotes.parquet"
            pl.DataFrame({"channel": ["A", "B"]}).write_parquet(source)
            script = f"""
import duckndash as d
import streamlit as st
replace = st.checkbox("Replace engine")
d.run(d.Dashboard("Rapid", d.Dataset({str(source)!r} if not replace
       else {str(source) + '.missing'!r}), (d.Metric("quotes", "COUNT(*)"),),
       plots=(d.KPICard("Quotes", "quotes"),)))
"""
            app = AppTest.from_string(script).run()
            key = "dashboard:Rapid:engine"
            previous = app.session_state[key][1]
            self.addCleanup(previous.close)
            self.assertEqual(app.metric[0].value, "2")
            app.checkbox[0].check().run()
            self.assertTrue(app.error)
            self.assertIs(app.session_state[key][1], previous)
            app.checkbox[0].uncheck().run()
            self.assertFalse(app.error)
            self.assertFalse(app.exception)
            self.assertIs(app.session_state[key][1], previous)
            self.assertEqual(app.metric[0].value, "2")

    def test_rapid_filter_submissions_cancel_superseded_waiters(self):
        self.exercise_burst(fast_reruns=True)

    def test_serial_reruns_coalesce_submitted_groups(self):
        self.exercise_burst(fast_reruns=False)

    def exercise_burst(self, *, fast_reruns):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            source, release, log = (folder / name for name in ('quotes.parquet', 'release', 'server.log'))
            pl.DataFrame({'channel': ['A'] * 2 + ['B'] * 3 + ['C'] * 5,
                          'segment': ['X', 'Y', 'X', 'Y', 'Y', 'X', 'X', 'Y', 'Y', 'Y']}).write_parquet(source)
            script = folder / 'app.py'
            script.write_text(f"""
from pathlib import Path
from threading import get_ident
from time import monotonic, sleep
import duckdb
import duckndash as d
import streamlit as st

if not hasattr(d.DuckDBEngine, '_rapid_original_compile'):
    d.DuckDBEngine._rapid_original_compile = d.DuckDBEngine._compile

    def slow_compile(self, spec):
        value = next((p.value for p in spec.filters if p.column == 'channel'), None)
        print('COMPILE', value, flush=True)
        if value == 'B' and Path({str(release)!r} + '.fail').exists():
            raise duckdb.OutOfMemoryException('controlled query failure')
        if value == 'B':
            deadline = monotonic() + 20
            while not Path({str(release)!r}).exists():
                if monotonic() >= deadline:
                    raise RuntimeError('Test did not release the query')
                sleep(.01)
        return self._rapid_original_compile(spec)

    d.DuckDBEngine._compile = slow_compile

print('RUN START', get_ident(), flush=True)
try:
    d.Dashboard('Rapid', d.Dataset({str(source)!r}), (d.Metric('quotes', 'COUNT(*)'),),
        filters=(d.FilterGroup('Channel', d.Filter('channel', widget='selectbox',
                                                   default='A', options=('A', 'B', 'C'))),
                 d.FilterGroup('Segment', d.Filter('segment', widget='selectbox',
                                                   options=('X', 'Y')))),
        layout=(lambda: d.KPICard('Extra', 'quotes', title='Extra')
                       if st.checkbox('Show extra', value=True, key='extra') else None,
                d.KPICard('Quotes', 'quotes'))).render()
finally:
    print('RUN END', get_ident(), flush=True)
""")
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            address = f'http://127.0.0.1:{port}'

            def log_text():
                return log.read_text()

            def starts():
                return log_text().count('RUN START')

            def active():
                lines = log_text()
                return lines.count('RUN START') - lines.count('RUN END')

            def healthy():
                try:
                    with urlopen(f'{address}/_stcore/health', timeout=.5) as response:
                        return response.status == 200
                except OSError:
                    return False

            with log.open('w') as output:
                server = subprocess.Popen([
                    sys.executable, '-m', 'streamlit', 'run', str(script),
                    '--server.address=127.0.0.1', f'--server.port={port}',
                    '--server.headless=true', '--server.enableXsrfProtection=false',
                    '--server.fileWatcherType=none', '--browser.gatherUsageStats=false',
                ], stdout=output, stderr=subprocess.STDOUT,
                    env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
                         'PYTHONDONTWRITEBYTECODE': '1',
                         'STREAMLIT_RUNNER_FAST_RERUNS': str(fast_reruns).lower()})
                try:
                    self.wait_for(healthy, diagnostic=log_text)
                    url = f'ws://127.0.0.1:{port}/_stcore/stream'
                    with connect(url, subprotocols=['streamlit']) as ws:
                        state = {}
                        self.send_rerun(ws)
                        self.receive_render(ws, state)
                        self.assertEqual(state['metric'], '2')
                        self.assertIn('Extra', state['metric_labels'])

                        self.send_rerun(ws, state, 'B')
                        self.wait_for(lambda: 'COMPILE B' in log_text(), diagnostic=log_text)
                        self.receive_spinner(ws, 'filter together')

                        # A slow session must not prevent another browser session
                        # from rendering its independent dashboard and engine.
                        with connect(url, subprotocols=['streamlit']) as other:
                            other_state = {}
                            self.send_rerun(other)
                            self.receive_render(other, other_state)
                            self.assertEqual(other_state['metric'], '2')

                        # Wait for each replacement runner to start before sending
                        # the next Apply. The first query remains blocked throughout.
                        for selection in ('B',) * 10 + ('C',):
                            previous = starts()
                            self.send_rerun(ws, state, selection)
                            if fast_reruns:
                                self.wait_for(lambda: starts() > previous, diagnostic=log_text)
                        # The latest Channel Apply has reached its callback before
                        # this different group's Apply supersedes its render.
                        previous = starts()
                        self.send_rerun(ws, state, 'C', segment='X', action='Segment:Apply filters')
                        if fast_reruns:
                            self.wait_for(lambda: starts() > previous, diagnostic=log_text)
                        self.wait_for(lambda: active() == (2 if fast_reruns else 1),
                                      timeout=3, diagnostic=log_text)
                        self.assertEqual(log_text().count('COMPILE B'), 1)
                        self.assertNotIn('COMPILE C', log_text())
                        if fast_reruns:
                            self.receive_spinner(ws, 'Waiting for the previous dashboard update')

                        release.touch()
                        self.receive_render(ws, state)
                        self.assertEqual(state['metric'], '2')
                        self.assertEqual(log_text().count('COMPILE C'), 1)
                        self.assertTrue(healthy())

                        # Returning to a cached selection still uses the session
                        # engine and produces the original result without compiling.
                        self.send_rerun(ws, state, 'C', segment='X', action='Segment:Reset filters')
                        self.receive_render(ws, state)
                        self.assertEqual(state['metric'], '5')
                        before = log_text().count('COMPILE ')
                        self.send_rerun(ws, state, 'A')
                        self.receive_render(ws, state)
                        self.assertEqual(state['metric'], '2')
                        self.assertEqual(log_text().count('COMPILE '), before)

                        self.send_rerun(ws, state, 'A', action='Generate report')
                        self.receive_render(ws, state)
                        self.assertIn('Download HTML', state)
                        self.assertEqual(log_text().count('COMPILE '), before)
                        self.send_rerun(ws, state, 'A', action='Refresh data')
                        self.receive_render(ws, state)
                        self.assertEqual(state['metric'], '2')
                        self.assertEqual(log_text().count('COMPILE '), before + 1)

                        if not fast_reruns:
                            # Streamlit merges queued submit triggers. The newest
                            # action in the same form must win in both orders.
                            for actions, expected in (
                                (('Channel:Reset filters', 'Channel:Apply filters'), '5'),
                                (('Channel:Apply filters', 'Channel:Reset filters'), '2'),
                            ):
                                with self.subTest(actions=actions):
                                    self.send_rerun(ws, state, 'A', action='Refresh data')
                                    self.receive_render(ws, state)
                                    release.unlink()
                                    count = log_text().count('COMPILE B')
                                    self.send_rerun(ws, state, 'B')
                                    self.wait_for(lambda: log_text().count('COMPILE B') > count,
                                                  diagnostic=log_text)
                                    self.receive_spinner(ws, 'filter together')
                                    first_selection = 'B' if actions[0] == 'Channel:Reset filters' else 'C'
                                    self.send_rerun(ws, state, first_selection, action=actions[0])
                                    self.send_rerun(ws, state, 'C', action=actions[1])
                                    # Leave the first query blocked while both
                                    # WebSocket messages reach the queued rerun.
                                    sleep(.1)
                                    release.touch()
                                    self.receive_render(ws, state)
                                    self.assertEqual(state['metric'], expected)
                            self.send_rerun(ws, state, 'A', action='Refresh data')
                            self.receive_render(ws, state)

                        Path(str(release) + '.fail').touch()
                        self.send_rerun(ws, state, 'B')
                        with self.assertRaisesRegex(AssertionError, 'controlled query failure'):
                            self.receive_render(ws, state)
                        Path(str(release) + '.fail').unlink()
                        self.send_rerun(ws, state, 'A', action='Channel:Reset filters', show=False)
                        self.receive_render(ws, state)
                        self.assertEqual(state['metric'], '2')
                        self.assertNotIn('Extra', state['metric_labels'])
                        self.assertTrue(healthy())
                finally:
                    release.touch()
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait()

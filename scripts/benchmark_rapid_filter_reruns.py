"""Measure rapid Apply bursts against a real Streamlit Trading dashboard.

Run from the checkout with its locked dependencies. --checkout selects the
implementation to test. --rss-limit-mib optionally models a host RSS ceiling
with a watchdog (SIGKILL); it is not a kernel cgroup OOM measurement.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from urllib.request import urlopen

import duckdb
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
from websockets.sync.client import connect


def receive(ws, state, expected=None):
    deadline = monotonic() + 90
    while monotonic() < deadline:
        msg = ForwardMsg.FromString(ws.recv(timeout=max(.01, deadline - monotonic())))
        kind = msg.WhichOneof("type")
        if kind == "new_session":
            state["page"] = msg.new_session.page_script_hash
        elif kind == "delta" and msg.delta.HasField("new_element"):
            element = msg.delta.new_element
            widget = element.WhichOneof("type")
            if widget == "multiselect":
                item = element.multiselect
                state[item.label] = item.id
                state[item.label + " options"] = list(item.options)
            elif widget == "button" and ":filter:customers:" in element.button.id and element.button.label == "Apply filters":
                state["apply"] = element.button.id
            elif widget == "metric" and element.metric.label == "Quotes":
                state["quotes"] = element.metric.body
            elif widget == "exception":
                raise RuntimeError(element.exception.message)
        elif kind == "script_finished" and msg.script_finished == ForwardMsg.FINISHED_SUCCESSFULLY:
            if expected is None or state.get("quotes") == expected:
                return
    raise TimeoutError("No completed render")


def submit(ws, state=None, channel=None):
    message = BackMsg()
    request = message.rerun_script
    request.SetInParent()
    if state is not None:
        request.page_script_hash = state["page"]
        widgets = request.widget_states.widgets
        if channel is not None:
            widgets.add(id=state["Channel"]).string_array_value.data.append(channel)
        else:
            widgets.add(id=state["Channel"]).string_array_value.SetInParent()
        widgets.add(id=state["apply"]).trigger_value = True
        widgets.add(id=state["Displays"]).string_array_value.data.extend(state["Displays options"])
    ws.send(message.SerializeToString())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--checkout", type=Path, default=root)
    parser.add_argument("--data-dir", type=Path, default=root / "data/duck_and_cover")
    parser.add_argument("--requests", type=int, default=60)
    parser.add_argument("--interval", type=float, default=.025)
    parser.add_argument("--hold-seconds", type=float, default=3)
    parser.add_argument("--fast-reruns", choices=("true", "false"), default="true")
    parser.add_argument("--rss-limit-mib", type=float)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    if args.requests < 2 or args.interval < 0 or args.hold_seconds < 0:
        parser.error("requests must be at least two, and interval and hold must be non-negative")
    with duckdb.connect(config={"threads": 1}) as connection:
        channel_counts = dict(connection.execute(
            "SELECT channel, COUNT(*) FROM read_parquet(?) GROUP BY channel",
            [str(args.data_dir / "trading.parquet")]).fetchall())
    total_quotes = f"{sum(channel_counts.values()):,}"
    checkout = args.checkout.resolve()
    with TemporaryDirectory() as directory:
        app = Path(directory) / "app.py"
        app.write_text(f"""
from pathlib import Path
from threading import active_count
from time import sleep
import duckndash as d
from trading_dashboard import build_dashboard

if not hasattr(d.DuckDBEngine, "_burst_compile"):
    d.DuckDBEngine._burst_compile = d.DuckDBEngine._compile
    d.DuckDBEngine._burst_held = False
    def compile(self, spec):
        if not self._burst_held and any(p.column == "channel" and p.value for p in spec.filters):
            type(self)._burst_held = True
            print("HOLD", flush=True)
            sleep({args.hold_seconds!r})
        return self._burst_compile(spec)
    d.DuckDBEngine._compile = compile

print("RUN START", active_count(), flush=True)
try:
    build_dashboard(Path({str(args.data_dir.resolve())!r})).render()
finally:
    print("RUN END", active_count(), flush=True)
""")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        args.log.parent.mkdir(parents=True, exist_ok=True)
        with args.log.open("w") as output:
            server = subprocess.Popen([
                sys.executable, "-m", "streamlit", "run", str(app),
                "--server.address=127.0.0.1", f"--server.port={port}",
                "--server.headless=true", "--server.enableXsrfProtection=false",
                "--server.fileWatcherType=none", "--browser.gatherUsageStats=false",
                f"--runner.fastReruns={args.fast_reruns}",
            ], stdout=output, stderr=subprocess.STDOUT, cwd=checkout,
               env={**os.environ, "PYTHONPATH": str(checkout), "PYTHONDONTWRITEBYTECODE": "1"})
            stop = Event()
            rss = []
            killed = []
            def monitor():
                while not stop.is_set() and server.poll() is None:
                    sample = subprocess.run(["ps", "-o", "rss=", "-p", str(server.pid)],
                                            capture_output=True, text=True).stdout.strip()
                    if sample:
                        mib = int(sample) / 1024
                        rss.append(mib)
                        if args.rss_limit_mib is not None and mib > args.rss_limit_mib:
                            killed.append(mib)
                            server.kill()
                            return
                    stop.wait(.025)
            watcher = Thread(target=monitor)
            watcher.start()
            result = {"fast_reruns": args.fast_reruns, "requests": args.requests,
                      "interval_s": args.interval, "hold_s": args.hold_seconds,
                      "rss_limit_mib": args.rss_limit_mib}
            state = {}
            try:
                deadline = monotonic() + 30
                while monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError("Server exited at startup")
                    try:
                        with urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=.5):
                            break
                    except OSError:
                        sleep(.05)
                with connect(f"ws://127.0.0.1:{port}/_stcore/stream", subprotocols=["streamlit"],
                             max_size=None) as ws:
                    start = monotonic()
                    submit(ws)
                    receive(ws, state, total_quotes)
                    result.update(initial_s=monotonic()-start, initial_quotes=state.get("quotes"),
                                  initial_rss_mib=max(rss), channels=state["Channel options"])
                    channels = state["Channel options"]
                    start = monotonic()
                    submit(ws, state, channels[0])
                    if args.hold_seconds:
                        deadline = monotonic() + 10
                        while "HOLD" not in args.log.read_text():
                            if monotonic() >= deadline or server.poll() is not None:
                                raise RuntimeError("Query did not enter the hold")
                            sleep(.01)
                    # Reserve the final channel for the final submission so a
                    # buffered successful intermediate render cannot satisfy
                    # the final-result check in the non-held benchmark.
                    for i in range(args.requests - 2):
                        submit(ws, state, channels[i % (len(channels) - 1)])
                        sleep(args.interval)
                    submit(ws, state, channels[-1])
                    receive(ws, state, f"{channel_counts[channels[-1]]:,}")
                    result.update(burst_s=monotonic()-start, last_channel=channels[-1],
                                  final_quotes=state.get("quotes"))
                    start = monotonic()
                    submit(ws, state)
                    receive(ws, state, total_quotes)
                    result.update(cached_s=monotonic()-start, cached_quotes=state.get("quotes"))
                    with urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=2) as response:
                        result["server_healthy"] = response.status == 200
            except Exception as error:
                result["client_error"] = repr(error)
            finally:
                stop.set()
                watcher.join()
                result.update(peak_rss_mib=max(rss, default=0), watchdog_kill_mib=killed,
                              server_exit_before_cleanup=server.poll())
                lines = args.log.read_text().splitlines()
                starts = [int(line.rsplit(" ", 1)[-1]) for line in lines if line.startswith("RUN START ")]
                result.update(initial_python_threads=starts[0] if starts else None,
                              peak_python_threads=max(starts, default=0), runners_started=len(starts),
                              runners_ended=sum(line.startswith("RUN END ") for line in lines))
                if server.poll() is None:
                    server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
                print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

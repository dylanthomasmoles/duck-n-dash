"""Measure Streamlit reruns for the Trading and Demand starters."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
import json
import resource
from statistics import median
import sys
from time import perf_counter
from unittest.mock import patch

import duckdb
from streamlit.testing.v1 import AppTest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dashboard", choices=("trading", "demand"))
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")

    timings = defaultdict(list)

    def track(method, label):
        def measured(self, *args, **kwargs):
            start = perf_counter()
            try:
                return method(self, *args, **kwargs)
            finally:
                timings[label].append(perf_counter() - start)
        return measured

    def measure(app, action):
        timings.clear()
        start = perf_counter()
        action()
        elapsed = perf_counter() - start
        if app.exception:
            raise RuntimeError(app.exception[0].message)
        if app.main.error:
            raise RuntimeError(app.main.error[0].value)
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {
            "wall_seconds": elapsed,
            "duckdb_statements": len(timings["sql"]) + len(timings["execute"]),
            "duckdb_seconds": sum(sum(samples) for samples in timings.values()),
            "chart_bytes": sum(len(chart.proto.spec.encode()) for chart in app.get("plotly_chart")),
            "process_peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        }

    samples = defaultdict(list)
    with ExitStack() as stack:
        # sql() binds a lazy relation. Count it once and time materialization separately.
        for cls, methods in ((duckdb.DuckDBPyConnection, ("sql", "execute")),
                             (duckdb.DuckDBPyRelation, ("pl", "fetchall"))):
            for name in methods:
                stack.enter_context(patch.object(cls, name, track(getattr(cls, name), name)))
        for _ in range(args.runs):
            app = AppTest.from_file(f"../{args.dashboard}_dashboard.py", default_timeout=120)
            samples["first_render"].append(measure(app, app.run))
            if args.dashboard == "trading":
                control = next(w for w in app.sidebar.multiselect if w.label == "Channel")
                control.set_value(control.options[:1])
                apply_button = next(b for b in app.sidebar.button if b.label == "Apply filters"
                                    and ":filter:customers:" in b.key)
            else:
                control = next(w for w in app.sidebar.selectbox if w.label == "Cover Level")
                control.select("Silver")
                apply_button = next(b for b in app.sidebar.button if b.label == "Apply filters")
            samples["apply_new"].append(measure(app, lambda: apply_button.click().run()))
            # A new AppTest session starts unfiltered on this widget.
            if args.dashboard == "trading":
                app.sidebar.multiselect(key=control.key).set_value([])
            else:
                app.sidebar.selectbox(key=control.key).select(None)
            samples["apply_previous"].append(measure(
                app, lambda: app.sidebar.button(key=apply_button.key).click().run()))
            title = app.main.title[0].value
            app.session_state[f"dashboard:{title}:engine"][1].close()

    print(json.dumps({
        phase: {key: round(median(row[key] for row in results), 6) for key in results[0]}
        for phase, results in samples.items()
    }, indent=2))


if __name__ == "__main__":
    main()

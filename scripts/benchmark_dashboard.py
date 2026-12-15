"""Measure Streamlit reruns for the Trading and Demand starters."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
from hashlib import sha256
import json
import platform
import shlex
import resource
from statistics import median
from tempfile import TemporaryDirectory
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

import duckdb
import plotly
import polars
import streamlit

from duckndash import Dataset, DuckDBEngine
import duckndash as d
from duckndash.plots.base import BasePlot
from duckndash.views import ViewResults
from scripts.benchmark_performance_experiments import temporal_fixture
from streamlit.testing.v1 import AppTest


def track_cache(stack, counts):
    """Count completed query paths and separate non-query cache lookups."""
    from duckndash import engine as engine_module

    original_query = DuckDBEngine.query
    original_cached = DuckDBEngine._cached
    original_augment = engine_module.augment
    source_attempts = 0
    reused = 0

    def augment(*args, **kwargs):
        nonlocal source_attempts, reused
        result = original_augment(*args, **kwargs)
        if result is None:
            source_attempts += 1
        else:
            reused += 1
        return result

    def query(engine, spec):
        before_source, before_reused = source_attempts, reused
        frame = original_query(engine, spec)
        if reused != before_reused:
            outcome = "query_augmented"
        elif source_attempts != before_source:
            outcome = "query_source"
        else:
            # Query hits move the chosen entry to the end of the LRU.
            matched_metrics = next(reversed(engine._cache))[3]
            outcome = ("query_exact_hit" if set(matched_metrics) == set(spec.metrics)
                       else "query_superset_hit")
        counts[outcome] += 1
        return frame

    def cached(engine, key, compute):
        if key[0] != "query":
            def materialize():
                counts["other_cache_misses"] += 1
                return compute()

            misses = counts["other_cache_misses"]
            value = original_cached(engine, key, materialize)
            if counts["other_cache_misses"] == misses:
                counts["other_cache_hits"] += 1
            return value
        return original_cached(engine, key, compute)

    stack.enter_context(patch.object(engine_module, "augment", augment))
    stack.enter_context(patch.object(DuckDBEngine, "query", query))
    stack.enter_context(patch.object(DuckDBEngine, "_cached", cached))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dashboard", choices=("trading", "demand", "many-files", "toggles"))
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--inspect-plans", action="store_true", help="Count planned scan operators separately from latency runs")
    parser.add_argument("--scatter-cap", action="store_true",
                        help="Use max_rows=20,000 on the Demand scatter")
    args = parser.parse_args()
    if args.scatter_cap and args.dashboard != "demand":
        parser.error("the scatter cap prototype only applies to Demand")
    if args.runs < 1:
        parser.error("--runs must be positive")

    timings = defaultdict(list)
    cache_counts = defaultdict(int)
    plans = []
    depth = defaultdict(int)

    inspect_plans = args.inspect_plans

    def track(method, label):
        def measured(self, *args, **kwargs):
            if inspect_plans and label in ("pl", "fetchall") and isinstance(self, duckdb.DuckDBPyRelation):
                try:
                    plans.append(self.explain())
                except duckdb.Error:
                    plans.append("")
            start = perf_counter()
            depth[label] += 1
            try:
                return method(self, *args, **kwargs)
            finally:
                depth[label] -= 1
                if not depth[label]:
                    timings[label].append(perf_counter() - start)
        return measured

    def measure(app, action):
        timings.clear()
        cache_counts.clear()
        plans.clear()
        start = perf_counter()
        action()
        elapsed = perf_counter() - start
        if app.exception:
            raise RuntimeError(app.exception[0].message)
        if app.error:
            raise RuntimeError(app.error[0].value)
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        charts = [chart.proto.spec.encode() for chart in app.get("plotly_chart")]
        return {
            **({"planned_parquet_scan_operators": sum(plan.count("PARQUET_SCAN") for plan in plans),
                "planned_arrow_scan_operators": sum(plan.count("ARROW_SCAN") for plan in plans)}
               if args.inspect_plans else {"wall_seconds": elapsed}),
            "manifest_resolutions": len(timings["manifest"]),
            "planning_seconds": sum(timings["plan"]),
            "materialization_seconds": sum(timings["pl"] + timings["fetchall"]),
            "serialization_seconds": sum(timings["to_json"]),
            "figure_seconds": sum(timings["figure"]),
            **{key: cache_counts[key] for key in ("query_exact_hit", "query_superset_hit",
                "query_augmented", "query_source", "other_cache_hits", "other_cache_misses")},
            "batch_fallbacks": len(timings["batch_fallback"]),
            "duckdb_statements": len(timings["sql"]) + len(timings["execute"]),
            "duckdb_seconds": sum(sum(timings[k]) for k in ("sql", "execute", "pl", "fetchall")),
            "chart_bytes": sum(map(len, charts)),
            "chart_digest": sha256(b"\0".join(charts)).hexdigest(),
            "process_peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        }

    samples = defaultdict(list)
    with ExitStack() as stack:
        track_cache(stack, cache_counts)
        # sql() binds a lazy relation. Count it once and time materialization separately.
        for cls, methods in ((duckdb.DuckDBPyConnection, ("sql", "execute")),
                             (duckdb.DuckDBPyRelation, ("pl", "fetchall"))):
            for name in methods:
                stack.enter_context(patch.object(cls, name, track(getattr(cls, name), name)))
        tracked = [(Dataset, "version", "manifest"), (ViewResults, "plan", "plan"),
                   (plotly.io, "to_json", "to_json"),
                   (ViewResults, "_remember_failure", "batch_fallback")]
        for cls in {BasePlot, *(obj for obj in vars(d).values()
                               if isinstance(obj, type) and issubclass(obj, BasePlot))}:
            if "figure_from_results" in vars(cls):
                tracked.append((cls, "figure_from_results", "figure"))
        for cls, method, label in tracked:
            stack.enter_context(patch.object(cls, method, track(getattr(cls, method), label)))
        script = None
        if args.scatter_cap:
            script = """from demand_dashboard import main
main(scatter_max_rows=20_000)
"""
        fixture = {"name": args.dashboard}
        if args.dashboard in ("many-files", "toggles"):
            tmp = stack.enter_context(TemporaryDirectory())
            files = 32 if args.dashboard == "many-files" else 1
            path = temporal_fixture(Path(tmp), ordered=True, files=files)
            fixture.update(files=files, rows=131_072, ordered=True, row_group_size=2048)
            script = f"""
import duckndash as d
mean = d.Control('mean', 'selectbox', False, options=(False, 'mean'))
d.Dashboard('Fixture', d.Dataset({path!r}),
    (d.Metric('volume', 'SUM(amount)'), d.RollingMetric('volume', d.CalendarWindow('days', 7), name='moving')),
    filters=d.FilterGroup('channel', d.Filter('channel', options=(0, 1, 2, 3))),
    controls=d.ControlGroup('Reference', mean),
    plots=(d.TimeSeriesPlot('Series','ts','volume',average_lines=mean),
           d.TimeSeriesPlot('Daily','ts','volume'), d.TimeSeriesPlot('Rolling','ts','moving'))).render()
"""
        for _ in range(args.runs):
            app = (AppTest.from_string(script, default_timeout=120) if script
                   else AppTest.from_file(f"../{args.dashboard}_dashboard.py", default_timeout=120))
            if args.dashboard in ("many-files", "toggles"):
                app.session_state["Fixture:plots"] = ["Series", "Daily"]
            samples["first_render"].append(measure(app, app.run))
            if args.dashboard == "trading":
                control = next(w for w in app.sidebar.multiselect if w.label == "Channel")
                control.set_value(control.options[:1])
                apply_button = next(b for b in app.sidebar.button if b.label == "Apply filters"
                                    and ":filter:customers:" in b.key)
            elif args.dashboard == "demand":
                control = next(w for w in app.sidebar.selectbox if w.label == "Cover Level")
                control.select("Silver")
                apply_button = next(b for b in app.sidebar.button if b.label == "Apply filters")
            else:
                control = next(w for w in app.sidebar.multiselect if w.label == "Channel")
                control.set_value([0])
                apply_button = next(b for b in app.sidebar.button if b.label == "Apply filters")
            samples["apply_new"].append(measure(app, lambda: apply_button.click().run()))
            # A new AppTest session starts unfiltered on this widget.
            if args.dashboard != "demand":
                app.sidebar.multiselect(key=control.key).set_value([])
            else:
                app.sidebar.selectbox(key=control.key).select(None)
            samples["apply_previous"].append(measure(
                app, lambda: app.sidebar.button(key=apply_button.key).click().run()))
            if args.dashboard in ("many-files", "toggles"):
                displays = app.sidebar.multiselect(key="Fixture:plots")
                displays.set_value(["Series", "Daily", "Rolling"])
                samples["first_rolling"].append(measure(app, displays.run))
                app.selectbox(key="Fixture:control:Reference:mean").select("mean")
                apply = app.button(key="FormSubmitter:Fixture:control:Reference:form-Apply settings")
                samples["first_mean_reference"].append(measure(app, lambda: apply.click().run()))
            generate = next(b for b in app.sidebar.button if b.label == "Generate report")
            samples["export"].append(measure(app, lambda: generate.click().run()))
            title = app.main.title[0].value
            app.session_state[f"dashboard:{title}:engine"][1].close()

    print(json.dumps({
        "command": shlex.join([sys.executable, *sys.argv]),
        "fixture": fixture,
        "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024),
        "samples_per_phase": args.runs,
        "plan_inspection": args.inspect_plans,
        "scatter_cap": args.scatter_cap,
        "versions": {"python": platform.python_version(), "duckdb": duckdb.__version__,
                     "polars": polars.__version__, "plotly": plotly.__version__,
                     "streamlit": streamlit.__version__},
        "engine": {"threads": 2, "memory_limit": "512MB"},
        "phases": {
            phase: {
                key: (sorted({row[key] for row in results}) if key == "chart_digest"
                      else round(median(row[key] for row in results), 6))
                for key in results[0]
            }
            for phase, results in samples.items()
        },
    }, indent=2))



if __name__ == "__main__":
    main()

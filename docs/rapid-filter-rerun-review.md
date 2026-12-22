# Rapid filter submissions — builder review handover

## Reported problem

Users can reliably trigger a Streamlit connection error by clicking Apply
filters in quick succession in a filter group. The user confirmed that the
server process stops. The deployed process exit reason and logs are currently
unavailable.

An initial investigation and candidate implementation are present in the
working tree of `fix/chart-presentation`, based on `8f675ba`. The build team
should review the implementation independently and establish whether it
addresses the deployed failure before closing the issue.

## Reproduction and evidence

The investigation used Streamlit 1.67.0 with its default `runner.fastReruns`
setting, an actual local server and WebSocket form submissions. A deliberately
slow aggregate held the engine lock while replacement script runners were
started. The original implementation accumulated blocked runners until the
query finished.

| Configuration | Initial live threads | Peak in the burst |
| --- | ---: | ---: |
| Original implementation | 6 | 32 |
| Candidate render coordination | 6 | 10 |
| Candidate with `runner.fastReruns=false` | 6 | 6 |

The burst consisted of 13 rapid Apply requests while a one-second query was
running. The local process survived the original burst, which establishes a
resource accumulation problem. The precise cause of the reported production
exit remains unconfirmed.

## Candidate implementation

- `duckndash/ui.py` adds `_dashboard_render_slot()` around `Dashboard.render()`.
  A session-state lock serializes rendering for a dashboard. A short global
  guard makes its initial allocation atomic. Waiting runners access Streamlit
  session state at 50 ms intervals, allowing a superseded runner to stop
  before it starts dashboard work. A `finally` releases the slot on completion,
  cancellation or error. Browser sessions retain independent slots and engines.
- `Dockerfile` sets `STREAMLIT_RUNNER_FAST_RERUNS=false` for the bundled app.
  Streamlit can then coalesce pending requests in the existing script runner.
  Other installations retain their configured Streamlit behavior.
- `tests/test_rapid_filter_reruns.py` adds a real-server regression. It holds
  a query open, sends repeated Apply requests, verifies that superseded
  waiters exit, exercises a separate browser session during the blocked query,
  and checks the latest filter result and subsequent cache reuse.
- `docs/dashboard-engine.md` documents the runtime and deployment settings.
  `docs/HANDOFF.md` records the observations and verification results.

## Independent builder checks

1. Review the Streamlit cancellation and session-state lifecycle. Confirm the
   lock allocation, acquisition and cleanup are safe when a runner stops,
   raises an error, hits an OOM, or initializes/replaces an engine. Consider
   whether the candidate is the simplest reliable library-level solution and
   whether the supported Streamlit startup configuration suffices in the
   intended deployment environments.
2. Reproduce the reported behavior under representative data volumes and
   hosting resource limits. Compare the pre-change and candidate builds.
   Capture process exit reason, peak RSS, live threads and server logs, and
   distinguish process termination from a transient client disconnect. An
   injected slow query is useful for controlling the concurrency condition;
   also exercise real analytical work and figure construction.
3. Verify rapid submissions of the same selection and changing selections,
   successive Apply actions in different filter groups, Reset, explicit
   Refresh data, layout controls and report generation. Check that the final
   displayed result matches the applied selection and that an earlier applied
   group is retained as expected. Verify browser-session isolation and
   recovery after a controlled query failure.
4. Confirm compatibility with the supported Streamlit versions and the
   packaged library's downstream use. Check the Docker setting and documented
   configuration; use the supported startup option where process-level rerun
   serialization is desired. Review the user-visible spinner behavior while
   a replacement render waits.

## Verification already performed

```sh
uv run --locked python -m unittest discover -s tests -p test_rapid_filter_reruns.py -v
uv run --locked python -m unittest discover -s tests
PYTHONPATH=. uv run --locked python scripts/benchmark_dashboard.py toggles --runs 1 --inspect-plans
```

The new regression failed against the original `ui.py`, where superseded
waiters accumulated. It passed repeatedly with the candidate. The full suite
passed 330 tests. Independent-session rendering and the latest selection
passed. The ordinary benchmark recorded one source query on first render and
one on Apply, zero on returning to a cached selection, rolling/mean toggles
and export.

**Definition of done.** The builder verifies the candidate against the
reported failure scenario, addresses any discovered correctness or lifecycle
defects, confirms source-query and output parity, runs the full test suite and
records their findings and remaining uncertainty in `docs/HANDOFF.md`.

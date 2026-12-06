# DuckNDash future roadmap

Updated 5 December 2026. Existing functionality and limits remain documented in the
[usage guide](dashboard-engine.md); current build state is in [HANDOFF.md](HANDOFF.md).

## Product direction

DuckNDash is a Python-first dashboard assembly kit: authors declare data and
measures, choose standard visual components, connect filters/controls and arrange
the page. The intended experience resembles assembling a Power BI dashboard,
using Python rather than a GUI.

The main benefit is ready-made, consistent components requiring little custom
application code. Reliable analytical semantics support that experience. Do not
position the project primarily as a general UI framework or aim to match broader
visualisation ecosystems widget for widget.

## Dashboard authoring

The README quickstart creates a tiny Parquet fixture and shows the recommended
pattern. Define reusable displays, then place them in `Dashboard(layout=...)`.
Use `Row` for side-by-side content and `Markdown` for explanations. Filters
live in the sidebar and controls in the Analysis settings expander.
The [trading layout example](../examples/page_layout.py) shows a fuller dashboard.

Create an authoring manual sufficient for GitHub Copilot, Codex, Claude Code,
Cursor and similar coding agents to turn an author's requirements into a working,
readable dashboard using the ordinary DuckNDash Python API. Humans should benefit
from the same documentation; avoid vendor-specific tooling requirements.

The manual should include:

- A concise path from dataset to metrics, filters/controls, displays, layout and
  rendering, using the recommended `import duckndash as dnd` convention.
- An accurate API reference: public imports, signatures, defaults, accepted types,
  return/data-frame contracts and supported combinations.
- Runnable, complete recipes grounded in the Duck and Cover trading, competitor,
  demand-evaluation and pricing-scenario datasets. Distinguish supported analyses
  from capability gaps discovered in battle testing.
- A component-selection guide translating author requests into standard displays,
  data preparation, metrics and interactions, without unnecessary custom Plotly
  callbacks or Streamlit plumbing.
- Analytical guidance on source grain, repeated quote/product/scenario rows,
  denominators, scopes, rolling windows, missing observations and date/time bounds.
- Customisation/extension examples for requirements outside standard components.
- Local launch and verification commands, meaningful correctness checks and common
  error/recovery examples. Explain when an author must clarify ambiguous requirements.
- A compact entry point/index for agents, available in repository-local Markdown
  and optionally as a consolidated manual. An llms.txt index is optional; it does
  not replace complete, accessible documentation.

Use the ongoing battle testing to identify repeated friction and build credible
recipes. Keep examples executable and check that they match the current API.

Acceptance should include an agent building dashboards from representative author
specifications using the manual and documented datasets, without relying on this
chat's history or undocumented internals. Review both numerical correctness and
the amount of custom glue code required. Record failures and improve components
or documentation where the same problem recurs.

## Packaging and distribution

Build the Python 3.12+ wheel and source distribution from the same repository
used for the dashboards. Both artifacts contain the library and metadata.
The BigQuery and data-generation dependencies are checkout dependency groups.
Fresh local projects installed the wheel and a temporary Git tag with `uv`
and verified the quickstart's unfiltered and filtered totals.

Use the [release build instructions](../README.md#build-release-artifacts) for
the first GitHub release. The repository owner manages publication and tags.
Confirm source and asset clearance and choose a license before publication.
Verify both public install URLs after release. PyPI follows once package name
availability and publishing ownership are settled.

## Dashboard interaction baseline

Run `uv run --locked python -m scripts.benchmark_dashboard trading` and repeat
with `demand`. Each command measures five fresh Streamlit AppTest sessions on
the committed data. The wall times cover the server rerun, including figure
construction and serialization. Browser rendering time is outside this check.
DuckDB statement counts track connection-level SQL calls, and peak RSS is the
process high-water mark.

| Dashboard and interaction | Median before | Median after | DuckDB statements | DuckDB time before / after | Chart JSON before / after |
|---|---:|---:|---:|---:|---:|
| Trading first render | 2.030 s | 2.033 s | 189 | 1.028 / 1.018 s | 0.23 / 0.23 MB |
| Trading Apply new | 1.042 s | 1.038 s | 73 | 0.436 / 0.422 s | 0.13 / 0.13 MB |
| Trading Apply previous | 0.096 s | 0.096 s | 17 | 0.011 / 0.011 s | 0.23 / 0.23 MB |
| Demand first render | 2.174 s | 0.424 s | 23 | 0.189 / 0.189 s | 25.15 / 23.87 MB |
| Demand Apply new | 0.765 s | 0.186 s | 13 | 0.096 / 0.096 s | 8.13 / 7.75 MB |
| Demand Apply previous | 1.925 s | 0.183 s | 0 | 0 / 0 s | 25.15 / 23.87 MB |

Demand spent substantial time outside DuckDB even on cached Apply. Exact ROC
traces now pass the three numeric hover columns to Plotly as a contiguous array.
All thresholds, weights, and curve ordering are preserved. Demand's median
peak process RSS at Apply previous fell from 1,053 MB to 969 MB. Trading's was
about 757 MB in both runs. These are local measurements on macOS ARM64 with
Python 3.12 and the locked dependencies.

The engine benchmark checks the independent rolling oracles, including sparse
fixtures. Use `uv run --locked python scripts/benchmark.py --rows 1000` for a
smoke check or `--rows 1000000` for the larger query benchmark.

## Deployment recipes

Provide a common Docker-based application starting point plus documented recipes
for common platforms, including GCP, AWS and Databricks.

- GCP: Cloud Run is the initial candidate.
- AWS: select a suitable managed container service during implementation planning.
- Databricks: evaluate native app hosting and its requirements; do not assume it
  accepts the same Docker deployment model.

Recipes should cover startup, data access, credentials, sessions/reconnection,
health checks, memory/concurrency sizing and platform configuration. Keep library
installation, dashboard application code and deployment configuration separate.
Use battle-test evidence for resource recommendations, not synthetic performance
claims. Validate each claimed supported route before advertising it as supported.

## MCP: deferred unless a concrete need emerges

A dedicated MCP layer is not needed for initial agent-assisted authoring. Agents
can read the manual, edit Python and run the resulting dashboard.

Revisit a lightweight MCP layer only when actual workflows need capabilities that
documentation and ordinary coding tools do not cover. Potential tools include
bounded schema inspection, component discovery, validation and preview management.
Keep any future layer a thin interface to the existing API, not a second dashboard
language. Cloud deployment would be a separate explicitly invoked capability.

## Sequencing

The first concrete battle-test findings are now scoped in the
[battle-test improvements plan](battle-test-improvements-plan.md): derived
columns/helpers, public extensions/row plots, ROC/AUC, then runner/themes. This
has now been implemented and verified in all four sequential checkpoints. The
initial [authoring manual](authoring.md), current API guide and four runnable
starters cover the new components. See [verification and remaining friction](battle-test-verification.md).
Further authoring improvements and broader independent agent exercises remain
future work; do not infer authorisation for packaging/deployment from this status.

Continue dataset checking and battle testing and feed recurring friction into
the authoring manual. The GitHub release can proceed after the publishing
decisions above. Platform deployment recipes and MCP remain future work.

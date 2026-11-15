# DuckNDash future roadmap

Agreed direction: 15 November 2026. These are future priorities, not an automatic
implementation queue. Existing functionality and limits remain documented in the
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

## Highest priority: documentation for agent-assisted dashboard authoring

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

Prepare an installable package so consumers can use `uv add duckndash` when a
public release is appropriate. PyPI is the intended public-distribution candidate;
private Git installation with tagged releases remains an alternative while the
project is private. Public name availability has not been established.

Future work includes a build backend, explicit artifact contents, library/example
dependency separation, licence/metadata, clean-environment artifact tests and a
release workflow. Consider TestPyPI rehearsal and trusted publishing. Keep large
synthetic datasets and unrelated legacy code out of the library distribution.

Publishing is separate from dashboard hosting. Ownership, licensing and any
employment obligations must be resolved before public release; no conclusion on
those matters has been established in project documentation.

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

Continue dataset checking and battle testing; feed resulting examples and friction
into the authoring manual. Agent-friendly authoring documentation is the highest
future-development priority. Packaging and platform deployment follow as separate
scoped efforts. MCP remains deferred. No code or deployment changes are authorised
merely by an item appearing in this roadmap.

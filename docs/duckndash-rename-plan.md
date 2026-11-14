# DuckNDash naming and module rename

Status: agreed and implemented/verified 14 November 2026.

## Decision and boundaries

- Product/project name: **DuckNDash**.
- Python import and distribution/project metadata name: `duckndash`.
- Tagline: “Code-first analytical dashboards powered by DuckDB.”
- No DB suffix. Availability/trademark checks have not been performed; this is
  the agreed working title, not a claim of registry-name ownership.
- Implement a clean internal rename, with no `dashboard_engine` compatibility
  shim. No package has been released for team consumption yet.
- Do not rename the repository/workspace directory, public classes such as
  DuckDBEngine or Dashboard, existing module filenames, dataset files or the
  usage-guide path docs/dashboard-engine.md.
- Packaging/build configuration, dependency cleanup, Python support changes,
  publishing, Git tags, deployment and synthetic-data work remain out of scope.

## Implementation

1. Inspect git status and preserve all existing local edits. Rename the existing
   dashboard_engine/ directory to duckndash/, retaining its contents and relative
   imports. Preserve every current top-level export and submodule interface.
2. Change imports throughout main.py, scripts and tests, including Python source
   embedded in Streamlit AppTest strings, to duckndash and duckndash.models etc.
   Search for import/patch/path strings beyond normal import statements.
3. Change pyproject.toml project.name from gcp-hosted-streamlit-dashboard to
   duckndash. Keep version 0.1.0, dependencies and Python constraints unchanged.
   Update the root project identity in uv.lock through uv tooling; avoid unrelated
   dependency upgrades. The current lock has a virtual root project and no build
   system: retain that setup rather than introducing installation machinery.
4. Update Dockerfile to COPY duckndash duckndash. Update documented local image
   tags from dashboard-engine to duckndash; do not change container behaviour.
5. Update demo page title and dashboard heading to DuckNDash. Update tests that
   refer to the demo's title/session/widget keys. Do not rename engine internal
   state prefixes, SQL aliases or author-chosen titles in unrelated test fixtures.
6. Update active README and usage-guide branding, imports and module paths. Remove
   the README's temporary migration notice once complete; include a concise
   migration example: `from dashboard_engine import ...` becomes
   `from duckndash import ...`.
7. Update current handoff architecture references and rename status. Preserve
   historical completed plans/notes as records rather than blindly replacing all
   historical mentions; clearly identify old module references as historical.
   Keep existing documentation filenames and links valid.

## Validation and acceptance

- Run uv sync --locked and confirm lock/project consistency with no dependency
  version changes.
- Verify top-level exports and representative submodule imports under duckndash.
  Confirm source no longer depends on the old module directory; do not interpret
  stale __pycache__ files as source.
- Run `uv run --locked python -m unittest discover -s tests` and repair stale
  imports/embedded app snippets/renamed demo keys without changing assertions'
  behavioural intent.
- Run `uv run --locked python scripts/benchmark.py --rows 1000000` using the
  existing analytical checks; compare correctness, not timing thresholds.
- Smoke-test `uv run --locked streamlit run main.py`, check the local health
  endpoint, then stop the server. Existing AppTests cover actual app execution.
- If Docker is available, build the image and check startup/health. Otherwise
  record that the COPY change was inspected but no container build was verified.
- Search tracked source, active examples and Docker configuration for old import
  paths/project names; only documented migration and historical records remain.
- Run git diff --check and review the final diff for accidental deletions or
  unrelated changes. No commit or release/tag is required by this plan.

## Completion handoff

Mark this plan and HANDOFF.md implemented only after verification. Record commands,
results and any unavailable checks. The next broader phase remains realistic
synthetic datasets and battle testing unless the user requests other work.


## Completion and verification

The clean rename is complete. Six module files and all 31 exports were preserved;
source hashes match the pre-rename files, with no old-module shim. All caller and
embedded-app imports, demo keys/headings, active docs and Docker COPY were updated.
uv lock --offline changed only the virtual root identity, retaining version 0.1.0;
all non-root dependency names, versions and sources were compared unchanged.

Passed uv sync --locked, representative/all submodule imports, the complete
100-test suite, and the existing million-row benchmark with analytical correctness
and cache checks. Streamlit startup and local health returned HTTP 200/ok, then
the temporary server was stopped. Docker is not installed locally, so the COPY
change was inspected but no image build or container startup was verified.
Source/config searches and git diff --check passed. Historical records retain old
names explicitly; active usage imports duckndash, except the README migration
example. No repository-directory rename, packaging/build setup, dependency cleanup,
Python support changes, publishing, commit or release/tag was performed.

# Battle-test implementation verification

Historical checkpoint record: the four dashboard-specific starter tests listed
below were subsequently removed at the author's request. Current tests target
general functionality rather than dashboard contents; see [HANDOFF.md](HANDOFF.md)
for the current suite results.

Completed 15 November 2026. All four builds were implemented in order, with the
full suite, focused tests and documentation checkpointed before the next build.
No commit, release, publishing, packaging, deployment, new dataset or separate
styling system is part of this work.

## Checkpoints

| Build | Evidence before continuing |
|---|---|
| 1 · Columns/helpers | 119 passing tests; declarations, filtered statistics, scopes, history, all consuming query paths, filtered bins, caches/session isolation and helper SQL/null/threshold equivalence. Million-row benchmark passed. Competitor/demand starters rendered; docs/handoff updated. |
| 2 · Extensions/rows | 123 passing tests; custom native/Plotly dataclasses, Controls, grids, hidden suppression, duplicate x, line tie ordering, gaps, projection and derived values. Million-row benchmark plus raw payload measurement passed; demand scatter rendered; docs/handoff updated. |
| 3 · ROC/AUC | 130 passing tests; perfect/reversed/tied/constant scores, weights, missing/zero exclusions, invalid values, undefined classes, independent weighted pairwise AUC, caches and table/grid integration. Million-row ROC passed; real OOT/Silver AUC matched persisted sklearn; docs/handoff updated. |
| 4 · Runner/themes and audit | 142 passing tests; page/factory ordering, expected/unexpected errors, stop/rerun, widget state, metadata, overrides and colour coordination. Four full-data starter integrations and final million-row benchmark passed. Light/dark TOML themes visually inspected in separate browser-backed processes. |

The starting worktree was inspected and preserved. In particular Dataset's authored
no_activity default and solid one-way lines remain. Two original tests relied on
the old date default; they now explicitly request unknown when testing missing-data
semantics. The original missing-file UI test now expects the runner's handled
error, while a new test verifies unexpected failures are logged. Starter metrics,
captions, defaults and content were retained/extended; the demand author default is
OOT with **all covers**, not Silver. Scenario preparation SQL is unchanged. Dynamic
rank uses a post-filter Column rather than editing preparation SQL.

## Reproduction commands and results

Actual local commands used the existing managed Python 3.12.12 environment:

```sh
.venv/bin/python -m unittest discover -s tests
.venv/bin/python scripts/benchmark.py --rows 1000000
```

Equivalent locked-project commands:

```sh
uv run --locked --group generation python -m unittest discover -s tests
uv run --locked python scripts/benchmark.py --rows 1000000
```

Final suite: **142 tests, OK**, no skips, approximately 21.4 seconds locally.
Focused test files are test_columns_helpers.py, test_extensions_rows.py,
test_roc.py, test_runner_theme.py and test_battle_test_starters.py.

Final million-row synthetic benchmark (one local run, not a capacity guarantee):

| Check | Primary time | Cached time | Output |
|---|---:|---:|---|
| Existing weekly rolling query | 0.0621 s | 0.0004 s | 98 rows |
| Filtered post-column statistic | 0.0163 s | 0.0044 s | 7 rows, matches direct SQL |
| Explicit one-day raw scatter | 0.0039 s | — | 2,740 rows; 66,822 chart JSON bytes |
| Exact weighted ROC | 0.0357 s | 0.00025 s | 1,000,000 eligible rows; all 101 tied thresholds; AUC 1 |
| Intraday + history/reference checks | 0.5211 s | 0.0006 s | 120 points, conserved totals and SQL-equivalent windows |

Existing distribution, heatmap, double-lift, control equivalence, caches and
concurrent-session checks also pass. Core runtime/generation dependencies were not
changed. Every original data file was hash-compared to the starting worktree and
remains byte-identical; no synthetic regeneration was run.

## Starter exercise and numerical checks

- Trading: renders 3 charts, 1 table and 3 KPIs. Apply/Clear preserves quote
  denominators; Direct channel quote count matches direct SQL.
- Competitors: renders 4 charts and 1 table. Scoped FeatherSure selection produces
  54 monthly/tier mean ranks matching independent SQL over the full PondCompare
  market. Restricting the shared market to Duck and Cover/FeatherSure recalculates
  ranks within that market; the scoped selection alone does not. Snapshot-month
  partitioning prevents historical collections competing with one another.
- Demand: now renders 6 charts, 2 tables and 3 KPIs under its all-cover OOT default
  (including the subsequent confusion-matrix example).
  Selecting Silver and applying yields exact ROC AUC matching the saved sklearn
  evaluation to 1e-12: logistic 0.6015718752, GBM 0.6040630778. These two curves retain
  99,655 threshold rows. Residual histogram remains aggregate-only; scatter is raw.
  The GBM confusion heatmap/table use a .5 cutoff, with actual rows/predicted
  columns. Zero-count classes remain visible, including all-zero predicted-positive
  columns on Silver/Bronze; empty populations produce a complete zero matrix.
- Scenarios: renders 2 charts and 4 table sections. Each alternative has the same
  30,000 quotes; expected sales/profit match direct probability/cost identities.
  Alternatives are not pooled into a portfolio total.

## Visual verification

The supplied light.toml and dark.toml were copied to separate temporary
.streamlit/config.toml files. main.py was launched in separate local-only
Streamlit processes on ports 8611/8612. Both browser pages rendered correctly.
Light uses teal/brown/blue; dark uses teal/yellow/blue as configured. Series/reference
colours, grouped bar/line coordination, neutral shared exposure bars and paired
histogram/box colours were inspected visually. Author solid lines remained intact.
Preview processes were stopped afterwards. Launch commands are in the API guide.
All requested local checks were available; no cloud/deployment checks were attempted.

## Remaining friction and deliberate limits

- Row scatter/line and exact ROC are intentionally uncapped. Large selected
  populations or distinct-score counts can produce large browser payloads. Apply
  explicit filters; there is no silent sampling or ROC point reduction.
- Competitive rank has two populations: shared market selections before ranking,
  then a scoped competitor selection for averaging. Selecting the same competitor
  as a shared filter changes the competition; excluding it yields null scoped rank.
  The author must choose and label these semantics.
- Ranking/means weight returned products, not cheapest products per insurer or a
  matched insurer panel. Response rates require the supporting submission truth;
  demographic views require explicit joins to risk/trading data.
- Post-filter columns cannot be predicates or rolling inputs/axes/groups. Source
  and upfront rolling history is preserved; rolling filtered-population ranks is
  not silently given a different meaning.
- Model helpers assume binary/probability inputs and omit missing pairs; ROC has
  stricter validation. Weighting/log loss helpers, PR/multiclass curves, confidence
  intervals and semantic colour mappings remain outside this build.
- Themes belong to the Streamlit process. Standalone export colours and per-page
  themes are not automatic. Custom displays must identify their own trace metadata
  and declare scope support appropriately.
- The four starters are executable analytical examples, not finished dashboard
  specifications. The authoring manual/API guide now support continued battle
  testing; new findings should be discussed before expanding scope.

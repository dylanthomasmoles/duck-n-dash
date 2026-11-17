# Time-series fill policies and meaningful average lines

Historical plan: rolling and missing-value semantics here are superseded by
[rolling-metrics.md](rolling-metrics.md). Do not reintroduce dataset coverage or additive filling.

Status: implemented and verified. Current local dashboard edits preserved.

Verification: 13 focused tests pass; the current full suite passes all 152 tests.
Four dashboard-specific tests were subsequently removed at the author's request
so that dashboard examples remain flexible. Relevant million-row benchmark checks pass, including
activity versus all-axis denominators and unwrapped rolling-source means. Browser
checks of the reported trading chart pass in light/dark themes for inward text
and linked toggles. See HANDOFF.md for actual commands/results and migration notes.

## Summary

Separate filling, reference calculation and presentation:
- Default to filling only inside group activity.
- Offer mean-of-period-values and overall-metric references explicitly.
- Place reference labels inside the chart and preserve linked legend toggles.

Do not change rolling-window definitions or infer rate denominators from SQL.

## Public API and semantics

### Per-metric fill policy

Add fill="activity" | "all" to Metric and DerivedMetric.

- Default activity: replacements apply only between the first and last observed
  display buckets per group, intersected with reporting bounds.
- all explicitly restores filling over the complete reporting axis.
- RollingMetric inherits its source policy unless overridden.
- Activity is based on source rows after shared dashboard/static filters,
  independently of metric scopes. Genuine zero observations count as activity.
- No observations means no activity span.
- Explicit null_value and automatic additive zeros under missing_dates="no_activity"
  both respect the policy. Without a replacement, retain existing null semantics.
- Missing observations outside activity remain null. Handle empty-bucket COUNT
  outputs consistently: generated zeros must not be mistaken for source activity.
- Rolling outputs outside activity remain null even when the window contains
  earlier observations. Preserve pre-reporting history for calculations inside
  the span; fill="all" retains rolling tails.
- Never inject filled observations into source rows or intermediate expressions.
- Span semantics apply to temporal queries only; preserve non-temporal replacements.

### Reference calculations

```python
average_lines=False
average_lines="mean"
average_lines="overall"
average_lines={"quotes": "mean", "conversion": "overall"}
```

- True remains equivalent to overall; False disables references.
- Mapping enables only listed y metrics; reject unknown keys/modes.
- mean averages final aggregated values at display grain. Include every non-null
  value whether observed or filled, including nonzero replacements; exclude nulls.
- overall recalculates the metric over the reporting population with shared/static
  filters, groups and metric scopes. This is suitable for ratios of totals.
- No automatic weighting/denominator extraction.
- For rolling metrics use the unwindowed source; recursively unwrap rolling
  dependencies in derived expressions.
- For mean, aggregate that source expression at display grain with the requested
  metric's resolved fill/null settings, then average. Do not average rolling points.
- Clearly identify the calculation/source grain in labels/hover: mean weekly
  source quotes is not mean seven-week rolling volume.
- Mean depends on grain; overall remains grain-independent.

## Implementation

- Derive shared activity bounds from reporting observations, never nonzero tests,
  scoped rows or filled results. Use buckets containing the first/last observations.
- Preserve rolling history and existing reporting/cohort semantics.
- Integrate policy into normalisation, rolling inheritance, metric-helper keyword
  passthrough and cache fingerprints.
- Extend engine.time_series_averages(spec, modes=...) while retaining its one-row-
  per-group/requested-metric frame contract.
- Perform means through engine period aggregates, not raw-row means or Plotly.
- Resolve unwindowed dependencies without changing the active registry.
- Mean caches include grain, effective population and definitions; retain
  grain-independent overall cache reuse. Support mixed modes without disrupting
  primary batching, post-filter-column restrictions or session isolation.

### Rendering

- Retain reference traces and trace text for linked legend toggling.
- Place text top left at each right endpoint, so it extends inward.
- Preserve metric formatting, series colours, metadata and customise-last behaviour.
- Keep line endpoints at first/last non-null primary-series points, including
  legitimate filled values. Use the same text placement for singleton references.
- Omit null references/all-null series.
- Defer translucent background boxes: native boxed annotations do not automatically
  follow trace toggles, and preserving linked labels is preferred over event bridging.
- Prepared-frame rendering still requires supplied auxiliary references; do not
  reconstruct overall values from plotted points.

## Tests, migration and documentation

- Cover inactive leading/trailing buckets, interior gaps, both policies, unknown/
  no_activity, absent/zero/nonzero overrides, COUNT/SUM, genuine zeros, scopes and
  groups with no reporting activity.
- Verify every non-null final period value contributes to means, including fills.
- Use unequal denominators to distinguish overall ratios from unweighted period means.
- Cover rolling-source references, inheritance/overrides, activity-masked and all-axis rolling tails,
  derived dependencies, partial buckets and intraday grains.
- Check cache sensitivity, overall reuse, registry immutability, frame rendering,
  controls, batching and session isolation.
- Visually check inward labels and linked toggles in light/dark themes against the
  trading chart; no automatic overlap/collision system is requested.
- Run the full suite; update assertions affected by the intentional default change.
  Run relevant existing benchmark checks and report any unrelated local blockers.
- Update trading volume to mean and conversion to overall; activity is implicit.
  Preserve unrelated experimental content in both local dashboards.
- Document activity as the new default and fill="all" as the migration path for
  full-axis behaviour. Include null/fill treatment and rolling-source examples.
- Update guide/handoff with actual validation. No broader plotting/style refactor.

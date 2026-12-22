# DuckNDash binned grouping review follow-up

Implement the four findings from the review of
[binned-grouping-plan.md](binned-grouping-plan.md). The current build passed
all 321 tests. Independent million-row benchmarks also confirmed shared
aggregate results, stable edge discovery and cached rolling metric reuse.
Retain that architecture and correct the underlying defects in the shared
engine and population stages.

## 1. Restrict band ordering to actual band output fields (P1)

### Reproduction

```python
dataset = dnd.Dataset(
    "quotes.parquet",
    columns=(dnd.Column("category", dnd.BinSpec(column="age", n=2)),),
)
plot = dnd.BarPlot("Channel", x="channel", y="quotes")
```

With ordinary channel values such as `A` and `B`, this plot fails with a
Polars `InvalidOperationError`. The bar's result contains the standard
`category` field representing channel values. The generic `_order_bands()`
method in `duckndash/engine.py` identifies that field by name and casts it to
the age band's Enum, even though its values originate from channel.

### Implementation

- Make the provenance of each ordered output column explicit. Apply Enum
  metadata only to projections of the corresponding prepared or inline band.
  Aggregate queries already know their group dimensions and x column. Other
  engine operations know their projected fields and grouping dimensions.
- Remove blanket band casting from the generic cache and population decorator.
  Result-specific conversion belongs at the analytical result boundary, using
  the common ordering helper with explicit projected group/column names.
  Cache the correctly typed result so repeated requests reuse its metadata.
- Preserve the one-way/bar result contract. `category` represents the selected
  x factor and `is_other` distinguishes the synthetic Other bucket. Maintain
  interval order when the x factor is a named band, including Other and null
  categories. A synthetic Other value need not be a member of the source
  band's Enum. Keep the existing category identity and ordering logic.
- Audit projections and aliased fields in `query`, references, `rows`,
  `one_way`, distributions, scenario tables, bootstrap and other operations.
  Use the shared helper for selected band fields even when the output name is
  an alias. A dataset column name such as `category`, `scenario` or `metric`
  must not change the dtype or values of unrelated analytical output fields.

**Acceptance.** Define an upfront named band `category` with explicit labeled
intervals and verify an unrelated channel bar returns identical rows, schema,
ordering and figure to the baseline without that column. Also plot the named
`category` band itself, with and without category selection and Other. Cover
the same collision in one-way, scenario and other affected projections, named
and inline group ordering, custom labels, null identity, cached replay,
prepared-frame figures, and report export. Existing normal string grouping
and ordinary plot behavior must retain output parity.

## 2. Protect population state with the engine lock (P1)

`independent_query()` in `duckndash/populations.py` reads `_active_bands`
before obtaining the engine's `RLock`. A second thread can observe the first
thread's active inline population, wait for the lock, then attempt to restore
`_inline_parent` after the first query has cleared it. This produces
`TypeError: cannot unpack non-iterable NoneType object`.

Acquire the engine lock before inspecting or changing any query-local
population state. Decide whether the call is nested only while holding the
lock. The existing reentrant lock supports nested engine operations. Preserve
the current independent-population behavior for genuine nested calls and use
the existing context-manager cleanup on success and failure.

Keep the correction at the shared entry-point boundary. Review the associated
schema, active-band and parent-state accesses for the same unlocked read/write
pattern, especially where the request planner canonicalizes grouping inputs.
Avoid introducing a separate lock or parallel query execution scheme.

**Acceptance.** Use two threads sharing one engine and synchronized events.
Pause the first public `engine.query()` while its inline band population is
active, start a second public aggregate query, then release the first. Both
requests complete and match independent serial results. Repeat with the
second query using a different inline definition with the same output name
and with a controlled failure in the first query. Verify no temporary views
or local band schema remain, and another ordinary query succeeds. Keep the
existing nested-call and combined-query OOM fallback tests passing. Avoid
relying solely on arbitrary thread timing in the regression test.

## 3. Keep post-filter group assignments consistent in reference periods (P2)

### Reproduction

Use four observations with ages 18, 20, 32 and 35 on January 1, 2, 8 and 9.
Declare a post-filter numeric column `shift = age + 100`, and create a daily
time series grouped by:

```python
band = dnd.BinSpec(
    column="shift", n=2, lower_quantile=0, upper_quantile=1,
    show_tails=False,
)
plot = dnd.TimeSeriesPlot(
    "Daily quotes", x="day", y="quotes", group_by=band,
    average_lines="mean",
    reference_periods={date(2026, 1, 5): "Later"},
)
```

The full primary query returns the bands `118-126` and `127-135`. The
reference-period queries independently discover the bands `118` and `119-120`
for the first segment and `132-133` and `134-135` for the second. The figure
looks up references by the primary group identity and finds neither series.
Consequently both reference lines disappear.

### Implementation

Resolve the group assignments using the primary query's effective reporting
population, including its shared predicates and explicit QuerySpec reporting
bounds. For a grouping dependent on post-filter calculations, use this same
population for the reference segments. Segment boundaries select rows or
aggregated period values from that population. This uses the same bin edges,
labels and group membership as the series being displayed.

The relevant code is `time_series_reference_periods`, `_mean_references` and
`_overall_references` in `duckndash/engine.py`, together with
`_base_population`, `_inline_population` and `_population` in
`duckndash/populations.py`.

- Create/reuse the primary post-filter population and band definition at the
  shared execution stage. Apply reference segment bounds at the aggregation
  stage. Keep the original shared population distinct from the segment's
  reporting bounds in the reference execution context.
- Preserve the actual primary group membership as well as the interval
  metadata. A band of a post-filter window calculation (for example a rank)
  can change membership if its upstream expression is recomputed for each
  segment, even when the bin boundaries are fixed. Use the post-filter values
  calculated for the original reporting population in this case.
- Consume cached primary period data for eligible mean references using the
  existing reuse path and segment slicing. For a source-backed calculation,
  aggregate the appropriate segment of the same resolved population. Period
  references for derived metrics still use the appropriate numerator and
  denominator totals. Keep shared filters, metric scopes, fill behavior and
  boundary-day ownership consistent with the primary query.
- Include the original reporting population and resolved band definition in
  reference cache identity where they affect the result. Identical segment
  dates reached from different original populations must not share group
  assignments or reference values unless their effective inputs are equivalent.
- Use the existing common reference engine and population lifecycle for both
  named and inline post-filter bands. Preserve ordinary source-stable band
  references and the current semantics of unrelated non-binned queries.
  Existing restrictions on post-filter rolling groupings and filter predicates
  continue to apply.

**Acceptance.** For the fixture above, both segments use the primary interval
identities; each observed group gets its reference value in the relevant
segment. Compare mean and period results with independent SQL calculations
over a single classified reporting population. Use multiple observations per
group/segment, a derived ratio metric, an absent group, null bands, a boundary
day, explicit reporting bounds, and shared/scoped filters. Repeat with a
post-filter window-calculated source whose values differ when recalculated
within a segment. Verify named and inline parity, cold/warm cache parity,
stable Enum metadata, two distinct parent populations reaching the same
segment, and actual reference traces and value labels in the figure and
export. Eligible cached means should cause zero additional analytical source
scans or edge discovery scans. Record the source work required for other
reference calculations.

## 4. Preserve native numeric boundary precision (P2)

`_band_expression()` currently renders every non-integer boundary as
`'<float(value)>'::DOUBLE`. This can round exact decimal inputs during the
comparison. The existing axis path passes typed values as DuckDB parameters.
Both paths should use a common, type-preserving comparison.

### Reproduction

Use a `DECIMAL(24,18)` premium column with the following values:

```python
from decimal import Decimal

values = [Decimal("9.999999999999999999"),
          Decimal("10.000000000000000000"),
          Decimal("10.000000000000000001")]
band = dnd.BinSpec(
    "explicit", column="premium",
    edges=(Decimal("9"), Decimal("10"), Decimal("11")),
    labels=("Under 10", "10 and above"), show_tails=False,
)
```

The new grouped result places all three values into `10 and above`. The
existing one-way axis and a manual SQL CASE correctly return counts of one
and two.

### Implementation

- Reuse `_interval_condition()` and retain the original numeric types of
  finite bounds. Prefer DuckDB's typed parameter binding when constructing
  classification relations. Where a persistent or temporary view needs SQL
  literals, serialize exact integers and decimals with their native types
  and use the appropriate floating-point representation for floating bounds.
  Keep safe binding of labels and identifiers. Cover the common compiler used
  by upfront, post-filter and inline column preparation.
- Express open-ended intervals using the finite endpoint comparison. Avoid
  introducing a floating infinity comparison that coerces a decimal or
  wide integer input to DOUBLE. Preserve the established null/non-finite and
  tail rules for both grouped columns and existing axis operations.
- Inspect automatic edge discovery for avoidable float conversions of exact
  DuckDB numeric results, including Decimal quantiles and collapsed point
  intervals. Preserve precision where the underlying edge calculation
  supports it. Keep the existing documented interval endpoint and labeling
  rules, with consistent classification across consumers.

**Acceptance.** The Decimal fixture returns counts of one and two for named
and inline bands, matching the manual SQL result and axis classification.
Verify values immediately below, at and above a boundary, including the final
inclusive endpoint, integer boundaries above the exact integer range of
DOUBLE, fractional decimal boundaries, and finite/infinite tails. Include
normal floating-point and integer data, automatic and explicit edges, nulls
and non-finite inputs. Check that totals reconcile and edge metadata/cache
keys retain consistent typed values. Preserve existing axis result parity.

## Final verification and handover

Add focused regressions in `tests/test_binned_groups.py` and relevant existing
tests. Run the full suite and repeat the three million-row benchmark variants:

```bash
PYTHONPATH=. uv run python scripts/benchmark_binned_groups.py --variant inline --inspect-plans
PYTHONPATH=. uv run python scripts/benchmark_binned_groups.py --variant named-inline --inspect-plans
PYTHONPATH=. uv run python scripts/benchmark_binned_groups.py --variant explicit --inspect-plans
```

Confirm the established query-count targets for an unchanged dataset and cache
capacity sufficient for the fixture.

| Scenario | Automatic edge discovery | Explicit edge discovery | Aggregate materializations |
| --- | ---: | ---: | ---: |
| First render | 1 | 0 | 1 |
| Apply new filters | 0 | 0 | 1 |
| Return to cached selection | 0 | 0 | 0 |
| Enable compatible cached-input rolling metric | 0 | 0 | 0 |
| Export | 0 | 0 | 0 |

Run the ordinary dashboard toggle regression benchmark as well. Record the
focused tests, query counts, timing and memory measurements, and any remaining
limitations in `docs/HANDOFF.md`. Document the post-filter reference behavior
alongside the existing binned-column semantics in the authoring help.

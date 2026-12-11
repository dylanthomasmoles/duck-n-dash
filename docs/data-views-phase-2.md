# DataViews phase 2 builder handover

Phase 1 baseline is local commit `45baebf`. Start with the DataViews section of
[HANDOFF.md](HANDOFF.md), then trace `views.py`, `ui.py`, `reports.py`,
`plots/aggregate.py`, `engine.py`, and `rolling.py` under `duckndash/`.

## Outcome

Reduce repeated DuckDB work while giving all built-in displays one execution
pattern. Ordinary constructors declare enough information for automatic planning.
Power users can still supply a DataView through `.from_view(...)`. Keep the
public constructors and standalone `data()` and `figure()` entry points.

## Date semantics

Calculate every metric, including rolling metrics, over the effective filtered
population before displaying it. Applied date predicates and local query
predicates restrict the input rows. A rolling window may only use qualifying
rows. A plot's `start` and `end` set its visible x-axis range. They do not enter
the plot's aggregate request, clip a bucket, redefine the calculation population,
or change rolling values. Two otherwise identical plots with different viewport
limits should share a materialization.

This intentionally changes ordinary TimeSeriesPlot behavior. Today its start
and end become QuerySpec reporting bounds and can change aggregation endpoints.
Keep QuerySpec start and end as calculation bounds for explicitly authored
queries, including DataViews. Treat plot viewport and explicit query bounds as
independent settings. A view-backed time series can accept plot start and end
as viewport options. Date predicates belong on the query or dashboard filter.

Reference values use the effective query population and their existing
mean/overall definitions. Zooming the plot can change where reference lines
and annotations are visible. It cannot change the underlying reference value.
Use dates between bucket boundaries and a mid-period end in parity tests to
catch accidental viewport clipping of input rows.

## Shared display contract

A display declares named requests, then renders resolved results. The planner
receives the resolved layout, metric registry, and applied filters. It plans
only selected displays and their data dependencies. It combines dashboard and
local predicates once, preserving scopes, ordering, post-filter staging, empty
selections, and source refresh behavior. Row and distribution requests keep
their existing scope restrictions.

```mermaid
flowchart LR
    A["Resolve controls and applied filters"] --> B["Collect visible data requests"]
    B --> C["Plan shared work"]
    C --> D["Resolve via engine and session cache"]
    D --> E["Project results for each display"]
    E --> F["Render dashboard"]
    E --> G["Export report"]
```

Illustrative internal interface. Reuse existing request and rendering code
where possible and keep the number of new types small.

```python
def data_requests(self):
    query = self.view.query if self.view is not None else self.query
    series = Aggregate(query, columns=self.y)
    requests = {"series": series}
    if self.average_lines:
        requests["references"] = TimeReferences(series, modes=self.average_lines)
    if self.annotations:
        requests["bounds"] = TimeBounds(series)
    return requests

def figure_from_results(self, results, metrics):
    series = results["series"]
    figure = self.figure_from_data(
        series.frame,
        metrics,
        query=series.query,
        average_frame=results.get("references"),
        reporting_bounds=results.get("bounds"),
    )
    # Apply the viewport to the axis only. Handle either bound independently.
    return self.apply_viewport(figure)
```

The dashboard and export use the same resolved inputs and can render with their
own themes. Standalone display calls resolve the requests they need through the
same path. A plot-backed table depends on the source plot's prepared table data.
When only the table is selected, resolve its data without building a chart or
fetching chart-only inputs.

## Planning and execution

1. Deduplicate identical effective requests, including auxiliary requests.
2. Union compatible aggregate metric lists. Match result shape, axis, grain,
   grouping, effective predicates, and query calculation bounds. Three weekly
   queries for quotes, sales, and conversion with compatible shapes should
   materialize one frame. Keep each consumer's original projection and column
   order. An explicit view contributes its full declared query even when a
   display projects fewer columns. Explicit and implicit requests may share.
3. Check that adding metrics cannot change the population or row set. In
   particular, an overall numeric rolling query can change staging and omit
   null-axis rows. Apply compatible shape rules to engine superset cache reuse
   as well as planner batching.
4. If an optional combined query exceeds memory, resolve the original requests.
   Retain bounded failure tracking so reruns skip failed unions. Errors in
   original requests propagate. Let the engine own the bounded session cache
   and source invalidation. Keep resolved frames for the render and export.

## Result shapes and exceptions

- Begin with time series, XY plots, KPI cards, and QuerySpec tables. References
  and annotation bounds are auxiliary requests. Deduplicate exact requests
  first. Overall references and period means can require distinct aggregates,
  and rolling mean references can use the window grain.
- Ordinary BarPlot and OneWayPlot use the categorical engine operation, including
  pooled ranking, category ordering, and source-row reaggregation for Other.
  Share identical requests initially. Preserve existing explicit view-backed
  bar selection separately. Cross-metric batching requires an equivalent
  category mapping.
- Raw plots, distributions, heatmaps, and scenario tables use their existing
  engine operations and result shapes through the same resolver. ROC and double
  lift carry statistics or diagnostics alongside their frames.
- Bootstrap is a nested case. The wrapped display resolves its requests against
  the derived bootstrap population once it is available.
- Preserve the existing hooks for custom displays. Custom displays may opt into
  the shared contract. Direct engine calls in custom displays remain outside it.

## Rolling SQL and measurement

Keep SQL optimization in the engine. The calendar compiler already reuses
complete input bucket aggregates within a rolling request. It still expands
each endpoint into its lookback buckets and aggregates across that expansion.
Profile the grouped trading workload and an aligned-calendar fixture at the
baseline before selecting an optimization. Test aggregating once per input
bucket and group and rolling over that compact series for aligned windows.
Measure whether compatible windows can reuse those bucket aggregates. Keep
exact membership for partial buckets, finer sampling, alternate axes, and
duration windows until a faster implementation proves parity. Preserve
derived metrics' formulas over independently averaged base dependencies.

## Acceptance

| Scenario | Three compatible series |
| --- | --- |
| First load | One main aggregate materialization |
| Apply new filters | One main aggregate materialization for the new selection |
| Return to a cached selection | Zero main aggregate materializations while the entries are retained |
| Generate report | Zero additional executions for inputs already resolved on that rerun |

Count actual aggregate executions separately from API calls and cache hits.
Measure reference, bounds, and categorical queries separately. Record DuckDB
operator rows and time plus server-side rerun time for the representative
rolling workload. A reduction in query count should correspond to less work.

Check figures, tables, order, report output, scoped and date predicates,
rolling behavior, mixed explicit and implicit requests, hidden dependencies,
and combined-query memory fallback. Compare existing outputs against phase 1
except for the agreed plot viewport change. Specifically, compare the same
points and reference values on two plots with different viewport bounds,
assert a single shared aggregate, and verify that changing the applied date
filter changes the calculation population. Test explicit QuerySpec bounds
independently of viewport limits.

Implement in slices. First deliver the shared QuerySpec path and viewport
behavior. Then optimize the measured rolling bottleneck. Move remaining
built-ins onto the contract around their existing operations. Document any
display that requires a different execution flow.

## Builder follow-up: one execution contract for custom displays

This follow-up supersedes the legacy-hook exception above. The phase 2 review
found a recurring architectural problem. Built-in displays resolve declared
requests, while inherited execution hooks let subclasses obtain data through a
second path. Restoring calls to overridden `data()` fixed chart values. Preserving
the supplied engine then fixed standalone OneWayPlot calls. The same subclass
still failed in report export because report dispatch inferred resolver opt-in
from an inherited `data_requests()` method and passed a different object. The
dashboard uses the same dispatch rule. Another engine-wrapper check would fix
one symptom and leave both execution contracts in place.

### Required change

- Use one display execution contract for built-ins and custom displays. A
  display declares its data requests and presents the resolved inputs. A
  display with no data declares no requests and still uses the same flow.
- Route dashboard rendering, standalone calls, and report export through that
  contract. Dashboard and report can differ in presentation and theme.
  They should resolve the same analytical inputs for the same effective state.
  Keep Bootstrap's nested population as a documented dependency using the
  same contract on the derived population.
- Retain ordinary constructors, `.from_view(...)`, and caller-facing
  `data(engine)` and `figure(engine)` convenience methods. Make legacy subclass
  overrides that participate in execution an explicit compatibility change.
  Identify the supported declaration and presentation methods in the authoring
  guide and show one migration from a custom `data()` override. Put
  post-query transformations in result preparation so a chart, plot-backed
  table, and report can consume the same prepared values.
- Remove dispatch that selects a raw engine or a resolver based on method
  inheritance or identity. Remove compatibility-only forwarding and
  override-specific branches once the shared path replaces them. Make an
  unsupported legacy display fail clearly with migration guidance if it would
  otherwise silently present different data. Inventory existing examples and
  extension tests and migrate them to exercise the supported contract.

### Acceptance

1. Use a custom display that declares a shared aggregate and transforms its
   resolved values. Assert that standalone calls, dashboard charts,
   plot-backed tables, and exports agree. Include a selected table with a
   hidden source display. Validate a no-data custom display as well.
2. Verify that a legacy execution override cannot silently bypass the plan
   or receive different argument types depending on the entry point. Cover
   the documented migration error or migration behavior with a focused test.
3. Retain the mixed-series **1 / 1 / 0** materialization counts across first
   load, Apply with new filters, and return to a cached selection. Confirm
   export adds zero executions for inputs resolved on that rerun. Retain
   optional combined-query OOM fallback and original-request errors.
4. Preserve the agreed viewport behavior and the reference-label fixes.
   Plot start and end control presentation. Applied date predicates control
   the calculation population. Explicit QuerySpec calculation bounds retain
   their existing meaning.

Start with a small inventory of current execution entry points. Implement the
common route, migrate the built-ins and example extensions, then remove the
legacy route. Report which hooks changed, what authors must migrate, and which
tests and performance checks passed.

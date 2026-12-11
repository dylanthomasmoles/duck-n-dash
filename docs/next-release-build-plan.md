# DuckNDash next-release build plan

Start from the current checked-out build and the [feedback log](next-release-feedback.md).
Read the latest [project handoff](HANDOFF.md) and the
[DataViews handover](data-views-phase-2.md). Preserve the shared display contract.
Use the existing engine cache and resolver for dashboard, standalone, and report
execution.

## 1. Restore filter defaults and support required selections

Change **Clear filters** to **Reset filters**. Reset the group's draft and
applied state together to its initial effective values. Use the same default
resolution for first render and Reset. Honor configured values, including range
endpoints and scoped defaults. With no configured default, keep the widget's
existing initial behavior, including unrestricted optional categorical filters
and source bounds for range widgets. Leave other groups' draft and applied
state alone.

Add `required=True` to selectbox filters. Require a valid configured default
when author-supplied choices are available. Validate source-derived choices
before applying a required filter. If choices or the required default are
unavailable and there is no valid applied choice, show an actionable message
and stop that dashboard run before display queries. Reset and incomplete or
invalid widget state must never remove the required predicate. Authors can keep
the existing optional selectbox behavior with the default `required=False`.

**Acceptance.** Cover form-based and immediate filters, single-choice and
multi-choice selectboxes, current selections, missing choices, default date,
datetime and numeric ranges, multiselect and boolean defaults, and independent
filter groups. Check the actual query population after Reset as well as widget
values. Document the Reset behavior change and the required setting.

## 2. Eliminate source scans for compatible mean references

Use the shared, pre-aggregated period values for ordinary `average_lines="mean"`
references when they match the reference population, grain, groups, calculation
bounds, and fill semantics. Use the existing shared display resolver and keep
reference math in the engine. Compute the mean per group over non-null period
values, preserving zero and existing explicit fills. An ordinary conversion
mean is a mean of period conversion values. An overall conversion reference
remains a ratio of totals.

For rolling reference metrics, use compatible **unwindowed** source-period
buckets at the reference's required grain. Preserve the existing mean definition
for derived expressions containing rolling dependencies. Use the source path
when the cached inputs do not establish equivalent values. If several references
still need source work, consolidate requests where their populations and result
shape match. Keep `average_lines=True` equivalent to `"overall"`.

**Acceptance.** Start with three compatible daily plots requesting quotes,
sales, and conversion. Enable mean references after the series are cached.
Require zero additional source scans and unchanged reference values. Repeat on
first load with means enabled and check that only the shared series query scans
source when its result suffices. Compare grouped, scoped, partial-period,
zero/null and mixed mean/overall results with the baseline. Include an aligned
rolling reference with reusable buckets and an incompatible-grain case that
falls back. Check report reuse and measure the first-toggle rerun separately
from rendering.

## 3. Return observed periods from shared time-series queries

Make the public time-series data shape the observed period/group combinations
from the effective reporting population. Determine row presence from qualifying
source observations before metric evaluation. A real row remains present when
all requested outputs are null, an output is zero, or a scoped metric has no
matching rows within that otherwise observed combination. Rows created solely
from a calendar cross product leave the shared result. Apply this to
`engine.query`, explicit and implicit DataViews, plot-backed tables, and report
tables through the same path. Keep dimension and metric ordering stable.

Use observed buckets directly for ordinary temporal aggregation. Where rolling
or reference calculations genuinely need missing calendar positions or
pre-reporting history, handle those in the corresponding calculation. Check
calendar distance explicitly before using a row-count window on sparse data.
For compatible cached rolling and reference work, use observed buckets plus
only the metadata and temporary calendar positions needed for parity. Preserve
current rolling, fill, reference, and filter semantics where they affect values
at observed points. Keep chart-specific gap markers or filled points in figure
preparation if needed to preserve existing line behavior. The chart and chart
export should use the same presentation path.

**Acceptance.** With channel A observed on Monday and channel B on Tuesday,
return exactly those two day/channel rows. Include an observed row with all
null results and one with a zero. Compare surviving metric values against the
baseline, including an explicit QuerySpec bound, a scoped metric, a date filter,
a gap longer than seven days, and a chart viewport change. Verify that an empty
population produces no synthetic rows. Check chart gap behavior, first-toggle
rolling values, and mean references before and after the shape change. Require
zero new source scans for eligible cached rolling and reference toggles. Add
a sparse grouped fixture to measure output row count, cache footprint, and
query cost. Remove temporary compatibility paths after these checks pass.

## 4. Improve layout, legends, labels, and authoring guidance

- **PlotGroup layout.** Tighten spacing between chart rows and review the
  margins that each figure reserves for titles, legends, references, and
  annotations. Use supported Streamlit layout options where available.
  Verify in a browser with two or more rows, at desktop and narrow widths.
- **Legends.** Set a compact default height cap and keep overflow scrollable.
  For grouped time series and XY plots with a single metric, show group names
  in the legend and retain metric context in the hover or chart. Provide a common
  legend style default at PlotGroup level, with explicit per-plot settings
  taking precedence. Leave synchronized cross-chart legend toggles for a
  separate request. Verify that report charts honor the same style.
- **Reference labels.** Use a distinguishable line style and theme-aware text
  with a subtle translucent backdrop where practical. Keep labels within the
  viewport, including when only a boundary point is visible. Preserve legend
  toggles for the line and its label. Test light and dark themes.
- **Time-series annotations.** Add optional vertical text and top/bottom
  placement, with the same contrast treatment where practical. Keep existing
  defaults for annotation constructors. Test both reference modes together
  with annotations and viewport bounds. The reported missing annotation is
  still unconfirmed. Record an exact reproduction if available.
- **Bar labels.** Allow inside labels to rotate before hiding them when space
  is constrained. Preserve formatting, stacked behavior, and the existing
  minimum readable size. Check narrow and wide bars, including negative values.
- **Authoring guide.** Add short examples for `AxisStyle(label="Quote date")`,
  `AxisStyle(label="")`, hiding tick labels, explicit mean and overall
  reference modes, resetting a required filter, and the new styling options.
  Document the observed-row result change and how it affects exported tables.

## Release verification

Run the full test suite and the million-row benchmark. Exercise one
representative dashboard from first load through Apply, return to a cached
selection, first rolling toggle, first mean-reference toggle, and export.
Record source scans separately from DuckDB work over cached data and report
server-side timings. Preserve the established **1 / 1 / 0** main aggregate
materialization counts, combined-query memory fallback, and export reuse.
Verify presentation in a browser separately from AppTest timings.

Implement in the order above. Capture the mean-reference baseline before
changing the temporal result shape. Recheck analytical and cache behavior after
the shape change, then tune presentation on the completed data path. Update
the handoff with behavior changes, commands run, scan counts, and any known
fallbacks or unresolved reports.

# DuckNDash dashboard controls follow-up

Implement three requests from the [release feedback log](next-release-feedback.md).
Use the current checkout and [project handoff](HANDOFF.md) as the baseline.
Keep the shared display planner, session cache, and dashboard/export parity for
applied settings. Fixed metric colours are already supported by `SeriesStyle`.

## 1. Format filter choices

Add optional `Filter(format_func=...)` for selectbox and multiselect widgets.
Use the Streamlit convention of a callable that receives a raw option and
returns its display label.

```python
Filter("cover", widget="selectbox", default=7,
       format_func=lambda value: f"£{value}k")
```

Pass the formatter to the widget. Keep raw values in widget selections, defaults,
required-choice validation, reset, applied predicates, and query cache keys.
Preserve option order. Keep the existing unformatted behavior for filters that
omit the callback. Validate that the formatter is callable and reject it for
widgets that do not support this option. Keep report filter summaries as they
are in this slice. The formatter controls the choice labels.

**Acceptance.** With numeric options 7 and 10, show £7k and £10k and verify that
selecting either queries the corresponding number. Cover multiselect Apply,
required selectbox Reset to a formatted default, and reuse of cached results
when returning to a previous raw selection.

## 2. Put controls next to displays

Accept an existing `ControlGroup` as an item in `Dashboard(layout=...)`. A
control group immediately before a plot or PlotGroup appears above it. This
first slice covers DuckNDash controls backed by Streamlit widgets. General
Streamlit objects and interactive widgets in offline HTML remain separate
extensions.

```python
grain = Control("trend_grain", "selectbox", "daily",
                options=("daily", "weekly"), label="Period")
trend = TimeSeriesPlot("Quotes", x="quote_date", y="quotes", grain=grain)
dashboard = Dashboard(
    "Quotes", dataset, metrics,
    layout=(ControlGroup("Trend settings", grain), trend),
)
```

Retain existing `Dashboard.controls` and form Apply behavior. Allocate layout
containers in author order, render the inline controls into their containers,
then resolve metrics and display definitions and plan the selected displays.
Render those displays into their slots in the same rerun. Reuse the existing
control state and avoid a second rerun to apply settings. Validate group and
control names across central and inline placements and keep widget keys stable.
Inline groups stay out of the display selector and subplot membership. Their
applied values contribute to report metadata and invalidation, and the offline
report shows the resulting chart and selected setting.

**Acceptance.** Place a grain dropdown between two displays and verify the
rendered order. Change and Apply its value and verify the dependent query uses
the new grain in that rerun. Cover a dashboard with both central and inline
controls, duplicate names, preserved draft and applied values, and an export
that records the applied setting. Check that control placement adds no
analytical queries and compatible displays still share a result.

## 3. Indicate slow dashboard work

Use a single dashboard-level spinner for the active action. Use the selected
copy:

| Action | Copy |
| --- | --- |
| Initial load and explicit Refresh data | Getting our ducks in a row… |
| Apply or Reset filters | Birds of a feather filter together… |
| Other slow analytical work, such as applying an analysis control | Counting ducks. Some keep moving… |

Cover data initialization, explicit refresh, and the analytical work that
follows a submitted change. Start the spinner before blocking work. Use the
framework's delayed display behavior where available so a fast cached rerun
stays quiet. Keep the existing export spinner. Ensure the dashboard spinner
clears when work completes, fails, or stops for filter validation, and avoid
nesting dashboard spinners or adding a rerun just for status.

**Acceptance.** Exercise initial load, Refresh data, filter Apply and Reset,
and an analysis control with deliberately slow work. Verify the expected text
appears while work is underway and clears afterward, including after a handled
failure. Check a fast cached rerun and report export separately. Use a browser
for spinner timing and placement.

## Handover checks

Add focused regressions for filter label/value separation, layout control
resolution, and spinner action selection. Run the full suite. Verify first-load,
Apply, and return-to-cache query counts against the current baseline. Add short
authoring examples for formatted choices and inline controls. Record tests,
browser verification, and any remaining limitations in the project handoff.

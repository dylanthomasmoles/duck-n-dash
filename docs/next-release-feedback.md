# DuckNDash next-release feedback

This log records user feedback after the DataViews performance work, what we
confirmed in the current build, and the actions to carry into release planning.
The team reports that the DataViews speedups are noticeable on large datasets.
Release scope and sequencing are open.

## Logged requests and actions

| Request | Classification and current behavior | Action |
| --- | --- | --- |
| PlotGroup padding and gaps between rows make plots feel cramped and disconnected. | Layout issue. PlotGroup has no spacing setting, and each chart can reserve space for margins, labels, and a legend. | Check a multi-row group in the browser and tighten chart margins and group spacing together. Authors can use `customise` to reduce Plotly margins or reposition legends today. |
| Authors are unsure how to rename or remove axis labels. | Existing functionality with a discoverability gap. | Add examples near the first chart in the authoring guide. Use `x_axis=AxisStyle(label="Quote date")` to rename a title and `y_axis=AxisStyle(label="")` to remove it. Hiding tick labels separately is available through `customise` and `showticklabels=False`. |
| Clear filters removes author defaults and can make a selectbox unrestricted. | Behavior issue. Clear currently empties the applied predicates and removes the selectbox selection. Configuring a single allowed option still permits unrestricted results after clearing. Author-defined range defaults are also lost. | Preserve author defaults on reset and give authors a way to require a selectbox choice. Check that widgets and applied predicates agree after reset and that a required choice cannot become unrestricted. A fixed population restriction can be applied in dataset preparation today. The exact Clear and Reset controls are open for roadmap discussion. |
| Daily quote references show a total with `average_lines=True`. | Existing behavior with a misleading shorthand. `True` means `"overall"`, which gives the reporting total for counts or a ratio of totals for conversion. | Keep the existing shorthand compatible and use explicit modes in examples. Use `average_lines="mean"` for average daily quotes, or `{"quotes": "mean", "conversion": "overall"}` for mixed units. |
| Enabling `average_lines="mean"` makes a dashboard slow. | Confirmed performance issue. Compatible chart series still share their main query. Mean references separately rebuild period aggregates from source, and charts with different metric requests can each trigger that work. | Compute ordinary means from compatible resolved period values. For rolling means, reuse compatible unwindowed source-period buckets when available. Preserve overall totals and ratios of totals. Require zero additional source scans when enabling mean references for the first time with sufficient cached inputs and compare reference values against the current implementation. |
| Annotations appear to be ignored when a reference line is enabled. | Possible bug. A daily-count reproduction displayed the annotation with both `True` and `"mean"`. Reporting bounds and the viewport affect visibility. | Collect an affected chart definition, date bounds, and screenshot. Determine whether the annotation is omitted, outside the viewport, or visually obscured. |
| Reference lines look too similar to the plotted series, and their values are hard to read. | Presentation improvement. Reference traces inherit the series color and can be targeted by style today. | Try a lighter or dashed reference line, theme-appropriate high-contrast text, and a small translucent backing. Preserve legend toggling between a series and its reference. Authors can target `SeriesStyle(role="reference", line=LineStyle(dash="dot"))` today. |
| Time-series annotations need vertical text, top or bottom placement, and improved contrast. | New presentation options. Plotly customization can already change text angle, placement, and background. | Consider first-class annotation style settings and reuse the contrast treatment from reference labels where practical. |
| Bar value labels disappear on narrow bars. | Existing behavior with an improvement opportunity. Inside labels are horizontal and hidden when they cannot fit at the configured minimum size. | Try automatic rotation before hiding labels. Authors can use `bar_labels="outside"` on unstacked bars or set bar trace `textangle="auto"` through `customise` today. |
| Legends take too much space, repeat the metric name, and should have a common PlotGroup option. | Compact legends and shorter names are presentation improvements. Common styling and a single interactive legend that controls several plots are different requests. | Try a smaller height cap and use group-only names for grouped time-series and XY plots with one metric. Clarify whether PlotGroup needs a shared style or synchronized toggles. Authors can move or hide legends with `PlotStyle` and cap their height with Plotly `legend.maxheight` today. |
| Data tables show day/group rows with all metric values missing. | Query result-shape issue. Time-series queries generate a complete day-by-group grid and left-join observations. A table receives those synthetic combinations from the shared result. | Remove synthetic rows from shared time-series results. Return period/group combinations with qualifying source observations and preserve actual groups with null metrics or zero values. Keep any calendar handling required for rolling calculations and trace gaps within those features. |

## Confirmed examples

- **Daily count references.** With one quote on each of three days,
  `average_lines=True` gives 3 and `average_lines="mean"` gives 1.
  The tested annotation appeared in both figures.
- **Mean reference performance.** On a synthetic million-row fixture, three
  compatible daily charts shared one initial series query. Enabling mean
  references in the same session ran three source-backed reference queries
  and zero new series queries. Repeating the selection ran neither. The
  first toggle took about 78 ms for planning and resolution on that fixture,
  excluding chart rendering.
- **Synthetic rows.** If channel A has zero sales on January 1 and channel B
  has one sale on January 2, the daily table currently contains both observed
  rows plus an empty B row on January 1 and an empty A row on January 2.
  Removing the synthetic rows at the shared-result stage replaces the earlier
  proposal to hide blank rows only in tables. Verify seven-calendar-day window
  membership across gaps, intended line breaks, table and export parity, and
  cached rolling and reference reuse when changing the result shape.

## Repository references

- [Authoring guide](authoring.md)
- [Dashboard engine guide](dashboard-engine.md)
- [DataViews phase 2 handover](data-views-phase-2.md)
- [Current project handoff](HANDOFF.md)

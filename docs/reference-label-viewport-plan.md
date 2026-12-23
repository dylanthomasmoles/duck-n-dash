# Average-line labels at the viewport edge

## Problem

A user reported an average-line value card disappearing off the right edge of
a time-series chart when one group has only one day of data at the last plotted
date. Reproduced the right-facing card on merged commit `ee76235` with a primary
group spanning January 1–30 and a second group with a single value of 1,234,567
on January 30.

In `TimeSeriesPlot.figure_from_data()` in `duckndash/plots/aggregate.py`, the
reference card initially points right. The current exception requires its
reference to collapse to a single point whose timestamp exactly equals the
explicit viewport end. This misses automatic axis ranges and a date-valued
`end`, which includes the entire final day. `_reference_badge()` then builds a
pixel-sized shape extending past the available plot area.

## Fix

Keep the card anchored at the first visible point of its reference line or
segment, including a single-point reference. Choose its direction using the
visible horizontal range of the whole chart.

```text
Left-facing card                          Right-facing card

|                         [1,234,567]● |   | ●[1,234,567]                         |
                              anchor          anchor
```

- Resolve the visible start and end from the explicit plot viewport where
  provided and the displayed time-series extent otherwise. Use the chart-wide
  extent across groups and metrics. Use actual plotted coordinates for inferred
  bounds and the existing nanosecond conversion for explicit date/datetime
  bounds. Handle automatic, partial and fully specified viewports consistently.
- After the existing reference clipping, use the first visible reference
  coordinate as the anchor. Use the same inward-facing midpoint rule already
  used for inside event labels. An anchor in the left half of the visible
  range points right; an anchor in the right half points left. This gives the
  card the larger share of available chart width, including in a narrow
  PlotGroup cell. Handle a single-coordinate chart or incomplete range with a
  deterministic fallback, respecting an explicitly limited left or right edge.
- Replace the existing exact-match exception with this common placement rule.
  Pass the resulting direction to `_reference_badge()`. Keep its rounded
  translucent card, text, legend group and reference trace together. Reuse the
  existing shape rendering in dashboard and HTML export. Margin reservation
  should remain bounded and should not be the mechanism for keeping a shape
  inside the plot viewport.
- Preserve the reference calculations, reference periods, line start/end,
  axis bounds, displayed series, styling defaults and query caching. This is a
  figure-placement fix and should require zero additional analytical queries,
  no new authoring parameters and no changes to existing dashboards.

## Acceptance

- Make a grouped daily chart with one series covering a month and another
  containing only the final day. Verify that the final group's card points
  left and remains fully visible with the default automatic viewport.
- Repeat with `end=date(2026, 1, 30)`, an exact midnight datetime end, a
  slightly later end, partial viewport bounds and a cropped range. Verify
  that the label follows the visible reference anchor. Check the corresponding
  left-edge case and a chart containing just one distinct date.
- Cover a short series beginning near the right edge, a reference period
  starting in the latter part of a chart, and an ordinary full-span reference.
  Each card remains anchored to its reference's starting coordinate. Verify
  the reference values, primary data and query count against the baseline.
- Add focused geometry assertions to the existing reference-placement tests
  in `tests/test_chart_followup.py` or `tests/test_data_views.py`. Test with
  the shared dashboard figure and exported HTML, including a long formatted
  value and narrow plot widths. Inspect the actual Plotly labels in a browser
  since an anchor assertion alone does not establish that text is unclipped.
  Confirm legend hiding/restoring still toggles the linked card.

Run the focused regressions and full suite. Record the browser verification
and query counts in `docs/HANDOFF.md`.

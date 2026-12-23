# Average-line placement and annotation width

Builder handoff · Proposed · Presentation only

Two independent changes for `TimeSeriesPlot`. Keep the shared figure path for
standalone plots, PlotGroups, explicit views, dashboards and exports. No query,
cache, metric, filter, viewport or report-specific changes.

## 1. Place average values by visible x position

The current 180 px estimate for responsive plots makes labels turn left too
early. Labels of different lengths can point in opposite directions at the
same boundary. Replace the direction rule in
`duckndash/plots/aggregate.py` with one rule for fixed and responsive plots.
This supersedes the width-based direction guidance in
[the earlier plan](reference-label-performance-plan.md).

Use the first visible x coordinate of each reference line after clipping.
Compare it to the entire visible axis, shared across groups, metrics and
reference periods. At exactly 90% face right. Beyond 90% face left.
Do not move the anchor or compare against the end of the individual line.

```python
span = visible_high - visible_low
if span > 0:
    # Integer nanoseconds keep the boundary exact.
    inward_right = 10 * (left - visible_low) <= 9 * span
else:
    # Preserve the existing single-coordinate and one-sided viewport rule.
    inward_right = viewport[0] is not None or viewport[1] is None
```

Resolve the visible bounds once. Honour explicit viewport endpoints, including
the existing date end-of-day and exact datetime semantics. Use the shared
primary extent for automatic endpoints. When event annotations set an explicit
axis range, use that same range for direction where it determines the final
viewport. Keep partial autorange behaviour consistent with the rendered figure.

Remove the 180 px fallback and fixed-width estimate from the direction decision.
Keep the pixel width calculation for drawing the rounded card. Preserve batch
shape insertion, legend toggling, colours, text, hover, layering and the existing
customisation order. This is a build-time heuristic. Long labels may clip on
narrow charts. Do not add browser measurement, resize handlers or axis padding.

### Acceptance

- On an axis from 0 to 100, anchors at 0, 75, 89 and 90 face right. Anchors
  just beyond 90 and at 100 face left. Test using real timestamps.
- Short and long values at the same anchor always agree. In the existing
  January fixture, both groups face right on the 22nd and left on the 29th.
  The group starting on the 27th of a 1–30 range now faces right.
- Test a right-edge singleton on a wider axis, a single-coordinate axis,
  one-sided limits, clipped segments, annotation-expanded ranges, and date
  versus datetime ends. Changing viewport can change direction, never values.

## 2. Add a per-event width limit

In `duckndash/models.py`, add the same keyword-only field to
`DateAnnotation` and `DatetimeAnnotation` and share validation.

```python
max_width: int | None = field(default=None, kw_only=True)
```

```python
annotations = (
    dnd.DateAnnotation("2026-04-01", "New pricing model introduced",
                       position="inside bottom", max_width=220),
    dnd.DatetimeAnnotation("2026-04-15T12:00:00", "Partner rollout",
                           position="top", max_width=160),
)
```

- Accept positive integer pixels or None. Reject booleans, floats and strings
  with TypeError and non-positive integers with ValueError. Mention max_width.
- None preserves the current defaults exactly. Outside labels use the original
  right margin plus 64 px (normally 100 px). Inside labels use 72 px.
  An explicit value replaces that budget in either direction. It is a maximum
  including padding, never a forced width or an extra margin.
- Keep dictionary shorthand unchanged. Use annotation objects for overrides.
  Width applies only to event labels. When the same object is supplied to
  `reference_periods`, only its timestamp and text participate, as today.
- In `TimeSeriesPlot.figure_from_data`, retain one merged card per timestamp,
  position and orientation, in authored order. Use the smallest explicit
  width among merged labels. Unspecified widths defer to an explicit value.
  Keep one vertical marker per timestamp.
- In `_add_event_labels`, pass the resolved physical width to
  `_fit_event_label` before its existing rotation swap. For vertical labels
  this controls horizontal space for the rotated block. Preserve all height
  caps. Keep wrapping, markup, ellipsis, full hover text and the tiny-budget
  fallback. Outside margins grow only to the fitted size. Inside labels
  continue to consume no extra margin. Very large overrides can crowd a narrow
  plot and do not guarantee a fit.

### Acceptance

- Omitted and explicit None produce identical figures. Test both models,
  validation, all four positions, vertical text, narrow and wide overrides,
  merged events, markup, hover and tiny budgets. Verify a longer horizontal
  label fits on one line with a suitable override and wraps at the default.
- Verify the width of one event cannot affect another event's default.
  Confirm reference-only usage leaves queries and average cards unchanged.

## Verification and handback

Update direction expectations in `tests/test_chart_followup.py` and extend
annotation coverage there and in `tests/test_time_series_enhancements.py`.
Check standalone and report geometry, legend visibility and unchanged scan
counts. Run the full suite with `.venv/bin/python -m unittest discover -s tests`.
Inspect a wide chart and a narrow PlotGroup with the same late boundaries.
Include screenshots showing the 90% transition and default versus wider
event labels. Record any clipping seen on narrow charts.

Update `docs/authoring.md` with both examples, units, defaults, rotation,
merged-label behaviour and the placement trade-off. Record the verification
in `docs/HANDOFF.md`. Keep the two changes separately reviewable.

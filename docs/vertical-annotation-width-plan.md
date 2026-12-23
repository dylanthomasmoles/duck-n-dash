# Make max_width follow the direction of annotation text

Builder handoff against `2e75456`. This supersedes the vertical sizing rule in
[the previous plan](annotation-width-and-average-placement-plan.md). Leave the
90% average-line placement rule and all data processing unchanged.

## Author experience

```python
dnd.DateAnnotation(
    "2026-04-01",
    "New pricing model introduced",
    position="inside bottom",
    vertical=True,
    max_width=220,
)
```

On a chart with enough room this should show the full phrase in one vertical
line. Today the label still wraps because 220 px increases the space for
additional columns of rotated text while the line length remains capped at
120 px or less. Reproduce this before changing the layout.

Define `max_width` as the maximum length of a line **before rotation**, in
pixels including padding. It is a cap, so short text takes only the space it
needs. Apply this to both `DateAnnotation` and `DatetimeAnnotation`.

| Author setting | Required behaviour |
| --- | --- |
| Omitted or None, either orientation | Preserve existing sizing, wrapping, margins and fallback |
| Horizontal with explicit width | Preserve the current horizontal override |
| Vertical with explicit width | Allow a longer or shorter vertical line within available height. Preserve the default horizontal space for rotated columns |

Keep validation, dictionary shorthand and merging unchanged. For a shared
card use the smallest explicit limit. Ignore unspecified limits when any
explicit value exists. Styling in reference_periods still has no effect.

## Implementation

In `duckndash/plots/aggregate.py`, keep the explicit limit separate from the
default physical width in `_add_event_labels`. The current early default
loses the distinction between an omitted width and an override. Continue
passing physical dimensions to `_fit_event_label`, which already swaps them
for rotation. Do not rotate the limits twice.

```python
physical_width = 72 if inside else base_right + 64
physical_height = default_height  # existing budget less the anchor offset
if explicit_limit is not None:
    if vertical:
        physical_height = min(explicit_limit, safe_height)
    else:
        physical_width = explicit_limit
```

Compute the available height after normal layout and legend margins. Use the
existing height budgets for default cards. Explicit vertical widths may
exceed the old 48, 96 and 120 px caps. The following is the proposed safety
policy, internal to the renderer.

1. **Outside top and bottom.** Fit ordinary cards first. Reserve their actual
   top and bottom space. For vertical overrides keep at least one third of
   the original data height available for the plot, with a 120 px minimum
   where possible. Never shrink space already used by default cards. If
   there is no spare space, use only the existing default budgets.
   For each side estimate the largest fitted height requested, including
   the anchor offset. Share any spare height between sides in proportion
   to their additional needs. A single side may use all spare height.
   Refit to the allocated limits and grow each margin only by the tallest
   fitted card on that side. Results must be independent of event order.
2. **Inside top and bottom.** Once outside margins are final, allow an
   explicit vertical card to use the remaining plot height less the anchor
   offset. Never expand margins for inside cards. Preserve current inside
   sizing for labels without overrides.
3. Include padding once and account for the offset once. Preserve markup,
   manual breaks, wrapping, ellipsis, full hover text on truncation and
   the existing compact fallback when even one character cannot fit.
   Keep chart height, axis ranges, marker count and anchor directions intact.
   Collision avoidance between different event labels is out of scope.

## Verification

- Update the rotated expectations in `tests/test_chart_followup.py`. The
  current 38/53 px test measures how many columns fit. Replace it with a
  test that varies the length of a single line and separately verifies
  that explicit line breaks still work.
- With a 600 px plot and one event, test all four positions and both
  annotation models. Compare None, a short limit and 220 px. The example
  phrase should fit on one rotated line at 220 px without an ellipsis.
  A smaller limit must wrap or truncate. Check actual text and angle.
- Test tiny and excessive limits, short plots, simultaneous top and bottom
  overrides in both orders, ordinary cards sharing a side, and inside
  overrides after outside margins grow. Verify a useful plot area remains.
  Check merged widths, unchanged defaults and horizontal behaviour.
- Confirm dashboard, standalone and exported figures agree. Inspect a wide
  chart and a narrow PlotGroup in a browser. Capture before/after examples
  showing the longer vertical line and a height-constrained example.
- Run `.venv/bin/python -m unittest discover -s tests`. Keep the existing
  average-line, query-count and report regressions passing.

Update `docs/authoring.md` and the current guidance in `docs/HANDOFF.md`.
Explain that existing explicit vertical overrides now affect line length,
that height can constrain them, and that horizontal and default labels are
unchanged. Include screenshots, test results and remaining limitations.
No new API fields, rendering components or query work are required.

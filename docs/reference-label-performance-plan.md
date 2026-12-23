# Average-line label performance and placement

## Objective

Recover the rendering performance lost during the average-line label changes,
and keep reference labels consistently after their starting marker unless the
label would risk clipping at the right edge of the chart. No authoring API
changes are needed.

This follow-up supersedes the midpoint placement rule in
[reference-label-viewport-plan.md](reference-label-viewport-plan.md). Preserve
the right-edge singleton fix from that plan.

## Evidence

Profiling the same prepared 180-day, 50-series chart across commits gave the
following median figure-construction times (local Python/Plotly environment).

| Commit | Without averages | With averages |
| --- | ---: | ---: |
| `0143567`, before rounded cards | 20 ms | 32 ms |
| `52fddbb`, rounded backgrounds | 21 ms | 123 ms |
| `1cd4ae4`, reference presentation | 19 ms | 122 ms |
| `8f675ba`, combined shape labels | 19 ms | 166 ms |
| `04e68ee`, viewport fix | 20 ms | 167 ms |

The current renderer adds a Plotly shape per reference value via
`_reference_badge()` in `duckndash/plots/aggregate.py`. Repeated calls
reconstruct and validate the growing shapes collection. An in-process,
read-only prototype collected the card definitions and assigned them to the
layout together. On three charts with compatible data and mean references:

| Series per chart | Current construction | Batched prototype |
| ---: | ---: | ---: |
| 20 | 118 ms | 53 ms |
| 50 | 519 ms | 105 ms |
| 100 | 1,816 ms | 212 ms |

The prototype produced identical figure JSON with the existing placement rule.
In the separate 50-series, three-chart Streamlit filter fixture, Apply took
565 ms with the current implementation and 150 ms with the prototype, with
one combined source query in each. Streamlit still displays figures in order;
the reduced construction cost narrows the delay between them. These are local
measurements, to be reproduced and verified by the builder.

The latest viewport fix uses the visible midpoint to decide direction. Any
reference starting in the right half therefore faces left, including late
reference periods with ample room for a right-facing label. This produces
the inconsistent appearance reported by the user.

## 1. Batch reference card shapes

Keep the existing reference calculations and figure contract. Change the
reference-card helper to construct a shape definition, then accumulate the
definitions in the existing reference loop. Apply them together to the figure
in a single layout-shapes assignment or update.

```python
cards = []
for reference in references:
    # Existing reference trace construction and geometry.
    cards.append(reference_card(...))

figure.layout.shapes = (*figure.layout.shapes, *cards)
```

This is illustrative code for the existing renderer. A dict or Plotly Shape
definition is sufficient; avoid introducing a new display abstraction. Preserve
shape ordering relative to event markers, existing shapes and author
customization. Construct the completed reference shapes before the event-label
and customization paths run. Existing legend groups must continue to toggle
the reference trace, value text and its rounded translucent background together.

The same figure builder serves the dashboard, standalone figures and report
exports. Keep the optimization there. Reuse the existing shape layout and
style; changing the styling or introducing parallel rendering is unnecessary.

## 2. Restore the normal label direction

The default placement is a reference value card starting at the first visible
coordinate of its line/period and extending to the right. A vertical event
marker at that coordinate should be followed by the label inside the period.

```text
General case                         Right-edge exception

|    |[average]──────────────       |   |                        [average]| |
     period start                                        single point / edge
```

- Retain the chart-wide visible extent calculation and reference clipping from
  `04e68ee`. Replace the broad midpoint orientation rule with a sufficient-space
  check. The card should face right when there is feasible room for its full
  width. Face left only when its rightward placement risks clipping and the
  left side provides more room. Keep the anchor at the first visible reference
  coordinate in either direction.
- Use the existing pixel card-width calculation and the anchor's normalized
  position between the visible x bounds. Estimate the available space to the
  right from the remaining fraction of the plot area and the plot's interior
  width. Use an actual fixed figure width where available. Streamlit plots are
  generally responsive, so the server cannot know the final browser width at
  figure construction. Use a conservative, shared reference interior width
  justified by the narrow PlotGroup browser fixture (initial candidate around
  200 px, with measured fixtures around 227 px). A compact deterministic
  near-edge rule is preferable to a complex browser-specific placement system.
  Verify and document the estimate against narrow and wider panels. If the
  estimate proves inadequate, report the evidence before expanding scope to
  browser-side layout logic.
- The exact right-edge (including automatic ranges and date-valued ends) has
  no available space to the right, so the existing reported singleton must
  still face left. Retain the single-coordinate/partial-bound fallback. Avoid
  introducing an exact timestamp equality requirement again.
- When neither side can fit the complete card, choose the side with more
  space using a deterministic fallback. Keep the current viewport bounds and
  ordinary chart margin behavior; preserve explicit date/datetime semantics.
  No changes to reference values, filter semantics, legend behavior or event
  annotations are required.

## Acceptance and evidence

### Geometry and behavior

- The typical reference period label starts to the right of its vertical
  marker, including at a marker slightly beyond the midpoint with ample room.
  Test multiple periods and groups in the same time series.
- The original month-long primary series with a single-point series on the
  final date still shows its full 1,234,567 label facing inward. Cover automatic,
  date and datetime bounds, a short late series, cropped references and a
  single-date plot.
- Inspect actual text and card bounding boxes in a browser at the right edge
  and at late period markers in narrow PlotGroup cells and wider single charts.
  Check both themes, dashboard and exported HTML. Verify legend hide/restore,
  the event markers and ordinary author customization. Preserve trace and shape
  ordering and the card text style.
- Compare figures with the baseline, allowing only the intentional corrected
  label direction. In a fixture where orientation does not change, the figure
  JSON should remain equivalent. Test that data, reference values, axis bounds,
  and report output are preserved.

### Performance

Use the same three-chart, 180-day fixture with 4, 20, 50 and 100 series and
average lines disabled/enabled. Include multiple reference periods with fewer
groups, since performance tracks the number of cards. Benchmark prepared-frame
figure construction separately from Streamlit serialization and execution.
Run multiple samples and report medians, with before/after output parity.
The goal is to approach the prototype timings at 50 and 100 series and avoid
a regression for a small number of cards. Also reproduce the end-to-end Apply
fixture and measure the delay between chart renders.

Use the existing dashboard query-count benchmark for cold render, Apply and
cached return. Compatible charts retain **1 / 1 / 0** main source aggregate
materializations; cached reference/rolling toggles and export require no new
source work where eligible. Run focused regression tests and the full suite.
Document before/after timings, browser measurements and any remaining placement
limitations in `docs/HANDOFF.md`.

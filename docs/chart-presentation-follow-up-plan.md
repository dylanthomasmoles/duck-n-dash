# DuckNDash chart presentation follow-up

Build from the current release and the [outstanding feedback](next-release-feedback.md).
Preserve the shared request and result contract. Presentation changes should
consume existing resolved inputs. Any additional analytical request belongs
in the shared planner.

## 1. Rounded reference-value backgrounds

Show each reference value over a small, translucent, rounded background
with no outline. Use theme-aware text and background, modest internal
padding, and the existing inward-facing anchor at a viewport edge. Keep
the reference line dotted and associated with its metric or group.

Prototype a Plotly layout annotation for the text and a rounded SVG path
shape behind it. An annotation's built-in background is rectangular. Use a
pixel-sized path anchored at the annotation's data coordinates so the radius
and padding stay constant while zooming. Compose the path from straight edges
and quadratic curves. Adjust it to the rendered label's width, including
negative values, formatting, and font size. Keep the annotation background
transparent and the shape stroke disabled. Verify paint order before settling
on the implementation.

Tie badge visibility to the reference trace. Try native legend grouping for
the shape where practical and verify actual browser behavior. If it cannot
keep the text and background synchronized, use Plotly visibility events in
the dashboard renderer and interactive report rather than independent clickable
legend entries. Keep the badge in Plotly figure state so print or image
generation includes it. Verify this in the prototype before expanding the
renderer change. Avoid maintaining different badge implementations for dashboard
and report.

**Acceptance.** Check round corners, no outline, padding, and contrast in both
themes. Check click, double-click isolation, zoom, reset, resize, and a reference
at a viewport edge. The line and badge hide and reappear together. Verify the
dashboard, offline report and print output. No extra analytical queries.

## 2. Opt-in subplots with one legend

Add `PlotGroup(..., as_subplots=True)`. The default uses the existing
independent chart layout. With the flag enabled, the entire group renders as
one Plotly figure. Use `max_columns` for its layout, preserve panel titles
and per-panel axes, and use the group legend setting at figure level.

Start with TimeSeriesPlot and XYPlot panels. Set an explicit supported set
and test every member of the authored group, including currently hidden plots.
Reject unsupported types or panel features the compositor cannot preserve.
The error should name the offending displays and advise turning off
`as_subplots` or moving them to another PlotGroup. A group must never render
some members as subplots and others as independent charts.

Match grouped series by grouping column names and values, using trace metadata
rather than displayed legend labels or trace order. Give matching series the
same color and legend group, show one entry, and include each panel's companion
reference traces and value badges in the visibility change. Keep groups with
unrelated identities independent. Compose prepared figures through the shared
rendering flow, preserving axes, annotations, and supported styling. Export
the group as one interactive chart with one legend.

**Acceptance.** Use small multiples with some missing group values in one
panel and different discovery orders in another. Verify color and legend
identity, single click, double-click isolation, titles and axes, reference
badges, selected panels, and dashboard/export behavior. Test unsupported
members, including hidden ones. Check query counts against the independent
layout.

## 3. Reference periods independent of annotations

Add an opt-in date-keyed mapping to TimeSeriesPlot. Map each boundary to a
label for the period beginning at that boundary. Keep `average_lines` for
the calculation mode.

```python
plot = TimeSeriesPlot(
    "Daily quotes",
    x="quote_date",
    y="quotes",
    average_lines="mean",
    reference_periods={
        date(2026, 4, 1): "Pricing launch",
        date(2026, 5, 1): "Follow-up",
    },
)
```

Use separate inputs for the two jobs. Authors can reuse the same date in an
annotation and a reference period when they want a vertical marker as well.
Sort boundaries chronologically. A boundary belongs to the period beginning
there. Include the reporting interval before the first boundary and after the
last, clipping line geometry to the viewport. Viewport changes must only
change presentation. Omit a period when there is no usable reference value.

Start with boundaries aligned to the chart grain and any source-period grain
used by a mean reference. Validate misaligned dates clearly rather than
silently attributing a whole weekly or monthly bucket to the wrong period.
Reuse compatible period values for segmented means. Compute segmented overall
references from the appropriate reporting population when an aggregate such
as a ratio of totals needs source inputs. Route those operations through the
planner and preserve scoped filter behavior. Enabling period references
should not change the chart series or table rows.

**Acceptance.** Check periods before, between, and after two boundaries,
boundary-day ownership, filtered dates, groups, an empty period, a cropped
viewport, and both reference modes. Check a ratio of totals against the mean
of daily ratios. Verify zero additional source scans for eligible cached means
and preserve the original full-range behavior when no mapping is supplied.

## 4. Consistent bar value-label orientation

Add a chart-wide `bar_label_orientation` setting with `"auto"`,
`"horizontal"`, and `"vertical"`. Keep `"auto"` as the default. Apply an
explicit angle uniformly to value-label traces. Labels that still cannot fit
should respect the existing minimum readable size and hide threshold.
Preserve number formatting, label position, and stack totals. Use the common
bar-label presentation path for displays that expose `bar_labels`.

**Acceptance.** Render grouped bars with equal widths and different heights and
label lengths. Confirm that both fixed modes produce consistent angles for
visible labels, auto remains responsive, and short, negative, and stacked bars
retain their existing label placement and readability behavior. Check
dashboard and offline report.

## Verification and handover

Prototype the rounded badge and subplot composition first, with browser checks
on both surfaces. Ship the orientation setting independently if useful.
Validate segmented reference semantics separately from badge rendering.
Run focused tests and the full suite. Record query counts for subplot and
reference cases, visual verification results, the supported subplot set,
and any known limitations in the project handoff.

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

## 2. Plot groups

To migrate an old group, delete `as_subplots=True`. Each chart renders and
exports separately, with the group's legend style as its default.

## 3. Reference periods independent of annotations

Use a date-or-datetime-to-label mapping or a tuple of annotation objects
for reference starts. Keep `average_lines` for the calculation mode.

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

Verify the rounded badge in the dashboard and offline report. Run
focused tests and the full suite. Record query counts for reference cases
and visual verification results in the project handoff.

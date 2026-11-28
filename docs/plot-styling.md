# Plot styling examples

Use this guide for the simplified styling API introduced in v5.5. For dashboard
setup and metric registration, see the [full usage guide](dashboard-engine.md).

All examples assume:

```python
import duckndash as dnd
```

Names such as `revenue`, `conversion`, and `quotes_rolling` must be registered
metrics; `date`, `channel`, and other source columns must exist in your dataset.
The examples configure plots that you can add to your dashboard as usual.

## Reusable styles and individual series


Every built-in plot accepts `style=PlotStyle(...)` for reusable appearance.
Axes, height, and labels are keyword-only settings on the individual plot.
Omitted settings preserve existing defaults. These options change presentation,
not queries or aggregation. Import the public API with `import duckndash as dnd`.

```python
shared_style = dnd.PlotStyle(
    palette=("#2563eb", "#f97316"),
    line=dnd.LineStyle(width=2),
    marker=dnd.MarkerStyle(show=True, size=5),
    legend="top",
    series=(
        dnd.SeriesStyle(group={"channel": "Direct"}, colour="#2563eb"),
    ),
)
trend = dnd.TimeSeriesPlot(
    "Revenue trend", x="date", y="revenue", group_by="channel",
    style=shared_style,
    y_axis=dnd.AxisStyle(label="Revenue", bounds=(0, 100_000)),
    height=450, point_labels=True,
)
```

`PlotStyle` contains only `palette`, `series`, `line`, `marker`, and `legend`.
Reuse it across plots with different axes and heights. `legend=None` retains
current defaults, `False` hides it, and `"top"`, `"bottom"`, `"left"`, or
`"right"` shows and positions it. Boolean `True` is not supported.

`LineStyle` supports `colour`, positive `width`, `dash` (for example `"solid"`,
`"dash"`, or `"dot"`), and `shape`: `"linear"`, `"spline"`, `"hv"`, `"vh"`,
`"hvh"`, or `"vhv"`. Shapes change the connection between plotted values, not
underlying calculations. `MarkerStyle` supports `show`, positive `size`, and a named Plotly `symbol`.

Use keyword-only `SeriesStyle` rules for stable colours and targeted overrides:

```python
rolling_style = dnd.PlotStyle(series=(
    dnd.SeriesStyle(
        metric="quotes_rolling", role="metric",
        line=dnd.LineStyle(shape="spline"),
        marker=dnd.MarkerStyle(show=False),
    ),
))
```

Rules match all supplied `metric`, `source`, `group`, and `role` fields. `source`
is useful for raw-column plots; `group` is a partial mapping of column names to
values. No matching fields means all traces. Overrides include `colour`, `line`,
`marker`, and `label`. Later matching rules win. Explicit colour mappings remain
stable when filtering removes other groups; palettes alone follow series order.
Rolling metric lines default to `shape="spline"` with markers hidden. Use
`PlotStyle(marker=MarkerStyle(show=True))` or a matching series rule to enable
markers explicitly. Ordinary metric lines keep
straight connections. This changes interpolation only, preserves gaps and plotted
values, and leaves reference lines straight. Override with
`PlotStyle(line=LineStyle(shape="linear"))` or a matching `SeriesStyle` rule.
Global styles apply to primary traces. Auxiliary traces retain their styling
unless explicitly targeted, with linked reference lines, grouped single-metric one-way bars, and
marginal boxes following primary colours. Average references remain straight
when a primary line uses a spline.

Configure `x_axis`, `y_axis`, and `secondary_y_axis` directly on the plot with
`AxisStyle(label=..., bounds=(low, high), log=True, tick_angle=...)`. Empty labels
hide titles. Log bounds are ordinary positive data values. Secondary settings
require an overlaid secondary y axis; histogram marginal plots retain their
subplot layout and axis settings address the primary axes. `height` is a positive
integer of at least 10 pixels.

## Value labels

All labels are off by default and inherit registered metric formats. Raw-column
and derived histogram values use Plotly defaults. Missing/non-finite values are
omitted. These settings are static author options, not dashboard Controls.

```python
bars = dnd.BarPlot(
    "Revenue", x="product", y="revenue",
    bar_labels="inside_center",
)
stacked = dnd.BarPlot(
    "Revenue breakdown", x="product", y="revenue", group_by="channel",
    stacked=True, bar_labels="inside_top", stack_totals=True,
)
```

`bar_labels` accepts `None`, `"inside_top"`, `"inside_bottom"`,
`"inside_center"`, or `"outside"`. Available on bar, one-way, histogram, and
double-lift plots. Inside labels use horizontal 12 px text and hide when bars
are too short or narrow. For negative bars, top is the value end and bottom is
the baseline end. Outside labels require space beyond the value end.

Stacked bars permit inside segment labels only. `BarPlot(stack_totals=True)`
requires `stacked=True` and adds outside totals, with separate positive and
negative totals. Totals are arithmetic sums even for non-additive metrics and
do not update when traces are hidden through the browser legend.

`point_labels=True` displays values above primary points on XY, time-series,
scatter, line, one-way, double-lift, and ROC plots. It does not enable markers or
label reference/chance lines. Dense point/outside labels can overlap. Outside
labels preserve explicit axis bounds.

## Heatmap colours and cell values

```python
heatmap = dnd.HeatmapPlot(
    "Conversion", x="age", y="channel", z="conversion",
    x_bins=dnd.BinSpec(n=10), y_levels=("Direct", "Broker"),
    heatmap_style=dnd.HeatmapStyle(
        show_scale=True, palette="RdBu", bounds=(0, 1), midpoint=.2,
    ),
    show_values=True,
)
```

`HeatmapStyle` accepts `show_scale`, `palette` (a Plotly name or sequence of
colours), `bounds`, and `midpoint`. Fixed bounds allow comparisons across filters;
midpoint positions the centre colour at that value. A midpoint without a palette
uses `RdBu`. `show_values=True` works independently of `heatmap_style` and
inherits the z metric format.

## Migration from the initial v5.4 forms

The previous forms have been removed without compatibility aliases.

| Previous | Current |
|---|---|
| `PlotStyle(y_axis=..., height=...)` | Plot arguments `y_axis=..., height=...` |
| `legend=LegendStyle(position="top")` | `legend="top"` |
| `legend=LegendStyle(show=False)` | `legend=False` |
| `point_labels=PointLabels()` | `point_labels=True` |
| `stack_totals=StackTotals()` | `stack_totals=True` |
| `bar_labels=BarLabels("inside_top")` | `bar_labels="inside_top"` |
| `SeriesStyle(SeriesSelector(metric="m"), ...)` | `SeriesStyle(metric="m", ...)` |
| `HeatmapStyle(show_values=True)` | Plot argument `show_values=True` |

## More axis and legend examples

Keep data-specific settings on the plot while sharing its appearance:

```python
plot = dnd.TimeSeriesPlot(
    "Conversion by channel", x="date", y="conversion", group_by="channel",
    style=shared_style,
    x_axis=dnd.AxisStyle(label="Reporting date", tick_angle=-45),
    y_axis=dnd.AxisStyle(label="Conversion rate", bounds=(0, 1)),
    height=500,
)
```

Use an empty label to hide an axis title, or positive data bounds for a log axis:

```python
plot = dnd.XYPlot(
    "Revenue by premium", x="premium", y="revenue",
    x_axis=dnd.AxisStyle(label=""),
    y_axis=dnd.AxisStyle(log=True, bounds=(1, 100_000)),
    style=dnd.PlotStyle(legend=False),
)
```

One-way plots have a secondary axis for their line metrics:

```python
plot = dnd.OneWayPlot(
    "Quotes and conversion", x="channel", bar="quotes", y="conversion",
    y_axis=dnd.AxisStyle(label="Quote count"),
    secondary_y_axis=dnd.AxisStyle(label="Conversion", bounds=(0, 1)),
    bar_labels="inside_center",
    point_labels=True,
)
```

## Streamlit themes and stable theme colours

Omit explicit palettes and colours to inherit Streamlit's chart theme. Widths,
line shapes, marker sizes, and labels can be customized independently. For a
stable group colour that still adapts to the theme, reference a palette position:

```python
style = dnd.PlotStyle(
    line=dnd.LineStyle(width=2, shape="spline"),
    series=(
        dnd.SeriesStyle(group={"channel": "Direct"}, colour=dnd.ThemeColour(0)),
        dnd.SeriesStyle(group={"channel": "Broker"}, colour=dnd.ThemeColour(1)),
    ),
)
```

`ThemeColour` uses zero-based, nonnegative integer positions and wraps around
when the index exceeds the palette length. It resolves when building each figure,
so the same style can be reused across themes and filtering cannot change its
assigned palette slot. It is supported in `SeriesStyle.colour`, `LineStyle.colour`,
and `PlotStyle.palette`; for example `palette=(dnd.ThemeColour(2), "#f97316")`.
Explicit CSS colours remain fixed overrides. Outside Streamlit, positions use the
native Plotly fallback palette. Streamlit resolves palette colours in the browser for light/dark mode.
Annotation text inherits the theme foreground; neutral marks use mid-grey and
background bars use 65% opacity for visibility on both backgrounds. Heatmap colour scales remain independently
configurable through `HeatmapStyle`.

## The customise escape hatch

`customise(fig)` still runs exactly once after all typed options and the complete
figure are built. Mutate the figure directly; its return value is ignored. It
can override typed settings or configure advanced Plotly options, including
spline smoothing strength.

```python
def customise_conversion(fig):
    fig.add_hline(y=.25, line_dash="dot", annotation_text="Target: 25%")
    fig.update_layout(hovermode="x unified")

plot = dnd.TimeSeriesPlot(
    "Conversion trend", x="date", y="conversion",
    style=dnd.PlotStyle(line=dnd.LineStyle(width=2)),
    y_axis=dnd.AxisStyle(bounds=(0, 1)),
    customise=customise_conversion,
)
```

## Category ordering and grouping

See [ordering categories, selecting Other, and numeric tails](category-ordering.md)
for metric/group ordering, share thresholds, cumulative coverage, and BinSpec examples.

## One-way line defaults

One-way plots distinguish metrics and groups automatically:

| Configuration | Colours | Dashes and marker symbols | Bars |
|---|---|---|---|
| One metric, no grouping | First palette colour | Solid, circles | Neutral |
| Multiple metrics, no grouping | By metric | Solid, circles | Neutral |
| One metric, grouped | By group | Solid, circles | Match group |
| Multiple metrics, grouped | By group | By metric | Neutral |
| Multiple metrics, grouped, `series_style_by="group"` | By metric | By group | Neutral |

The default is `series_style_by="metric"`. Flip it on the plot when both grouping
and multiple metrics are present:

```python
plot = dnd.OneWayPlot(
    "Actual and predicted", x="product", bar="quotes",
    y=("actual_rate", "logistic_rate", "gbm_rate"), group_by="channel",
    series_style_by="group",
)
```

Without both dimensions, the option retains the applicable single-dimension
behavior. Grouped behavior follows the declared `group_by` even if only one
group remains after filtering. Shared overall bars always start neutral;
bar-only plots retain their previous styling.

Metric slots follow the declared y sequence; group slots follow deterministic
group order with missing values last. For grouped multi-metric plots, the paired dash/symbol sequence is:
`solid/circle`, `dash/square`, `dot/diamond`, `dashdot/cross`,
`longdash/triangle-up`, `longdashdot/x`, cycling after six slots. Colours use the
active theme or supplied palette. Filtering may shift automatic group slots;
explicit series mappings can fix identities when needed.

Symbols do not enable markers: rolling metrics still default to spline lines
with markers hidden. Global and per-series styles override the automatic
choices, and `customise` runs last. For example:

```python
style = dnd.PlotStyle(series=(
    dnd.SeriesStyle(metric="actual_rate", line=dnd.LineStyle(dash="solid"),
                    marker=dnd.MarkerStyle(symbol="star", show=True)),
))
```

Neutral bars are not recoloured by line overrides. To colour them explicitly,
use `SeriesStyle(role="exposure", colour=...)`. Grouped single-metric plots keep
their linked line/bar colours. The new automatic encoding is specific to
`OneWayPlot`; defaults for other line-producing plots are unchanged.

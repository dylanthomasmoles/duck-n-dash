# Ordering categories, selecting Other, and numeric tails

```python
import duckndash as dnd
```

Examples assume the referenced metrics are registered and source columns exist.
Selection determines which categories remain separate. Ordering controls their
positions afterwards. Changing the ordering does not change category membership.

## Ordering bar and one-way plots

Both plot types accept `order_by=None` and `ascending=True`. `order_by` must name
a metric supplied to that plot (`BarPlot.y`, or `OneWayPlot.bar`/`y`).

```python
bars = dnd.BarPlot(
    "Revenue by product", x="product", y="revenue",
    order_by="revenue", ascending=False,
)
```

With no explicit ordering, supplied levels retain their order. Otherwise,
strings use alphabetical order, unbinned numbers use numeric order, and bins use
interval order. `ascending` only affects explicit value-based ordering, not
supplied levels or natural ordering. This replaces the old default of descending
bar-value display order. Category selection still retains the top categories
before arranging them naturally.

One-way plots additionally accept `order_using="value"` (default) or `"bar"`:

```python
oneway = dnd.OneWayPlot(
    "Quotes and conversion", x="product", bar="quotes", y="conversion",
    group_by="channel", order_using="bar", ascending=False,
)
```

Bar ordering sums displayed bar values across groups per x category. Shared
pooled bars count once. Authors must choose a metric suitable for summing.
Ordering explicitly by the bar metric has the same behavior.

To order by a line metric, use a particular group's plotted values:

```python
oneway = dnd.OneWayPlot(
    "Conversion by channel", x="product", bar="quotes", y="conversion",
    group_by="channel", order_by="conversion",
    order_by_group={"channel": "Direct"}, ascending=False,
)
```

Omit `order_by_group` to use the first group in deterministic group order (missing
group values last). An explicit mapping must specify all grouping columns and
select an available group. It is valid only for grouped line-metric ordering.
Categories absent from that group, or with null/non-finite values, sort last in
either direction. Ties retain natural factor/bin order. Synthetic Other stays
last regardless of value. A real category named Other remains distinct.

An explicit `order_by` takes precedence over `order_using="bar"` and emits a
`UserWarning` for the conflicting settings. Metric names have no reserved words.
Plot `data()`, figures, and plot-derived tables use the same ordering. Prepared
frames should already supply natural category/bin order; `figure_from_data()`
can then apply requested metric ordering without queries. Shared-bar ordering
requires the existing pooled `bar_frame` input.

## Choosing which categories become Other

Use direct plot arguments, independently of ordering:

```python
bars = dnd.BarPlot(
    "Revenue", x="product", y="revenue",
    category_weight="quotes", min_category_share=0.01,
    max_categories=None,
)
```

This retains categories contributing at least 1% of total quotes. Alternatively:

```python
oneway = dnd.OneWayPlot(
    "Quotes and conversion", x="product", bar="quotes", y="conversion",
    category_weight="quotes", category_coverage=0.95,
    max_categories=20,
)
```

Coverage retains the largest categories until at least 95% is covered, including
the category crossing the threshold. The optional cap is applied afterwards and
may prevent reaching that coverage. Membership uses the active filtered
population across all groups and updates when filters change.

- `category_weight` can be any registered metric, including an unplotted metric.
- Without a weight, share/coverage selection uses row counts.
- Without share/coverage settings, top-N selection retains the existing bar-metric
  ranking unless a different `category_weight` is supplied.
- Shares are fractions in `(0, 1]`. Threshold and coverage are mutually exclusive.
- Share weights must be finite and nonnegative. Zero total weight retains no
  individual categories; remaining rows form Other.
- `max_categories=20` is the default; `None` removes the cap.
- Explicit `levels` bypass automatic selection and cannot be combined with the
  new weight/share arguments. The same applies to numeric `bins`.

Other is computed from original rows, so rates and averages are reaggregated
correctly. Existing categorical visibility settings remain: `show_other` on
BarPlot and `display_others` on OneWayPlot. They do not hide numeric tails.

## Explicit quantiles and separate tails

```python
bins = dnd.BinSpec(
    mode="equal_width", n=10,
    lower_quantile=0.01, upper_quantile=0.99,
    show_tails=True,
)
```

Equal-width mode splits the selected quantile range into `n` equal-width interior
intervals. Quantile mode splits it into `n` quantile intervals. Duplicate
boundaries collapse. Defaults select the central 98%; asymmetric bounds are
supported, for example `lower_quantile=0, upper_quantile=.95`.

`show_tails=True` retains separate low/high buckets; `False` excludes outside
observations. Missing values remain distinct. Quantile endpoints 0 and 1 use the
finite minimum and maximum. Bin-bound calculation retains the existing stable
population behavior; ordinary source bin edges do not change on every filter.

```python
explicit = dnd.BinSpec(
    mode="explicit", edges=(100, 200, 500),
    labels=("Small", "Medium"), show_tails=True,
)
```

This adds `Under 100` and `Above 500` where observations exist. Interior intervals
are left-closed/right-open; the final interval includes its upper endpoint.
Explicit labels apply only to supplied intervals; tail labels are generated.
Infinite explicit edges suppress the corresponding outside tail. Non-default
quantile settings are invalid with explicit edges.

The same classification is used for bar/one-way plots, histograms, and heatmap
factors. Histograms use finite observed extents to draw open-ended tails; a
collapsed point bucket uses a width-1 drawing interval but matches its exact
value. Non-finite source observations remain excluded from histograms.

## Numeric bands as grouping columns

The same interval boundaries and custom labels apply to a column-bound
`BinSpec` in `Dataset.columns` or `group_by`. Low and high tails remain
additional intervals, and the final interior interval includes its upper
endpoint. Duplicate quantile edges collapse and a constant source has a point
interval. Numeric interval order, including custom labels, is preserved in
band legends and named filter options.

Grouping assigns each source observation a band. Finite observations outside
the edges receive a tail label when `show_tails=True` and a null band when
`show_tails=False`. Null, NaN and infinite observations receive a null band.
This keeps the underlying population and totals intact. The existing
axis-binning arguments continue to exclude out-of-range values when tails
are disabled. Source-stable edges are independent of the dashboard filter
selection. A band based on a post-filter numeric column instead uses that
stage's shared population. Time-series reference segments retain the primary
population's post-filter calculations and band assignments.

Use exact integer or Decimal edges for comparisons against exact numeric
source columns, including decimals immediately next to an interval boundary
and integers beyond DOUBLE's exact range. Decimal quantiles and wide BIGINT
and UBIGINT edges retain their precision. Floating-point bounds use floating
comparisons.

See [named and inline band examples](authoring.md#group-by-numeric-bands).

## Migration

`inner_fraction` has been removed without an alias. Replace:

```python
# Old: dnd.BinSpec(n=10, inner_fraction=.98)
bins = dnd.BinSpec(n=10, lower_quantile=.01, upper_quantile=.99)
```

For full-range quantiles use `lower_quantile=0, upper_quantile=1`. Explicit
histograms previously excluding out-of-range values should set `show_tails=False`.
Finite explicit factor bins no longer merge out-of-range observations into
Outside bins. To retain descending bar-value ordering, supply `order_by` and
`ascending=False`, or use `order_using="bar"` on a one-way plot.

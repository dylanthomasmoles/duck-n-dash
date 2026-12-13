# DuckNDash outstanding release feedback

This log tracks requests still open after release build `0143567`.
See the [project handoff](HANDOFF.md) for shipped changes and verification.
Plotly customization and other author workarounds do not close requests.

## Open feature requests

| Request | Status | Proposed direction |
| --- | --- | --- |
| Add a translucent background behind reference-line values. | Open. Dotted lines and theme-aware text shipped. The reference value still has no background. | Prototype a padded, theme-aware Plotly annotation tied to the reference trace's visibility. Check legend click and isolate, zoom and reset, and dashboard and report rendering. A text halo is a simpler interim improvement if a true backdrop needs disproportionate renderer work. |
| Use one interactive legend for small multiples. | Desired for small multiples. PlotGroup already shares legend styling across its independent charts. | Consider an opt-in small-multiples layout that renders compatible panels as subplots of one Plotly figure. Match series by group identity and preserve consistent colors. Keep the existing PlotGroup layout for general arrangements. |
| Show different reference averages between annotated dates. | Clarified feature request. The annotations are visible and mark periods users want to compare. | Add opt-in segmented references. Define how the first and last segments, boundary dates, and annotated dates within an aggregate bucket behave. Keep mean-of-period values and ratios of totals distinct and reuse compatible period data where possible. |
| Make bar value-label orientation consistent. | New feedback. Plotly may rotate some labels and leave others horizontal in grouped bars of equal width. | Provide a built-in chart-wide orientation setting with auto, horizontal, and vertical choices. Leave the existing automatic behavior available. Keep the readability threshold and test equal-width bars with varying values and label lengths. |

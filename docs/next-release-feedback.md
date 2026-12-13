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

## New dashboard requests

| Request | Classification and current behavior | Proposed direction |
| --- | --- | --- |
| Show stored filter values such as 7 and 10 as £7k and £10k. | New built-in option. Filter options currently use their raw values as labels, apart from the Boolean widget's fixed formatter. | Add a `format_func` for selectbox and multiselect filters. Use it for labels while preserving raw values in predicates, defaults, resets, and cache identity. Decide whether the same formatter should apply to report filter summaries. |
| Place a Streamlit dropdown or other widget beside a particular display in the dashboard layout. | New layout capability. Dashboard layouts accept DuckNDash displays and layout elements, and Controls render in their own settings area. | Start with author-positioned Controls that resolve before planning dependent displays and retain stable widget keys. Clarify whether arbitrary Streamlit objects are needed beyond that and whether “report” means the live dashboard or offline export. Export can record the selected value and prepared output. Interactive widgets in the exported HTML would require separate support. |
| Show a spinner during loading and refresh. | New dashboard feedback. Report generation already shows a spinner. Dashboard loading and data refresh have no equivalent. | Show a single status indicator while loading or refreshing dashboard data. Verify that it appears during slow queries, clears on completion or failure, and avoids flashing during ordinary cached reruns. |

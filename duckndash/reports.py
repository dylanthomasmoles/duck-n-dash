"""Offline report snapshots and self-contained HTML; no Streamlit dependency."""
from dataclasses import dataclass
from datetime import datetime
from html import escape
import json
import re


@dataclass(frozen=True)
class ReportSection:
    title: str
    kind: str
    content: object
    group: str | None = None


@dataclass(frozen=True)
class ReportSnapshot:
    title: str
    generated_at: datetime
    filters: tuple[str, ...]
    settings: tuple[tuple[str, object], ...]
    sections: tuple[ReportSection, ...]
    theme: object = None


def formatted(value, metric=None):
    if value is None:
        return '—'
    if metric and metric.format:
        try:
            return format(value, metric.format)
        except (ValueError, TypeError):
            pass
    return str(value)


def table_section(title, frame, metrics, group=None):
    headers = tuple(metrics[c].label if c in metrics else c.replace('_', ' ').title() for c in frame.columns)
    rows = tuple(tuple(formatted(v, metrics.get(c)) for c, v in zip(frame.columns, row)) for row in frame.iter_rows())
    return ReportSection(title, 'table', (headers, rows), group)


def display_sections(display, engine, filters=()):
    """Built-in adapters. Custom displays override BaseDisplay.report_sections()."""
    from dataclasses import replace
    from .plots.base import BasePlot
    from .displays import BootstrapDisplay, DataTable, ScenarioTable, KPICard
    title = display.title or display.name
    if isinstance(display, BasePlot):
        return (ReportSection(title, 'chart', display.figure(engine, filters).to_json()),)
    if isinstance(display, KPICard):
        metric = engine.metrics[display.metric]
        return (ReportSection(display.title or metric.label, 'kpi', formatted(display.data(engine, filters)[display.metric][0], metric)),)
    if isinstance(display, DataTable):
        return (table_section(title, display.data(engine, filters), engine.metrics),)
    if isinstance(display, ScenarioTable):
        import polars as pl
        frame = display.data(engine, filters)
        sections = []
        for name in display.metrics:
            metric = engine.metrics[name]
            registry = {c: replace(metric, alias=c.replace('_', ' ').title()) for c in ('scenario_value', 'base_value', 'absolute_difference')}
            registry['relative_difference'] = replace(metric, alias='Relative difference', format='.1%')
            sections.append(table_section(f'{title} — {metric.label}', frame.filter(pl.col('metric') == name).with_columns(pl.lit(metric.label).alias('metric')), registry))
        return tuple(sections)
    if isinstance(display, BootstrapDisplay):
        from .engine import DuckDBEngine, quote
        from .models import Metric
        frame = display.data(engine, filters)
        metrics = []
        for name, dtype in frame.schema.items():
            if dtype.is_numeric():
                original = engine.metrics.get(name) if name in display.spec.metrics else None
                metrics.append(Metric(name, f'AVG({quote(name)})', alias=original.alias if original else None,
                                      format=('.1%' if display.relative else original.format) if original else None))
        with DuckDBEngine.from_frame(frame, metrics) as nested_engine:
            nested = replace(display.display, title=title)
            return nested.report_sections(nested_engine)
    raise TypeError(f'Display {display.name!r} does not support report export. Implement report_sections().')


def snapshot(title, layout, selected, engine, filters=(), settings=None, filter_labels=None, *,
             theme=None, view_results=None):
    from dataclasses import replace
    from .ui import Markdown, PlotGroup, _layout_items
    from .theme import report_theme
    sections = []
    with report_theme(theme):
        for item in layout:
            group = item.title or item.name if isinstance(item, PlotGroup) else None
            for display in _layout_items(item):
                if isinstance(display, Markdown):
                    sections.append(ReportSection('', 'text', display.text))
                    continue
                if display.name not in selected:
                    continue
                if getattr(display, '_data_view', None) is not None and view_results is not None:
                    results = display.report_sections(view_results)
                else:
                    effective = filters if display.supports_scopes else tuple(p for p in filters if p.scope is None)
                    results = display.report_sections(engine, effective)
                sections.extend(replace(s, group=group) for s in results)
    if not any(section.kind != 'text' for section in sections):
        raise ValueError('Select at least one display to export.')
    labels = filter_labels or {}
    descriptions = tuple(f'{labels.get((p.column, p.scope), p.column)}' + (f' [{p.scope}]' if p.scope else '') +
                         f': {p.operator} {p.value}' for p in filters if p.value is not None)
    return ReportSnapshot(title, datetime.now().astimezone(), descriptions, tuple((settings or {}).items()), tuple(sections), theme)


def to_html(report):
    from plotly.offline import get_plotlyjs
    e = lambda value: escape(str(value), quote=True)
    from .theme import ReportTheme
    theme = report.theme or ReportTheme()
    body, charts = [], []
    previous_group = None
    for index, section in enumerate(report.sections):
        if section.group != previous_group and section.group:
            body.append(f'<h2>{e(section.group)}</h2>')
        previous_group = section.group
        content = ''
        if section.kind == 'chart':
            # JSON is kept in inert script elements; escape HTML parser delimiters.
            payload = json.dumps(json.loads(section.content)).replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
            content = f'<div class="chart" id="chart-{index}"></div><img class="print-chart" id="print-{index}" alt="{e(section.title)}"><script type="application/json" id="data-{index}">{payload}</script>'
            charts.append(index)
        elif section.kind == 'table':
            headers, rows = section.content
            content = '<div class="table-wrap"><table><thead><tr>' + ''.join(f'<th>{e(h)}</th>' for h in headers) + '</tr></thead><tbody>'
            content += ''.join('<tr>' + ''.join(f'<td>{e(v)}</td>' for v in row) + '</tr>' for row in rows)
            content += '</tbody></table></div>'
            if not rows:
                content += '<p>No data.</p>'
        elif section.kind == 'kpi':
            content = f'<p class="kpi">{e(section.content)}</p>'
        elif section.kind == 'text':
            body.append(f'<p style="white-space: pre-wrap">{e(section.content)}</p>')
            continue
        else:
            raise ValueError(f'Unknown report section kind: {section.kind}')
        body.append(f'<section class="{e(section.kind)}-section"><h3>{e(section.title)}</h3>{content}</section>')
    metadata = '<p>Filters: ' + e('; '.join(report.filters) or 'All data') + '</p>'
    metadata += '<p>Analysis settings: ' + e('; '.join(f'{k}: {v}' for k, v in report.settings) or 'Defaults') + '</p>'
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(report.title)}</title><style>
body{{font:14px system-ui,sans-serif;color:{e(theme.text)};background:{e(theme.background)};font-family:{e(theme.font)};margin:32px auto;padding:0 24px;max-width:1200px}}
h1,h2,h3{{break-after:avoid}}h2{{border-bottom:1px solid {e(theme.border)};padding-bottom:8px}}section{{margin:24px 0}}.chart{{height:550px}}.kpi{{font-size:32px}}.print-chart{{display:none}}table{{border-collapse:collapse;width:100%;font-size:12px}}th,td{{border:1px solid {e(theme.border)};padding:6px;text-align:left;overflow-wrap:anywhere}}thead{{background:{e(theme.secondary_background)}}}.table-wrap{{overflow-x:auto}}button{{padding:10px;cursor:pointer;color:{e(theme.text)};background:{e(theme.secondary_background)};border:1px solid {e(theme.primary)}}}
@page{{size:A4 landscape;margin:12mm}}@media print{{*{{print-color-adjust:exact;-webkit-print-color-adjust:exact}}body{{margin:0;padding:0;max-width:none;font-size:10pt}}button,.instructions,.modebar{{display:none!important}}section.chart-section,section.kpi-section{{break-inside:avoid}}.chart{{display:none}}.print-chart{{display:block;width:100%;max-height:145mm;object-fit:contain}}table{{table-layout:fixed;font-size:8pt}}thead{{display:table-header-group}}tr{{break-inside:avoid}}.table-wrap{{overflow:visible}}}}
</style></head><body><button id="print" disabled>Print / Save as PDF</button><p class="instructions">This report contains the selected displays and complete output tables. To create a PDF, use the print button and select Save as PDF, A4 landscape, and enable background graphics to retain the report theme.</p>
<h1>{e(report.title)}</h1><p>Generated {e(report.generated_at.isoformat(timespec='seconds'))}</p>{metadata}{''.join(body)}
<script>{get_plotlyjs()}</script><script>
const ids={json.dumps(charts)};
Promise.all(ids.map(i=>{{const f=JSON.parse(document.getElementById('data-'+i).textContent);const {{width,height,...layout}}=f.layout;return Plotly.newPlot('chart-'+i,f.data,{{...layout,autosize:true}},{{responsive:true}}).then(g=>Plotly.toImage(g,{{format:'svg',width:1100,height:550}})).then(src=>{{const img=document.getElementById('print-'+i);img.src=src;return img.decode();}});}})).then(()=>{{document.getElementById('print').disabled=false;}}).catch(()=>{{document.getElementById('print').textContent='Chart rendering failed — reopen report';}});
document.getElementById('print').onclick=()=>window.print();

</script></body></html>'''


def filename(title):
    return (re.sub(r'[^a-zA-Z0-9_-]+', '-', title).strip('-') or 'report') + '-report.html'


def state_signature(value):
    """Stable across dashboard factories recreating dataclasses and callbacks."""
    from dataclasses import fields, is_dataclass
    from hashlib import sha256
    def normalize(item):
        if is_dataclass(item) and not isinstance(item, type):
            return (type(item).__module__, type(item).__qualname__,
                    tuple((f.name, normalize(getattr(item, f.name))) for f in fields(item)))
        if isinstance(item, dict):
            return tuple((normalize(k), normalize(v)) for k, v in item.items())
        if isinstance(item, (tuple, list)):
            return tuple(normalize(v) for v in item)
        if callable(item) and hasattr(item, '__code__'):
            import marshal
            return (marshal.dumps(item.__code__), normalize(item.__defaults__),
                    tuple(normalize(c.cell_contents) for c in (item.__closure__ or ())))
        return repr(item)
    return sha256(repr(normalize(value)).encode()).hexdigest()

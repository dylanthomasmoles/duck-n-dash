from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.models import ns_iso, time_bound_ns
from duckndash.reports import snapshot, to_html
from duckndash.theme import ReportTheme, report_theme
from test_observed_periods import scans


METRICS = (d.Metric('quotes', 'SUM(q)'), d.Metric('sales', 'SUM(s)', scope='selected'),
           d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'))
PERIODS = {date(2026, 1, 10): 'Later', date(2026, 1, 3): 'Launch'}


class ChartFollowupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'data.parquet'
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in (1, 2, 3, 4, 10, 11)],
            'channel': ['B', 'A', 'B', 'B', 'A', 'B'],
            'q': [5, 10, 2, 8, 10, 10],
            's': [1, 3, 2, 0, 2, 4],
        }).write_parquet(self.path)
        self.dataset = d.Dataset(str(self.path))

    def test_badge_is_native_figure_state_with_shared_legend_visibility(self):
        view = d.TimeSeriesPlot('Trend', 'day', 'conversion', average_lines='mean',
                                start=date(2026, 1, 11), end=date(2026, 1, 12))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for theme in (ReportTheme(), ReportTheme(base='dark', background='#101318', text='#fff')):
                with self.subTest(theme=theme.base), report_theme(theme):
                    figure = view.figure(engine)
                    reference = figure.data[-1]
                    badge = figure.layout.shapes[-1]
                    self.assertEqual(figure.layout.legend.groupclick, 'togglegroup')
                    self.assertEqual(badge.legendgroup, reference.legendgroup)
                    self.assertEqual(badge.legendgroup, figure.data[0].legendgroup)
                    self.assertEqual((badge.label.xanchor, badge.label.yanchor), ('left', 'bottom'))
                    self.assertEqual(badge.line.width, 0)
                    self.assertTrue(badge.label.text)
                    self.assertIn('Q', badge.path)
                    self.assertEqual(badge.xanchor, reference.x[0])
                    self.assertEqual((badge.xsizemode, badge.ysizemode), ('pixel', 'pixel'))
                    self.assertEqual(badge.layer, 'above')
                    self.assertFalse(badge.showlegend)
                    self.assertIsNone(badge.label.font.color)
                    self.assertEqual(badge.fillcolor, 'rgba(255,255,255,0.5)')
            report = snapshot('Offline', (view,), ('Trend',), engine)
            payload = json.loads(report.sections[0].content)
            self.assertEqual(payload['layout']['shapes'][-1]['type'], 'path')
            self.assertIn("format:'svg'", to_html(report))

    def test_reference_traces_do_not_change_primary_legend_visibility(self):
        cases = (({}, False),
                 ({'group_by': 'channel'}, None),
                 ({'style': d.PlotStyle(legend=d.LegendStyle('top'))}, True),
                 ({'group_by': 'channel', 'style': d.PlotStyle(legend=d.LegendStyle(False))}, False))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for options, expected in cases:
                with self.subTest(options=options):
                    plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', **options)
                    plain = plot.figure(engine)
                    plot.average_lines = 'mean'
                    labelled = plot.figure(engine)
                    self.assertIs(plain.layout.showlegend, expected)
                    self.assertIs(labelled.layout.showlegend, expected)
                    self.assertEqual([t.showlegend for t in plain.data],
                                     [t.showlegend for t in labelled.data if t.meta['role'] != 'reference'])
                    self.assertTrue(all(t.showlegend is False for t in labelled.data
                                        if t.meta['role'] == 'reference'))

    def test_reference_labels_and_cards_follow_left_endpoints(self):
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for options, starts in (
                ({}, ('2026-01-01',)),
                ({'reference_periods': PERIODS}, ('2026-01-01', '2026-01-03', '2026-01-10')),
                ({'start': date(2026, 1, 2), 'end': date(2026, 1, 4)}, ('2026-01-02',)),
            ):
                with self.subTest(options=options):
                    plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', average_lines=True, **options)
                    figure = plot.figure(engine)
                    refs = [trace for trace in figure.data if trace.meta['role'] == 'reference']
                    self.assertEqual(tuple(str(trace.x[0])[:10] for trace in refs), starts)
                    for reference, badge in zip(refs, figure.layout.shapes, strict=True):
                        self.assertTrue(badge.label.text)
                        self.assertEqual((badge.label.xanchor, badge.label.yanchor), ('left', 'bottom'))
                        self.assertEqual((badge.xanchor, badge.yanchor), (reference.x[0], reference.y[0]))

    def test_reference_card_directions_use_the_whole_visible_range(self):
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in range(1, 31)]
                   + [date(2026, 1, day) for day in (30, 27, 29, 1)],
            'channel': ['A'] * 30 + ['B', 'C', 'C', 'D'],
            'q': [10] * 30 + [1234567, 100, 200, 2000],
        }).write_parquet(self.path)
        metrics = (d.Metric('quotes', 'SUM(q)', format=',.0f'),)
        plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', group_by='channel', average_lines='mean')
        full = {'A': (1, True), 'B': (30, False), 'C': (27, True), 'D': (1, True)}
        values = {'A': 10, 'B': 1234567, 'C': 150, 'D': 2000}

        with d.DuckDBEngine(self.dataset, metrics) as engine:
            seen = []
            with scans(seen):
                baseline = plot.figure(engine)
            self.assertEqual(sum(source for source, _ in seen), 1)
            base_references = {t.meta['group']['channel']: t for t in baseline.data if t.meta['role'] == 'reference'}
            seen.clear()
            with scans(seen):
                for options, expected in (
                    ({}, full),
                    ({'end': date(2026, 1, 30)}, full),
                    ({'end': datetime(2026, 1, 30)}, full),
                    ({'end': datetime(2026, 1, 30, 12)}, full),
                    ({'start': date(2026, 1, 29)}, {'A': (29, True), 'B': (30, False), 'C': (29, True)}),
                    ({'start': date(2026, 1, 29), 'end': date(2026, 1, 30)},
                     {'A': (29, True), 'B': (30, True), 'C': (29, True)}),
                    ({'start': date(2026, 1, 29), 'end': datetime(2026, 1, 30)},
                     {'A': (29, True), 'B': (30, False), 'C': (29, True)}),
                    ({'start': date(2026, 1, 24), 'end': date(2026, 1, 28)},
                     {'A': (24, True), 'C': (27, True)}),
                    ({'start': date(2026, 1, 30), 'end': date(2026, 2, 5)},
                     {'A': (30, True), 'B': (30, True)}),
                    ({'end': datetime(2026, 1, 1)}, {'A': (1, False), 'D': (1, False)}),
                ):
                    with self.subTest(options=options):
                        chart = replace(plot, **options).figure(engine)
                        plain = replace(plot, average_lines=False, **options).figure(engine)
                        self.assertEqual(tuple(t for t in chart.data if t.meta['role'] == 'metric'), plain.data)
                        self.assertEqual(chart.layout.xaxis.range, plain.layout.xaxis.range)
                        self.assertEqual(chart.layout.xaxis.autorange, plain.layout.xaxis.autorange)
                        self.assertEqual(chart.layout.margin, plain.layout.margin)
                        refs = [t for t in chart.data if t.meta['role'] == 'reference']
                        self.assertEqual({t.meta['group']['channel'] for t in refs}, set(expected))
                        for trace, shape in zip(refs, chart.layout.shapes, strict=True):
                            channel = trace.meta['group']['channel']
                            day, right = expected[channel]
                            self.assertEqual(str(shape.xanchor)[:10], f'2026-01-{day:02}')
                            self.assertEqual(shape.xanchor, trace.x[0])
                            end = base_references[channel].x[-1]
                            if options:
                                end_ns = time_bound_ns(end)
                                if options.get('end') is not None:
                                    end_ns = min(end_ns, time_bound_ns(options['end'], upper=True))
                                end = ns_iso(end_ns)
                            self.assertEqual(trace.x[-1], end)
                            self.assertEqual(shape.yanchor, values[channel])
                            self.assertEqual(set(trace.y), {values[channel]})
                            self.assertEqual(shape.legendgroup, trace.legendgroup)
                            self.assertEqual(shape.label.text, format(values[channel], ',.0f'))
                            self.assertTrue(shape.path.startswith('M 4,-2' if right else 'M -'))
                segmented = replace(plot, reference_periods={date(2026, 1, 25): 'Late'}).figure(engine)
                refs = [t for t in segmented.data if t.meta['role'] == 'reference']
                for trace, shape in zip(refs, segmented.layout.shapes, strict=True):
                    self.assertEqual(shape.xanchor, trace.x[0])
                    right = trace.meta['group']['channel'] != 'B'
                    self.assertTrue(shape.path.startswith('M 4,-2' if right else 'M -'))
                    self.assertEqual(set(trace.y), {values[trace.meta['group']['channel']]})
            self.assertEqual(sum(source for source, _ in seen), 0)
            self.assertEqual(baseline.data, plot.figure(engine).data)

    def test_reference_period_cards_agree_regardless_of_label_length(self):
        facts = pl.DataFrame({
            'day': [date(2026, 1, day) for day in range(1, 31)] * 2,
            'channel': ['A'] * 30 + ['B'] * 30,
            'q': [1234567] * 30 + [100] * 30,
        })
        events = {date(2026, 1, day): f'Period {day}' for day in (17, 22, 29)}
        calls = []

        def customise(figure):
            calls.append(tuple(shape.name for shape in figure.layout.shapes))
            figure.add_shape(name='Custom', type='line', x0=date(2026, 1, 1), x1=date(2026, 1, 1),
                             y0=0, y1=1, yref='paper')

        metrics = (d.Metric('quotes', 'SUM(q)', format=',.0f'),)
        plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', group_by='channel', average_lines=True,
                                reference_periods=events, annotations=events, customise=customise)
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            chart = plot.figure(engine)
            references = [trace for trace in chart.data if trace.meta['role'] == 'reference']
            cards = [shape for shape in chart.layout.shapes if shape.name == 'Reference value']
            self.assertEqual(calls, [('Reference value',) * 8 + (None,) * 3])
            self.assertEqual(chart.layout.shapes[-1].name, 'Custom')
            for trace, card in zip(references, cards, strict=True):
                period = trace.meta['reference_period']
                right = period != 'Period 29'
                self.assertEqual(card.xanchor, trace.x[0])
                self.assertEqual(card.yanchor, trace.y[0])
                self.assertEqual(card.legendgroup, trace.legendgroup)
                self.assertTrue(card.path.startswith('M 4,-2' if right else 'M -'))
            # The same shape ordering and geometry is used for report export.
            report = snapshot('Offline', (plot,), (plot.name,), engine)
            exported = json.loads(report.sections[0].content)
            self.assertEqual(exported['layout']['shapes'],
                             json.loads(chart.to_json())['layout']['shapes'])
            self.assertEqual(len(calls), 2)

    def test_reference_direction_ignores_fixed_figure_width(self):
        from duckndash.plots import aggregate
        facts = pl.DataFrame({'day': [date(2026, 1, day) for day in range(1, 31)],
                              'q': [1234567] * 30})
        plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', average_lines=True,
                                reference_periods={date(2026, 1, 22): 'Late'})
        original = aggregate._xy_figure_from_data

        def with_width(*args, **kwargs):
            figure = original(*args, **kwargs)
            figure.layout.width = width
            return figure

        with d.DuckDBEngine.from_frame(facts, (d.Metric('quotes', 'SUM(q)', format=',.0f'),)) as engine:
            for width, day, right in ((250, 22, True), (600, 22, True),
                                      (110, 22, True), (1200, 29, False)):
                with self.subTest(width=width, day=day), patch.object(aggregate, '_xy_figure_from_data', side_effect=with_width):
                    chart = replace(plot, reference_periods={date(2026, 1, day): 'Late'}).figure(engine)
                    self.assertTrue(chart.layout.shapes[-1].path.startswith('M 4,-2' if right else 'M -'))

    def test_reference_direction_at_exact_ninety_percent_and_just_beyond(self):
        from datetime import timedelta
        origin = datetime(2026, 1, 1)
        seconds = (0, 75, 89, 90, 91, 100)
        times = [origin + timedelta(seconds=s) for s in seconds]
        facts = pl.DataFrame({'ts': times, 'channel': list(map(str, seconds)), 'q': seconds})
        plot = d.TimeSeriesPlot('Threshold', 'ts', 'quotes', grain='second', group_by='channel',
                                average_lines=True, start=origin, end=times[-1])
        with d.DuckDBEngine.from_frame(facts, METRICS[:1]) as engine:
            for end, threshold in ((times[-1], 90), (times[-1] - timedelta(microseconds=1), 89)):
                chart = replace(plot, end=end).figure(engine)
                self.assertEqual(len(chart.layout.shapes), 6 if end == times[-1] else 5)
                for card in chart.layout.shapes:
                    self.assertEqual(card.path.startswith('M 4,-2'), card.yanchor <= threshold)

    def test_annotation_expanded_range_and_partial_autorange(self):
        start, last, end = (datetime(2026, 1, day) for day in (1, 10, 11))
        facts = pl.DataFrame({'day': [start, last], 'q': [1, 2]})
        view = d.DataView('Daily', d.QuerySpec(('quotes',), x='day', grain='daily', end=end))
        plot = d.TimeSeriesPlot.from_view('Trend', view, y='quotes', average_lines=True,
                                          reference_periods={last: 'Late'})
        with d.DuckDBEngine.from_frame(facts, METRICS[:1]) as engine:
            for annotations, options, right in (((), {}, False), ({end: 'End'}, {}, True),
                                                ({end: 'End'}, {'start': start}, False),
                                                ({end: 'End'}, {'end': last}, False)):
                chart = replace(plot, annotations=annotations, **options).figure(engine)
                card = [s for s in chart.layout.shapes if s.name == 'Reference value'][-1]
                self.assertEqual(card.path.startswith('M 4,-2'), right)
                self.assertEqual(card.yanchor, 2)
                if annotations and not options:
                    self.assertEqual(chart.layout.xaxis.range[1], ns_iso(time_bound_ns(end)))

    def test_reference_card_direction_uses_extent_across_metrics(self):
        facts = pl.DataFrame({'day': [date(2026, 1, 1), date(2026, 1, 30)],
                              'q': [10, 10], 'late': [None, 1234567]})
        metrics = (d.Metric('quotes', 'SUM(q)'), d.Metric('late', 'SUM(late)', format=',.0f'))
        with d.DuckDBEngine.from_frame(facts, metrics) as engine:
            plot = d.TimeSeriesPlot('Trend', 'day', ('quotes', 'late'), average_lines=True)
            chart = plot.figure(engine)
            references = [t for t in chart.data if t.meta['role'] == 'reference']
            first, last = chart.layout.shapes
            self.assertTrue(first.path.startswith('M 4,-2'))
            self.assertTrue(last.path.startswith('M -'))
            self.assertEqual(last.xanchor, references[-1].x[0])
            self.assertEqual(last.yanchor, 1234567)

    def test_single_coordinate_reference_direction_with_partial_viewport(self):
        day = date(2026, 1, 30)
        with d.DuckDBEngine.from_frame(pl.DataFrame({'day': [day], 'q': [1234567]}),
                                       (d.Metric('quotes', 'SUM(q)', format=',.0f'),)) as engine:
            for options, right in (
                ({}, True),
                ({'start': day}, True),
                ({'end': day}, True),
                ({'end': datetime(2026, 1, 30)}, False),
                ({'start': datetime(2026, 1, 30), 'end': datetime(2026, 1, 30)}, True),
            ):
                with self.subTest(options=options):
                    chart = d.TimeSeriesPlot('Trend', 'day', 'quotes', average_lines=True, **options).figure(engine)
                    trace, shape = chart.data[-1], chart.layout.shapes[0]
                    self.assertEqual(len(trace.x), 1)
                    self.assertEqual(shape.xanchor, trace.x[0])
                    self.assertEqual(shape.yanchor, 1234567)
                    self.assertTrue(shape.path.startswith('M 4,-2' if right else 'M -'))

    def test_reference_edge_dashboard_and_report_share_geometry(self):
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in range(1, 31)] + [date(2026, 1, 30)],
            'channel': ['A'] * 30 + ['B'],
            'q': [10] * 30 + [1234567],
        }).write_parquet(self.path)
        script = f"""
import duckndash as d
from datetime import date
plots = tuple(d.TimeSeriesPlot(name, 'day', 'quotes', group_by='channel', average_lines=True, end=end)
              for name, end in (('Automatic', None), ('Explicit', date(2026, 1, 30))))
d.Dashboard('Reference edges', d.Dataset({str(self.path)!r}),
    (d.Metric('quotes', 'SUM(q)', format=',.0f'),),
    plots=d.PlotGroup('Narrow panels', plots, max_columns=2)).render()
"""
        reports, seen = [], []

        def capture_report(*args, **kwargs):
            report = snapshot(*args, **kwargs)
            reports.append(report)
            return report

        with scans(seen), patch('duckndash.reports.snapshot', side_effect=capture_report):
            app = AppTest.from_string(script).run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.addCleanup(app.session_state['dashboard:Reference edges:engine'][1].close)
            self.assertEqual(sum(source for source, _ in seen), 1)
            charts = [json.loads(chart.proto.spec) for chart in app.get('plotly_chart')]
            self.assertEqual(len(charts), 2)
            for chart in charts:
                badge = next(shape for shape in chart['layout']['shapes'] if shape['label']['text'] == '1,234,567')
                reference = next(trace for trace in chart['data'] if trace['meta']['role'] == 'reference'
                                 and trace['meta']['group']['channel'] == 'B')
                self.assertTrue(badge['path'].startswith('M -'))
                self.assertEqual(badge['xanchor'], reference['x'][0])
                self.assertEqual(badge['legendgroup'], reference['legendgroup'])
            seen.clear()
            app.button(key='Reference edges:generate_report').click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertEqual(sum(source for source, _ in seen), 0)
            for chart, section in zip(charts, reports[-1].sections, strict=True):
                exported = json.loads(section.content)
                # Streamlit palette tokens become concrete colours in reports.
                for live, offline in zip(chart['data'], exported['data'], strict=True):
                    self.assertEqual({k: live.get(k) for k in ('x', 'y', 'meta', 'legendgroup', 'name', 'mode', 'opacity')},
                                     {k: offline.get(k) for k in ('x', 'y', 'meta', 'legendgroup', 'name', 'mode', 'opacity')})
                self.assertEqual(chart['layout']['shapes'], exported['layout']['shapes'])
                self.assertEqual(chart['layout']['xaxis'], exported['layout']['xaxis'])
            self.assertIn('1,234,567', to_html(reports[-1]))

    def test_event_widths_without_and_with_rotation(self):
        text = '<b>New pricing model introduced</b>'
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=600)
            baseline = plot.figure(engine)
            for position in ('top', 'bottom', 'inside top', 'inside bottom'):
                with self.subTest(position=position):
                    event = d.DateAnnotation('2026-01-03', text, position=position)
                    default = replace(plot, annotations=event).figure(engine)
                    wide = replace(plot, annotations=replace(event, max_width=220)).figure(engine)
                    self.assertIn('<br>', default.layout.annotations[0].text)
                    self.assertEqual(wide.layout.annotations[0].text, text)
                    self.assertIsNone(wide.layout.annotations[0].hovertext)
                    if position.startswith('inside'):
                        self.assertEqual(wide.layout.margin, baseline.layout.margin)
                    else:
                        self.assertLess(wide.layout.margin.r, 220)
                        self.assertGreater(wide.layout.margin.r, 100)
                    for vertical in (True, False):
                        tiny = replace(event, vertical=vertical, max_width=1)
                        chart = replace(plot, annotations=tiny).figure(engine)
                        label = chart.layout.annotations[0]
                        self.assertEqual((label.text, label.hovertext), ('…', text))
                        self.assertEqual(chart.layout.margin, baseline.layout.margin)

    def test_vertical_width_controls_line_length_in_every_position(self):
        phrase = 'New pricing model introduced'
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=600)
            base = plot.figure(engine).layout.margin
            for model, at in ((d.DateAnnotation, '2026-01-03'), (d.DatetimeAnnotation, '2026-01-03T12:00:00')):
                for position in ('top', 'bottom', 'inside top', 'inside bottom'):
                    with self.subTest(model=model, position=position):
                        event = model(at, phrase, position=position, vertical=True)
                        def render(limit):
                            return replace(plot, annotations=replace(event, max_width=limit)).figure(engine)

                        default = render(None)
                        self.assertEqual(default, replace(plot, annotations=event).figure(engine))
                        expected = ('New p<br>ricin<br>g<br>model<br>intro<br>duced' if position == 'top'
                                    else 'New pricing<br>model<br>introduced')
                        self.assertEqual(default.layout.annotations[0].text, expected)
                        short = render(53).layout.annotations[0]
                        self.assertEqual(short.textangle, -90)
                        self.assertIn('<br>', short.text)
                        wide = render(220)
                        label = wide.layout.annotations[0]
                        self.assertEqual((label.text, label.textangle, label.hovertext), (phrase, -90, None))
                        self.assertEqual(wide.layout.margin.r, base.r)
                        self.assertEqual(wide, render(10000))
                        if position.startswith('inside'):
                            self.assertEqual(wide.layout.margin, base)
                        else:
                            side = 't' if position == 'top' else 'b'
                            self.assertEqual(wide.layout.margin[side] - base[side], 216)

    def test_vertical_merged_limits_manual_breaks_and_markup(self):
        event = d.DateAnnotation('2026-01-03', '<b>Pricing &amp; launch</b><br>Live',
                                 vertical=True, position='inside bottom', max_width=220)
        other = d.DatetimeAnnotation('2026-01-03T00:00:00', 'Next', vertical=True, position='inside bottom')
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=600, annotations=(event, other))
            full = plot.figure(engine)
            self.assertEqual(len(full.layout.shapes), 1)
            self.assertEqual(full.layout.annotations[0].text, event.text + '<br>Next')
            for limit in (38, 53):
                merged = replace(plot, annotations=(event, replace(other, max_width=limit))).figure(engine)
                label, = merged.layout.annotations
                self.assertEqual(label.textangle, -90)
                self.assertEqual(label.hovertext, event.text + '<br>Next')
                self.assertIn('…', label.text)
                self.assertIn('&amp;', label.text)
                self.assertEqual(label.text.count('<br>'), 3)

    def test_vertical_outside_allocation_and_inside_remaining_height(self):
        text = 'New pricing model introduced'
        top = d.DateAnnotation('2026-01-02', text, position='top', vertical=True, max_width=10000)
        bottom = replace(top, at=date(2026, 1, 10), position='bottom')
        inside = replace(top, at=date(2026, 1, 4), position='inside bottom')
        ordinary = d.DateAnnotation('2026-01-03', 'One<br>Two')
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for height in (240, 320, 360, 600, 840):
                with self.subTest(height=height):
                    plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=height)
                    base = plot.figure(engine).layout.margin
                    data_height = height - base.t - base.b
                    chart = replace(plot, annotations=(top, bottom)).figure(engine)
                    reverse = replace(plot, annotations=(bottom, top)).figure(engine)
                    self.assertEqual(chart.layout.margin, reverse.layout.margin)
                    self.assertEqual(chart.layout.annotations, reverse.layout.annotations[::-1])
                    self.assertEqual(chart.layout.height, height)
                    self.assertEqual(len(chart.layout.shapes), 2)
                    margin = chart.layout.margin
                    remaining = height - margin.t - margin.b
                    if data_height >= 120:
                        self.assertGreaterEqual(remaining, max(120, data_height / 3))
                        self.assertEqual(margin.t - base.t, margin.b - base.b)
                    else:
                        self.assertLessEqual(margin.t - base.t, .15 * data_height)
                        self.assertLessEqual(margin.b - base.b, .28 * data_height)
                        self.assertEqual(chart.layout.annotations[0].text, '…')
                    for label in chart.layout.annotations:
                        if '…' in label.text:
                            self.assertEqual(label.hovertext, text)
                    with_inside = replace(plot, annotations=(inside, top, bottom)).figure(engine)
                    self.assertEqual(with_inside.layout.margin, margin)
                    self.assertEqual(with_inside.layout.xaxis.range, chart.layout.xaxis.range)
                    self.assertEqual(with_inside.layout.annotations[0].text == text, remaining >= 216)
                    shared = replace(plot, annotations=(top, ordinary, bottom)).figure(engine)
                    default = replace(plot, annotations=ordinary).figure(engine)
                    self.assertEqual(shared.layout.annotations[1], default.layout.annotations[0])
                    self.assertGreaterEqual(shared.layout.margin.t, default.layout.margin.t)

    def test_vertical_margins_share_spare_height_by_fitted_need(self):
        # Both limits are identical. Different line lengths should receive
        # different shares, with ordinary top text protected first.
        plain = d.DateAnnotation('2026-01-02', 'Launch')
        top = d.DateAnnotation('2026-01-03', 'A' * 40, vertical=True, max_width=500)
        bottom = replace(top, at=date(2026, 1, 4), position='bottom', text='B' * 20)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=600)
            base = plot.figure(engine).layout.margin
            for events in ((plain, top, bottom), (bottom, top, plain)):
                chart = replace(plot, annotations=events).figure(engine)
                margin = chart.layout.margin
                # 448 px data area, 150 protected, 26 for Launch. The extra
                # 272 px split in proportion to needs of 277 and 157 px.
                self.assertEqual((margin.t - base.t, margin.b - base.b), (194, 92))
                self.assertEqual(chart.layout.annotations[1].text, 'A' * 25 + '<br>' + 'A' * 15)

    def test_vertical_annotation_dashboard_standalone_and_export_agree(self):
        script = f"""
import duckndash as d
import streamlit as st
events = tuple(d.DateAnnotation('2026-01-' + day, 'New pricing model introduced',
                                position=position, vertical=True, max_width=220)
               for day, position in zip(('02','03','04','10'), ('top','bottom','inside top','inside bottom')))
plot = d.TimeSeriesPlot('Vertical', 'day', 'quotes', annotations=events, height=600, average_lines=True)
st.session_state['vertical_plot'] = plot
d.Dashboard('Vertical labels', d.Dataset({str(self.path)!r}), (d.Metric('quotes','SUM(q)'),),
            plots=(plot,)).render()
"""
        app = AppTest.from_string(script).run()
        self.assertFalse(app.exception or app.error)
        engine = app.session_state['dashboard:Vertical labels:engine'][1]
        self.addCleanup(engine.close)
        live = json.loads(app.get('plotly_chart')[0].proto.spec)
        plot = app.session_state['vertical_plot']
        seen = []
        with scans(seen):
            standalone = json.loads(plot.figure(engine).to_json())
            report = snapshot('Vertical labels', (plot,), (plot.name,), engine)
        self.assertFalse(seen)
        for figure in (standalone, json.loads(report.sections[0].content)):
            for key in ('annotations', 'margin', 'height', 'xaxis'):
                self.assertEqual(figure['layout'][key], live['layout'][key])
            self.assertEqual([shape.get('path') for shape in figure['layout']['shapes']],
                             [shape.get('path') for shape in live['layout']['shapes']])

    def test_merged_event_width_and_independent_default(self):
        text = 'Pricing &amp; rollout'
        events = (
            d.DateAnnotation('2026-01-02', 'First', position='bottom'),
            d.DatetimeAnnotation('2026-01-02T00:00:00', text, position='bottom', max_width=200),
            d.DateAnnotation('2026-01-02', 'Third', position='bottom', max_width=150),
            d.DateAnnotation('2026-01-03', text, position='bottom'),
            d.DateAnnotation('2026-01-02', 'Separate', position='inside top', max_width=25),
        )
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Events', 'day', 'quotes', annotations=events, height=600)
            chart = plot.figure(engine)
            merged, default, separate = chart.layout.annotations
            self.assertEqual(len(chart.layout.shapes), 2)
            self.assertEqual(merged.text, f'First<br>{text}<br>Third')
            self.assertIn('<br>', separate.text)
            self.assertIn('<br>', default.text)
            self.assertEqual(default.text, replace(plot, annotations=events[3]).figure(engine).layout.annotations[0].text)
            narrow = replace(events[2], max_width=60)
            chart = replace(plot, annotations=(*events[:2], narrow)).figure(engine)
            self.assertIn('<br>Pricing<br>&amp;', chart.layout.annotations[0].text)
            self.assertLessEqual(chart.layout.margin.r, 60)

    def test_event_width_does_not_change_reference_requests_or_report_geometry(self):
        event = d.DateAnnotation('2026-01-03', 'New pricing model introduced', max_width=220)
        plot = d.TimeSeriesPlot('Events', 'day', 'quotes', average_lines=True, reference_periods=(event,))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plain = replace(plot, reference_periods=(replace(event, max_width=None),))
            self.assertEqual(plot.data_requests(), plain.data_requests())
            baseline = plain.figure(engine)
            seen = []
            with scans(seen):
                self.assertEqual(plot.figure(engine), baseline)
                marked = replace(plot, annotations=event)
                live = json.loads(marked.figure(engine).to_json())
                report = snapshot('Events', (marked,), (marked.name,), engine)
                offline = json.loads(report.sections[0].content)
            self.assertEqual(sum(source for source, _ in seen), 0)
            for key in ('annotations', 'shapes', 'margin', 'xaxis'):
                self.assertEqual(live['layout'][key], offline['layout'][key])

    def test_event_gutters_keep_anchors_and_viewport(self):
        end = datetime(2026, 1, 11)
        plot = d.TimeSeriesPlot(
            'Events', 'day', 'quotes', end=end,
            annotations=(d.DateAnnotation(end.date(), '<b>Pricing launch</b><br>New model live'),
                         d.DateAnnotation('2026-01-10', '<i>Vertical &amp; very long event text</i>', position='bottom', vertical=True)),
        )
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            chart = plot.figure(engine)
            right, bottom = chart.layout.annotations
            self.assertEqual(right.x, chart.layout.xaxis.range[1])
            self.assertEqual((right.xanchor, right.yanchor), ('left', 'bottom'))
            self.assertEqual(right.bgcolor, 'rgba(255,255,255,0.5)')
            self.assertIsNone(right.font.color)
            self.assertEqual(right.text, '<b>Pricing<br>launch…</b>')
            self.assertEqual(right.hovertext, '<b>Pricing launch</b><br>New model live')
            self.assertIn('&amp;', bottom.text)
            self.assertIsNone(bottom.hovertext)
            self.assertGreater(chart.layout.margin.r, 36)
            self.assertEqual((bottom.yanchor, bottom.textangle), ('top', -90))
            self.assertGreater(chart.layout.margin.b, 96)

    def test_inside_annotations_use_visible_range_and_zero_extra_margin(self):
        start, end = datetime(2026, 1, 2), datetime(2026, 1, 11)
        events = tuple(
            d.DatetimeAnnotation(at, 'Sales <target but expected > current', position=position, vertical=vertical)
            for at, position in ((start, 'inside top'), (end, 'inside bottom'))
            for vertical in (False, True)
        )
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', start=start, end=end, average_lines='mean')
            baseline = plot.figure(engine)
            plot.annotations = events
            chart = plot.figure(engine)
        self.assertEqual(chart.layout.margin, baseline.layout.margin)
        self.assertEqual(chart.layout.xaxis.range, baseline.layout.xaxis.range)
        self.assertEqual(chart.data, baseline.data)
        self.assertEqual(len(chart.layout.shapes), len(baseline.layout.shapes) + 2)
        for index, annotation in enumerate(chart.layout.annotations):
            right = index >= 2
            self.assertEqual(annotation.x, chart.layout.xaxis.range[int(right)])
            self.assertEqual((annotation.y, annotation.yshift), (0, 3) if right else (1, -3))
            self.assertEqual((annotation.xanchor, annotation.yanchor),
                             ('right', 'bottom') if right else ('left', 'top'))
            self.assertEqual(annotation.textangle, -90 if index % 2 else 0)
            text = annotation.hovertext or annotation.text
            self.assertIn('&lt;target', text.replace('<br>', ' '))
            self.assertIn('&gt;', text)

    def test_outside_annotation_budgets_scale_with_height(self):
        long_note = '<b>Pricing notes</b><br>' + 'Sales &amp; quotes ' * 50
        events = (d.DateAnnotation('2026-01-02', 'Launch'),
                  d.DateAnnotation('2026-01-03', long_note, position='bottom'),
                  d.DateAnnotation('2026-01-11', 'Last period', position='bottom'))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for height in (240, 320, 500):
                with self.subTest(height=height):
                    plot = d.TimeSeriesPlot('Events', 'day', 'quotes', height=height)
                    base = plot.figure(engine).layout.margin
                    plot.annotations = events
                    chart = plot.figure(engine)
                    margin = chart.layout.margin
                    self.assertEqual(chart.layout.height, height)
                    self.assertLessEqual(margin.t - base.t, min(48, .15 * (height - base.t - base.b)))
                    self.assertLessEqual(margin.b - base.b, min(96, .28 * (height - base.t - base.b)))
                    self.assertLessEqual(margin.r - base.r, 64)
                    for event, marker, label in zip(events, chart.layout.shapes, chart.layout.annotations, strict=True):
                        self.assertEqual(label.x, marker.x0)
                        self.assertTrue(label.x.startswith(event.at.isoformat()))
                        full_text = label.hovertext or label.text
                        self.assertEqual(full_text.replace('<br>', ' ').split(),
                                         event.text.replace('<br>', ' ').split())
                    top, bottom, right = chart.layout.annotations
                    if height <= 320:
                        self.assertEqual((top.text, top.yanchor, top.yshift), ('…', 'top', -3))
                        self.assertEqual(margin.t, base.t)
                    if height == 240:
                        self.assertEqual((bottom.text, bottom.yanchor, bottom.yshift), ('…', 'bottom', 3))
                        self.assertEqual((right.text, right.xanchor), ('…', 'right'))
                        self.assertEqual(margin.b, base.b)

    def test_reference_period_mapping_validates_legacy_and_duplicate_dates(self):
        with self.assertRaisesRegex(TypeError, r'date\(2026, 4, 1\): "Pricing launch"'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods={'Launch': date(2026, 1, 3)})
        with self.assertRaisesRegex(ValueError, 'duplicate start dates'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods={
                date(2026, 1, 3): 'Launch', datetime(2026, 1, 3): 'Duplicate'})
        events = (d.DateAnnotation(date(2026, 1, 3), 'Launch'),
                  d.DatetimeAnnotation(datetime(2026, 1, 3), 'Second event', position='bottom'))
        with self.assertRaisesRegex(ValueError, 'duplicate start dates'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods=events)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', annotations=list(events))
            figure = plot.figure(engine)
            self.assertEqual(len(figure.layout.shapes), 1)
            self.assertEqual([label.text for label in figure.layout.annotations], ['Launch', 'Second event'])

    def test_annotations_accept_one_shot_iterables(self):
        events = (d.DateAnnotation(date(2026, 1, 3), 'Launch'),
                  d.DatetimeAnnotation(datetime(2026, 1, 4), 'Next', vertical=True))
        plot = d.TimeSeriesPlot('Trend', 'day', 'quotes', annotations=(event for event in events))
        self.assertEqual(plot.annotations, events)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            self.assertEqual([label.text for label in plot.figure(engine).layout.annotations], ['Launch', 'Next'])
        with self.assertRaisesRegex(TypeError, 'annotations must contain'):
            d.TimeSeriesPlot('Bad', 'day', 'quotes', annotations=(event for event in (*events, 'invalid')))

    def test_segmented_means_keep_absent_groups_with_cached_periods(self):
        pl.DataFrame({
            'day': [date(2026, 1, day) for day in (1, 2, 3, 4)],
            'channel': ['A', 'A', 'B', 'B'],
            'q': [3, 5, 7, 11],
        }).write_parquet(self.path)
        metrics = (d.Metric('quotes', 'SUM(q)', fill='all', null_value=0),
                   d.Metric('activity', 'SUM(q)', fill='activity', null_value=0))
        spec = d.QuerySpec(('quotes', 'activity'), x='day', grain='daily', group_by=('channel',))
        options = dict(modes='mean', boundaries=((date(2026, 1, 3), 'Later'),))
        cold_scans = []
        with d.DuckDBEngine(self.dataset, metrics) as engine, scans(cold_scans):
            cold = engine.time_series_reference_periods(spec, **options)
        warm_scans = []
        with d.DuckDBEngine(self.dataset, metrics) as engine:
            engine.query(spec)
            with scans(warm_scans):
                warm = engine.time_series_reference_periods(spec, **options)
        self.assertEqual(cold_scans, [(1, 0), (1, 0)])
        self.assertEqual(warm_scans, [(0, 1), (0, 1)])
        self.assertEqual((len(cold), len(warm)), (2, 2))
        self.assertEqual([segment[-1].rows() for segment in cold],
                         [[('A', 4.0, 4.0), ('B', 0.0, None)],
                          [('A', 0.0, None), ('B', 9.0, 9.0)]])
        for cold_segment, warm_segment in zip(cold, warm):
            self.assertEqual(cold_segment[:3], warm_segment[:3])
            self.assertTrue(cold_segment[-1].equals(warm_segment[-1]))

    def test_period_mean_and_overall_distinct_with_no_mean_source_scans(self):
        intervals = lambda chart: [t for t in chart.data if t.meta.get('role') == 'reference']
        mean = d.TimeSeriesPlot('Mean', 'day', 'conversion', average_lines='mean', reference_periods=PERIODS)
        overall = d.TimeSeriesPlot('Overall', 'day', 'conversion', average_lines='period',
                                   reference_periods=PERIODS)
        with_empty = d.TimeSeriesPlot('Empty interval', 'day', 'conversion', average_lines='mean',
                                    reference_periods={**PERIODS, date(2026, 1, 6): 'Quiet'})
        warm = d.QuerySpec(('quotes', 'sales', 'conversion'), x='day', grain='daily')
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            expected_data = mean.data(engine)
            engine.query(warm)
            seen = []
            with scans(seen):
                means = intervals(mean.figure(engine))
                self.assertEqual(sum(source for source, _ in seen), 0)
                self.assertNotIn('Quiet', [r.meta['reference_period'] for r in intervals(with_empty.figure(engine))])
                self.assertEqual(sum(source for source, _ in seen), 0)
            self.assertEqual([r.meta['reference_period'] for r in means], [None, 'Launch', 'Later'])
            self.assertEqual([round(r.y[0], 6) for r in means], [.25, .5, .3])
            seen.clear()
            with scans(seen):
                totals = intervals(overall.figure(engine))
            self.assertEqual([round(r.y[0], 6) for r in totals], [round(4/15, 6), .2, .3])
            self.assertEqual(seen, [(1, 0)] * 3)
            mean.start = date(2026, 1, 3)
            mean.end = date(2026, 1, 9)
            self.assertEqual([r.meta['reference_period'] for r in intervals(mean.figure(engine))], ['Launch'])
            self.assertTrue(expected_data.equals(mean.data(engine)))

    def test_boundary_validation_scopes_and_empty_period(self):
        with self.assertRaisesRegex(ValueError, 'align to weekly'):
            d.TimeSeriesPlot('Bad', 'day', 'quotes', grain='weekly', reference_periods=PERIODS)
        weekly = d.RollingMetric('quotes', d.CalendarWindow('weeks'), name='moving')
        plot = d.TimeSeriesPlot('Daily', 'day', 'moving', average_lines='mean', reference_periods=PERIODS)
        with d.DuckDBEngine(self.dataset, (*METRICS, weekly)) as engine:
            with self.assertRaisesRegex(ValueError, 'align to weekly'):
                plot.figure(engine)
        period = d.TimeSeriesPlot('Scoped', 'day', 'sales', group_by='channel',
            filters=(d.Predicate('channel', 'eq', 'B', scope='selected'),
                     d.Predicate('day', 'range', (date(2026, 1, 2), date(2026, 1, 11)))),
            average_lines='period', reference_periods={date(2026, 1, 3): 'Live', date(2026, 1, 5): 'Quiet',
                                                         date(2026, 1, 10): 'Late'})
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            traces = [t for t in period.figure(engine).data if t.meta['role'] == 'reference']
        self.assertEqual([(t.meta['group']['channel'], t.meta['reference_period'], t.y[0]) for t in traces],
                         [('B', 'Live', 1), ('B', 'Late', 4)])

    def test_fixed_bar_angles_apply_to_every_value_label_in_export(self):
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            for orientation, expected in (('auto', None), ('horizontal', 0), ('vertical', -90)):
                with self.subTest(orientation=orientation):
                    plot = d.BarPlot('Bar', 'day', 'sales', group_by='channel', stacked=True,
                                     bar_labels='inside_top', bar_label_orientation=orientation)
                    figure = plot.figure(engine)
                    self.assertTrue(all(t.textangle == expected for t in figure.data))
                    self.assertEqual(figure.layout.uniformtext.minsize, 12)
                    payload = snapshot('Bars', (plot,), ('Bar',), engine).sections[0].content
                    self.assertTrue(all(t.get('textangle') == expected for t in json.loads(payload)['data']))

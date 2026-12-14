from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

import polars as pl
from streamlit.testing.v1 import AppTest

import duckndash as d
from duckndash.reports import snapshot, to_html
from duckndash.theme import ReportTheme, report_theme
from duckndash.views import ViewResults
from test_observed_periods import scans


METRICS = (d.Metric('quotes', 'SUM(q)'), d.Metric('sales', 'SUM(s)', scope='selected'),
           d.DerivedMetric('conversion', 'sales / NULLIF(quotes, 0)'))
PERIODS = {'Later': date(2026, 1, 10), 'Launch': date(2026, 1, 3)}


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
                    self.assertEqual(reference.textposition, 'top right')
                    self.assertEqual(badge.line.width, 0)
                    self.assertIn('Q', badge.path)
                    self.assertEqual(badge.xanchor, reference.x[0])
                    self.assertEqual((badge.xsizemode, badge.ysizemode), ('pixel', 'pixel'))
                    self.assertEqual(badge.layer, 'between')
                    self.assertFalse(badge.showlegend)
                    self.assertEqual(reference.textfont.color, theme.text)
                    self.assertIn('0.40', badge.fillcolor)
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
                        self.assertTrue(reference.text[0])
                        self.assertEqual(reference.textposition, 'top right')
                        self.assertEqual((badge.xanchor, badge.yanchor), (reference.x[0], reference.y[0]))

    def test_reference_period_mapping_validates_legacy_and_duplicate_dates(self):
        with self.assertRaisesRegex(TypeError, r'"Pricing launch": date'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods={date(2026, 1, 3): 'Launch'})
        with self.assertRaisesRegex(ValueError, 'duplicate start dates'):
            d.TimeSeriesPlot('Trend', 'day', 'quotes', reference_periods={
                'Launch': date(2026, 1, 3), 'Duplicate': date(2026, 1, 3)})

    def test_subplots_share_group_identity_and_query_plan(self):
        first = d.TimeSeriesPlot('First', 'day', 'quotes', group_by=('channel',),
                                 average_lines='mean', annotations=d.DateAnnotation('2026-01-03', 'Launch'))
        second = d.TimeSeriesPlot('Second', 'day', 'sales', group_by=('channel',), average_lines='mean')
        third = d.XYPlot('Third', 'q', 'quotes', group_by=('channel',),
                         filters=(d.Predicate('channel', 'eq', 'A'),))
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            group = d.PlotGroup('Multiple', (first, second, third), as_subplots=True)
            measured = []
            with scans(measured):
                report = snapshot('Composed', (group,), ('First', 'Second', 'Third'), engine)
            self.assertEqual(sum(source for source, _ in measured), 2)  # The temporal union and XY materialization.
            self.assertEqual(len(report.sections), 1)
            figure = json.loads(report.sections[0].content)
            traces = figure['data']
            self.assertEqual(figure['layout']['xaxis3']['title']['text'], 'q')
            self.assertEqual([t['name'] for t in traces if t['showlegend']], ['B', 'A'])
            for channel in ('A', 'B'):
                related = [t for t in traces if t['meta']['group']['channel'] == channel]
                self.assertEqual(len({(t['legendgroup'], t['line']['color']) for t in related}), 1)
            self.assertEqual({s['xref'] for s in figure['layout']['shapes'] if s['type'] == 'path'}, {'x', 'x2'})
            engine.refresh()
            measured.clear()
            with scans(measured):
                independent = d.PlotGroup('Independent', (first, second, third))
                snapshot('Independent', (independent,), ('First', 'Second', 'Third'), engine)
            self.assertEqual(sum(source for source, _ in measured), 2)
            selected = snapshot('Selected', (group,), ('Second',), engine)
            self.assertEqual(len(selected.sections), 1)
            self.assertNotIn('xaxis2', json.loads(selected.sections[0].content)['layout'])

    def test_subplot_identity_survives_reversed_panel_trace_order(self):
        from duckndash.plots.subplots import compose

        first = d.TimeSeriesPlot('Quotes', 'day', 'quotes', group_by='channel', average_lines='mean')
        second = d.TimeSeriesPlot('Sales', 'day', 'sales', group_by='channel', average_lines='mean')
        group = d.PlotGroup('Group', (first, second), as_subplots=True)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            left, right = first.figure(engine), second.figure(engine)
        right.data = (*reversed(right.data[:2]), *right.data[2:])
        figure = compose(group, [(first, left), (second, right)])
        for channel in ('A', 'B'):
            matching = [t for t in figure.data if t.meta['group']['channel'] == channel]
            self.assertEqual(len({t.legendgroup for t in matching}), 1)
            self.assertEqual(len({t.line.color for t in matching}), 1)
            self.assertEqual(sum(t.showlegend for t in matching), 1)

    def test_dashboard_renders_one_subplot_group_and_rejects_hidden_member(self):
        code = f"""
import duckndash as d
def customise(figure):
    figure.update_traces(line_dash='dash')
    figure.update_xaxes(title_text='Reporting day')
plots = (d.TimeSeriesPlot('One', 'day', 'quotes', group_by='channel'),
         d.TimeSeriesPlot('Two', 'day', 'quotes', group_by='channel', customise=customise),
         d.TimeSeriesPlot('Three', 'day', 'quotes', group_by='channel'))
d.Dashboard('Panels', d.Dataset({str(self.path)!r}), (d.Metric('quotes','SUM(q)'),),
    plots=d.PlotGroup('Small multiples', plots, as_subplots=True)).render()
"""
        seen = []
        with scans(seen):
            app = AppTest.from_string(code).run()
            self.assertFalse(app.exception)
            charts = app.get('plotly_chart')
            self.assertEqual(len(charts), 1)
            payload = json.loads(charts[0].proto.spec)
            self.assertEqual(payload['layout']['xaxis2']['title']['text'], 'Reporting day')
            self.assertEqual({t['line']['dash'] for t in payload['data'] if t['xaxis'] == 'x2'}, {'dash'})
            self.assertEqual(payload['layout']['xaxis3']['domain'], [0, 1])
            self.assertEqual(seen, [(1, 0)])
            app.multiselect(key='Panels:plots').set_value(['One', 'Three']).run()
            packed = json.loads(app.get('plotly_chart')[0].proto.spec)
            self.assertEqual([a['text'] for a in packed['layout']['annotations']], ['One', 'Three'])
            self.assertNotIn('xaxis3', packed['layout'])
            app.button(key='Panels:generate_report').click().run()
            self.assertFalse(app.error)
            self.assertEqual(seen, [(1, 0)])
        app.session_state['dashboard:Panels:engine'][1].close()

        supported = d.TimeSeriesPlot('Visible', 'day', 'quotes')
        unsupported = d.KPICard('Hidden card', 'quotes')
        with self.assertRaisesRegex(ValueError, 'Hidden card.*Turn off as_subplots'):
            d.PlotGroup('Invalid', (supported, unsupported), as_subplots=True)

    def test_cartesian_subplots_keep_axes_trace_types_and_query_counts(self):
        class CustomLine(d.LinePlot):
            pass

        def customise(figure):
            figure.update_traces(line=dict(dash='dot', color='rebeccapurple'))
            figure.update_xaxes(title_text='Custom date')
            figure.update_layout(title='Custom panel')
            figure.add_shape(type='line', xref='paper', x0=0, x1=1, y0=2, y1=2)
            figure.add_annotation(x=2, y=3, ax=1, ay=1, axref='x', ayref='y', text='Arrow')

        bar = d.BarPlot('Bars', 'day', 'quotes', group_by='channel', stacked=True,
                        bar_labels='inside_top', bar_label_orientation='vertical')
        scatter = d.ScatterPlot('Points', 'q', 's', group_by='channel')
        line = CustomLine('Rows', 'q', 's', group_by='channel', customise=customise)
        plots = (bar, scatter, line)
        selected = tuple(plot.name for plot in plots)
        for shared in (False, True):
            with self.subTest(shared=shared), d.DuckDBEngine(self.dataset, METRICS) as engine:
                group = d.PlotGroup('Cartesian', plots, as_subplots=shared)
                measured = []
                with scans(measured):
                    report = snapshot('Cartesian', (group,), selected, engine)
                    self.assertEqual(sum(source for source, _ in measured), 3)
                    snapshot('Cartesian again', (group,), selected, engine)
                    self.assertEqual(sum(source for source, _ in measured), 3)
                self.assertEqual(len(report.sections), 1 if shared else 3)
                if shared:
                    figure = json.loads(report.sections[0].content)
                    layout = figure['layout']
                    self.assertEqual((layout['barmode'], layout['xaxis']['type']), ('relative', 'category'))
                    self.assertIn('2026-01-01', layout['xaxis']['ticktext'])
                    self.assertEqual(layout['xaxis2']['title']['text'], 'q')
                    self.assertEqual(layout['xaxis3']['title']['text'], 'Custom date')
                    self.assertIn('Custom panel', [a['text'] for a in layout['annotations']])
                    self.assertEqual((layout['shapes'][0]['xref'], layout['shapes'][0]['yref']),
                                     ('x3 domain', 'y3'))
                    arrow = next(a for a in layout['annotations'] if a['text'] == 'Arrow')
                    self.assertEqual(tuple(arrow[k] for k in ('xref', 'yref', 'axref', 'ayref')),
                                     ('x3', 'y3', 'x3', 'y3'))
                    traces = figure['data']
                    bars = [trace for trace in traces if trace['type'] == 'bar']
                    self.assertEqual(len(bars), 2)
                    self.assertTrue(all(trace['textangle'] == -90 for trace in bars))
                    self.assertEqual({trace['mode'] for trace in traces if trace['type'] == 'scatter'},
                                     {'markers', 'lines'})
                    self.assertTrue(all(t['line']['dash'] == 'dot' and t['line']['color'] == 'rebeccapurple'
                                        for t in traces if t.get('mode') == 'lines'))
                    for channel in ('A', 'B'):
                        related = [t for t in traces if t['meta']['group']['channel'] == channel]
                        self.assertEqual(len({(t['legendgroup'], t['marker']['color']) for t in related}), 1)

    def test_hidden_query_and_callback_run_only_when_panel_is_revealed(self):
        callbacks = []

        def add_secondary(figure):
            callbacks.append(True)
            figure.update_layout(yaxis2=dict(overlaying='y', side='right'))
            figure.update_traces(yaxis='y2')

        visible = d.TimeSeriesPlot('Visible', 'day', 'quotes')
        hidden = d.XYPlot('Hidden secondary', 'q', 'quotes', customise=add_secondary)
        group = d.PlotGroup('Cartesian', (visible, hidden), as_subplots=True)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            measured = []
            with scans(measured):
                self.assertEqual(len(snapshot('Selected', (group,), ('Visible',), engine).sections), 1)
                self.assertEqual(measured, [(1, 0)])
                self.assertEqual(callbacks, [])
                with self.assertRaisesRegex(
                        ValueError, 'Hidden secondary.*additional axis yaxis2.*Turn off as_subplots or move'):
                    snapshot('Invalid', (group,), ('Visible', 'Hidden secondary'), engine)
            self.assertEqual(measured, [(1, 0), (1, 0)])
            self.assertEqual(callbacks, [True])

    def test_hidden_declared_secondary_axis_is_rejected_up_front(self):
        visible = d.TimeSeriesPlot('Visible', 'day', 'quotes')
        hidden = d.XYPlot('Declared secondary', 'q', 'quotes')
        hidden.secondary_y_axis = d.AxisStyle()
        with self.assertRaisesRegex(ValueError, 'Declared secondary.*secondary_y_axis.*Turn off as_subplots'):
            d.PlotGroup('Group', (visible, hidden), as_subplots=True)

    def test_conflicting_finished_bar_modes_require_both_panels_to_be_selected(self):
        visible = d.BarPlot('Grouped bars', 'day', 'quotes', group_by='channel')
        hidden = d.BarPlot('Stacked bars', 'day', 'quotes', group_by='channel', stacked=True)
        group = d.PlotGroup('Bars', (visible, hidden), as_subplots=True)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            self.assertEqual(len(snapshot('Selected', (group,), ('Grouped bars',), engine).sections), 1)
            with self.assertRaisesRegex(ValueError, 'Grouped bars, Stacked bars.*conflicting barmode values '
                                                    'group, relative.*Turn off as_subplots or move'):
                snapshot('Invalid', (group,), ('Grouped bars', 'Stacked bars'), engine)
            hidden.customise = lambda figure: figure.update_layout(barmode='group')
            report = snapshot('Compatible', (group,), ('Grouped bars', 'Stacked bars'), engine)
            self.assertEqual(len(report.sections), 1)
            self.assertEqual(json.loads(report.sections[0].content)['layout']['barmode'], 'group')

    def test_fully_hidden_group_skips_queries_and_callbacks(self):
        callbacks = []
        daily = d.TimeSeriesPlot('Daily', 'day', 'quotes', customise=callbacks.append)
        xy = d.XYPlot('XY', 'q', 'quotes')
        group = d.PlotGroup('Hidden', (daily, xy), as_subplots=True)
        outside = d.XYPlot('Outside', 's', 'quotes')
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            measured = []
            with scans(measured):
                self.assertIsNone(group.subplot_figure((), ViewResults(engine), ()))
                report = snapshot('Report', (group, outside), ('Outside',), engine)
            self.assertEqual(len(report.sections), 1)
            self.assertEqual(measured, [(1, 0)])
            self.assertEqual(callbacks, [])

    def test_subplot_hovermode_checks_standalone_default_when_revealed(self):
        explicit = d.TimeSeriesPlot('Explicit hover', 'day', 'quotes',
            customise=lambda figure: figure.update_layout(hovermode='x unified'))
        default = d.TimeSeriesPlot('Default hover', 'day', 'quotes')
        group = d.PlotGroup('Hover', (explicit, default), as_subplots=True)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            with self.assertRaisesRegex(ValueError, 'Explicit hover, Default hover.*conflicting hovermode '
                                                    'values x unified, closest.*Turn off as_subplots'):
                snapshot('Report', (group,), ('Explicit hover', 'Default hover'), engine)
            explicit.customise = lambda figure: figure.update_layout(hovermode='closest')
            report = snapshot('Report', (group,), ('Explicit hover', 'Default hover'), engine)
            self.assertEqual(json.loads(report.sections[0].content)['layout']['hovermode'], 'closest')

    def test_subplot_incomplete_rows_fill_width_after_selection_in_reports(self):
        for count, columns in ((3, 2), (5, 3)):
            with self.subTest(count=count, columns=columns), d.DuckDBEngine(self.dataset, METRICS) as engine:
                names = tuple(f'Panel {i}' for i in range(count + 1))
                plots = tuple(d.TimeSeriesPlot(name, 'day', 'quotes', group_by='channel') for name in names)
                group = d.PlotGroup('Packed', plots, max_columns=columns, as_subplots=True)
                selected = (names[0], *names[2:])
                measured = []
                with scans(measured):
                    first = snapshot('Report', (group,), names, engine)
                    self.assertEqual(len(first.sections), 1)
                    report = snapshot('Report', (group,), selected, engine)
                self.assertEqual(measured, [(1, 0)])
                figure = json.loads(report.sections[0].content)
                layout = figure['layout']
                self.assertEqual([a['text'] for a in layout['annotations']], list(selected))
                self.assertNotIn(f'xaxis{count + 1}', layout)
                last_row = [layout[f'xaxis{i}']['domain'] for i in range(columns + 1, count + 1)]
                self.assertEqual((last_row[0][0], last_row[-1][1]), (0, 1))
                if count == 5:
                    self.assertAlmostEqual(last_row[0][1], 1 - last_row[1][0])
                    self.assertLess(last_row[0][1], last_row[1][0])
                for annotation, (left, right) in zip(layout['annotations'][columns:], last_row):
                    self.assertAlmostEqual(annotation['x'], (left + right) / 2)
                for channel in ('A', 'B'):
                    traces = [t for t in figure['data'] if t['meta']['group']['channel'] == channel]
                    self.assertEqual(len(traces), count)
                    self.assertEqual(len({t['legendgroup'] for t in traces}), 1)
                    self.assertEqual(sum(t['showlegend'] for t in traces), 1)

    def test_multi_metric_subplot_series_and_badges_share_only_matching_metrics(self):
        first = d.TimeSeriesPlot('First', 'day', ('sales', 'quotes'), group_by='channel', average_lines='mean')
        second = d.TimeSeriesPlot('Second', 'day', ('quotes', 'sales'), group_by='channel', average_lines='mean')
        third = d.TimeSeriesPlot('Third', 'day', 'sales', group_by='channel', average_lines='mean')
        group = d.PlotGroup('Mixed legends', (first, second, third), as_subplots=True)
        with d.DuckDBEngine(self.dataset, METRICS) as engine:
            measured = []
            with scans(measured):
                report = snapshot('Mixed', (group,), ('First', 'Second', 'Third'), engine)
            self.assertEqual(sum(source for source, _ in measured), 1)
        figure = json.loads(report.sections[0].content)
        for channel in ('A', 'B'):
            identities = set()
            for metric, axes in (('sales', {'x', 'x2', 'x3'}), ('quotes', {'x', 'x2'})):
                traces = [t for t in figure['data'] if t['meta']['metric'] == metric
                          and t['meta']['group']['channel'] == channel]
                self.assertEqual({t['xaxis'] for t in traces}, axes)
                self.assertEqual(len(traces), 2 * len(axes))
                self.assertEqual(len({t['line']['color'] for t in traces}), 1)
                groups = {t['legendgroup'] for t in traces}
                self.assertEqual(len(groups), 1)
                self.assertEqual([t['name'] for t in traces if t['showlegend']], [f'{metric} · {channel}'])
                badges = [s for s in figure['layout']['shapes'] if s.get('legendgroup') in groups]
                self.assertEqual({s['xref'] for s in badges}, axes)
                identities.add((next(iter(groups)), traces[0]['line']['color']))
            self.assertEqual(len({group for group, _ in identities}), 2)
            self.assertEqual(len({color for _, color in identities}), 2)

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
                                    reference_periods={**PERIODS, 'Quiet': date(2026, 1, 6)})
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
            average_lines='period', reference_periods={'Live': date(2026, 1, 3), 'Quiet': date(2026, 1, 5),
                                                         'Late': date(2026, 1, 10)})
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

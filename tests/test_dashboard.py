import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
from streamlit.testing.v1 import AppTest

from fixtures import ACTUAL_SCHEMA, PLAN_PATH, actuals
from pricing import summarize

APP_PATH = Path(__file__).resolve().parents[1] / "main.py"


class PricingTests(unittest.TestCase):
    def test_weighted_ratios(self):
        january = summarize(actuals(2024, ("Home", "Motor")), PLAN_PATH)[0]
        self.assertEqual(january["earned_premium"], 52800)
        self.assertEqual(january["planned_premium"], 55200)
        self.assertAlmostEqual(january["loss_ratio"], (11650 + 15750) / 52800)
        self.assertAlmostEqual(january["target_loss_ratio"], (23350 * .55 + 31850 * .59) / 55200)

    def test_empty_actuals(self):
        self.assertEqual(summarize(actuals(2024, ()), PLAN_PATH), [])

    def test_zero_denominators(self):
        row = actuals(2024, ("Home",)).to_pylist()[0]
        row.update(earned_premium=0, earned_exposure=0, claim_count=0)
        result = summarize(pa.Table.from_pylist([row], schema=ACTUAL_SCHEMA), PLAN_PATH)[0]
        for metric in ("loss_ratio", "claim_frequency", "average_claim_cost"):
            self.assertIsNone(result[metric])

    def test_missing_and_duplicate_plan_rows(self):
        facts = actuals(2024, ("Home", "Motor"))
        plan = pq.read_table(PLAN_PATH)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.parquet"
            pq.write_table(plan.slice(1), path)
            january, february, *_, totals = summarize(facts, path)
            self.assertEqual(january["earned_premium"], 52800)
            self.assertIsNone(january["planned_premium"])
            self.assertIsNone(totals["target_loss_ratio"])
            self.assertIsNotNone(february["target_loss_ratio"])
            pq.write_table(pa.concat_tables([plan, plan.slice(0, 1)]), path)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                summarize(facts, path)


class StreamlitTests(unittest.TestCase):
    def test_group_apply_and_plot_selection(self):
        app = AppTest.from_file(str(APP_PATH)).run()
        self.assertFalse(app.exception)
        self.assertFalse(app.error)
        before = self.chart_values(app)
        app.multiselect[0].set_value(["Home"])
        self.assertEqual(self.chart_values(app), before)
        app.button(key="FormSubmitter:Pricing dashboard engine:filter:products:form-Apply filters").click().run()
        after = self.chart_values(app)
        self.assertNotEqual(before, after)
        self.assertEqual(len(after), len(before))
        app.multiselect[2].set_value(["Product one-way"]).run()
        self.assertEqual(len(app.get("plotly_chart")), 1)
        self.assertFalse(app.exception)

    def test_empty_selection_and_independent_groups(self):
        app = AppTest.from_file(str(APP_PATH)).run()
        app.multiselect[0].set_value([])
        app.button(key="FormSubmitter:Pricing dashboard engine:filter:products:form-Apply filters").click().run()
        self.assertFalse(app.exception)
        # Submitting the reporting group must preserve the product group's empty selection.
        app.button(key="FormSubmitter:Pricing dashboard engine:filter:reporting:form-Apply filters").click().run()
        self.assertEqual(app.session_state["Pricing dashboard engine:filter:products:applied"][0].value, None)
        self.assertFalse(app.exception)

    def test_clear_group_resets_widgets_and_applied_state(self):
        app = AppTest.from_file(str(APP_PATH)).run()
        self.assertEqual(app.multiselect[0].label, 'Product line')
        self.assertEqual(app.multiselect[0].value, [])
        before = self.chart_values(app)
        app.multiselect[0].set_value(['Home'])
        app.button(key="FormSubmitter:Pricing dashboard engine:filter:products:form-Apply filters").click().run()
        self.assertNotEqual(self.chart_values(app), before)
        app.button(key="FormSubmitter:Pricing dashboard engine:filter:products:form-Clear filters").click().run()
        self.assertEqual(app.multiselect[0].value, [])
        self.assertEqual(app.session_state['Pricing dashboard engine:filter:products:applied'], ())
        self.assertEqual(self.chart_values(app), before)
        self.assertFalse(app.exception)

    def test_compatible_plots_share_aggregation(self):
        from dashboard_engine import DuckDBEngine
        original = DuckDBEngine._compile
        calls = []
        def compile_query(engine, query):
            calls.append(query)
            return original(engine, query)
        script = """
from dashboard_engine import *
Dashboard('Batching', Dataset('data/quotes.parquet', time_column='date', missing_dates='no_activity'),
    (Metric('quotes', 'SUM(quotes)'), Metric('income', 'SUM(net_income)')),
    plots=(TimeSeriesPlot('Quotes', y=('quotes',), grain='monthly'),
           TimeSeriesPlot('Income', y=('income',), grain='monthly'))).render()
"""
        with patch.object(DuckDBEngine, '_compile', compile_query):
            app = AppTest.from_string(script).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.get('plotly_chart')), 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].metrics, ('quotes', 'income'))

    def test_numeric_inputs_and_slider(self):
        script = """
from dashboard_engine import *
Dashboard('Ranges', Dataset('data/quotes.parquet'), (Metric('quotes','SUM(quotes)'),),
 filters=(FilterGroup('age', (Filter('age','numeric_range'), Filter('age','slider', label='Age slider'))),),
 plots=()).render()
"""
        app = AppTest.from_string(script).run()
        self.assertEqual(len(app.text_input), 2)
        self.assertEqual([t.value for t in app.text_input], ['21', '75'])
        self.assertTrue(any('Available range: 21 to 75' in c.value for c in app.caption))
        self.assertEqual(len(app.slider), 1)
        app.text_input[0].set_value('30')
        app.text_input[1].set_value('60')
        app.button[1].click().run()
        self.assertEqual(app.session_state['Ranges:filter:age:applied'][0].value, (30, 60))
        app.text_input[0].set_value('bad')
        app.button[1].click().run()
        self.assertTrue(app.warning)
        self.assertEqual(app.session_state['Ranges:filter:age:applied'][0].value, (30, 60))
        app.button[2].click().run()
        self.assertEqual([t.value for t in app.text_input], ['', ''])
        self.assertEqual(app.session_state['Ranges:filter:age:applied'], ())
        self.assertFalse(app.exception)

    def test_single_filter_and_single_group_inputs(self):
        from dashboard_engine import Filter, FilterGroup, Dashboard, Dataset
        f = Filter('product')
        for values in ([f], (f,), f):
            with self.subTest(values=type(values).__name__):
                group = FilterGroup('Products', values)
                self.assertEqual(group.filters, (f,))
                for groups in ([group], (group,), group):
                    dashboard = Dashboard('Single', Dataset('data/quotes.parquet'), (), filters=groups)
                    self.assertEqual(dashboard.filters, (group,))
        with self.assertRaisesRegex(TypeError, 'only Filter objects'):
            FilterGroup('Invalid', ['product'])
        with self.assertRaisesRegex(TypeError, 'only FilterGroup objects'):
            Dashboard('Invalid', Dataset('data/quotes.parquet'), (), filters=[f])
        app = AppTest.from_string("""
from dashboard_engine import *
Dashboard('Single UI', Dataset('data/quotes.parquet'), (),
          filters=FilterGroup('Products', Filter('product'))).render()
""").run()
        self.assertFalse(app.exception)
        self.assertEqual(app.multiselect[0].label, 'Product')
        app.multiselect[0].set_value(['Home'])
        app.button[1].click().run()
        self.assertEqual(app.session_state['Single UI:filter:Products:applied'][0].value, ('Home',))

    @staticmethod
    def chart_values(app):
        import base64
        import json
        import struct
        def normalise(value):
            if isinstance(value, dict):
                if 'bdata' in value and value.get('dtype') == 'f8':
                    data = base64.b64decode(value['bdata'])
                    return [round(v[0], 10) for v in struct.iter_unpack('<d', data)]
                return {k: normalise(v) for k, v in value.items()}
            if isinstance(value, list):
                return [normalise(v) for v in value]
            return round(value, 10) if isinstance(value, float) else value
        return [normalise(json.loads(chart.proto.spec)) for chart in app.get("plotly_chart")]

    def test_missing_parquet(self):
        from dashboard_engine import Dashboard, Dataset
        with patch("main.build_dashboard", return_value=Dashboard("Missing", Dataset("/missing-data.parquet"), ())), self.assertLogs(level='ERROR'):
            # Use a small script importing main so the patch applies across AppTest execution.
            app = AppTest.from_string("from main import main\nmain()").run()
        self.assertIn("Unable to load dashboard", app.error[0].value)

    def test_hidden_plots_do_not_query(self):
        from dashboard_engine import DuckDBEngine
        app = AppTest.from_file(str(APP_PATH)).run()
        with patch.object(DuckDBEngine, 'query', side_effect=AssertionError('Hidden XY queried')), patch.object(DuckDBEngine, 'one_way', side_effect=AssertionError('Hidden one-way queried')), patch.object(DuckDBEngine, 'histogram', side_effect=AssertionError('Hidden histogram queried')), patch.object(DuckDBEngine, 'box_summary', side_effect=AssertionError('Hidden box queried')):
            app.multiselect[2].set_value([]).run()
        self.assertFalse(app.error)
        self.assertFalse(app.get('plotly_chart'))

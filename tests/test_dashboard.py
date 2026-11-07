import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
from google.api_core.exceptions import ServiceUnavailable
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
    def test_filters_update_both_charts(self):
        with patch.dict("os.environ", {"BQ_TABLE": ""}):
            app = AppTest.from_file(str(APP_PATH)).run()
            before = self.chart_values(app)
            app.multiselect[0].set_value(["Home"])
            app.button[0].click().run()
            after = self.chart_values(app)
            self.assertFalse(app.exception)
            self.assertEqual(len(after), 2)
            for previous, current in zip(before, after):
                self.assertNotEqual(previous, current)
            app.multiselect[0].set_value([])
            app.button[0].click().run()
            self.assertIn("Select at least one", app.info[0].value)
            self.assertFalse(app.get("plotly_chart"))

    @staticmethod
    def chart_values(app):
        return [json.loads(chart.proto.spec)["data"][0]["y"] for chart in app.get("plotly_chart")]

    def test_missing_parquet(self):
        with patch.dict("os.environ", {"BQ_TABLE": ""}), patch(
            "fixtures.PLAN_PATH", Path("/missing-pricing-plan.parquet")
        ):
            app = AppTest.from_file(str(APP_PATH)).run()
        self.assertIn("Pricing data is unavailable", app.error[0].value)

    def test_bigquery_failure(self):
        with patch.dict("os.environ", {"BQ_TABLE": "sandbox.fixture.actuals"}), patch(
            "pricing.fetch_actuals", side_effect=ServiceUnavailable("fixture failure")
        ):
            app = AppTest.from_file(str(APP_PATH)).run()
        self.assertIn("Pricing data is unavailable", app.error[0].value)

import json
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from duckndash import Dashboard, Dataset, KPICard, Markdown, Row
from duckndash.reports import snapshot, to_html
from duckndash.bootstrap import _evaluate, _prepare


class PageLayoutTests(unittest.TestCase):
    def test_example_renders_widgets_and_preserves_exclusive_selections(self):
        with (patch("duckndash.bootstrap._prepare", wraps=_prepare) as prepare,
              patch("duckndash.bootstrap._evaluate", wraps=_evaluate) as evaluate):
            app = AppTest.from_file("../examples/page_layout.py", default_timeout=20).run()
        prepare.assert_called_once()
        self.assertEqual(sum(call.args[-1] is True for call in evaluate.call_args_list), 1)
        self.assertFalse(app.exception)
        content = [node.type for node in app.main
                   if node.type in {"markdown", "metric", "plotly_chart", "dataframe", "toggle", "selectbox", "text_input"}]
        self.assertEqual(content, [
            "markdown", "metric", "metric", "text_input", "toggle", "selectbox", "plotly_chart",
            "toggle", "selectbox", "selectbox", "plotly_chart", "plotly_chart",
            "markdown", "markdown", "plotly_chart", "dataframe",
        ])
        self.assertEqual(app.main.markdown[1].value, "## Where conversion differs")
        self.assertTrue(app.sidebar.multiselect)

        app.selectbox(key="trend_grain").select("monthly")
        next(button for button in app.main.button if button.label == "Apply settings").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.selectbox(key="trend_grain").value, "monthly")
        self.addCleanup(app.session_state["dashboard:Trading performance:engine"][1].close)

        def check_pair(baseline, comparison):
            self.assertFalse(app.exception)
            first, second = (app.selectbox(key=key) for key in ("baseline", "comparison"))
            self.assertEqual((first.value, second.value), (baseline, comparison))
            self.assertNotIn(baseline, second.options)
            self.assertNotIn(comparison, first.options)

        def check_overlay(*models):
            figures = [json.loads(chart.proto.spec) for chart in app.get("plotly_chart")]
            overlay = next(figure for figure in figures
                           if figure["layout"]["title"]["text"] == "Conversion by model")
            self.assertEqual(overlay["layout"]["barmode"], "overlay")
            self.assertCountEqual([trace["name"] for trace in overlay["data"]],
                                  [f"pricing_model={model}" for model in models])

        check_pair("Balanced v1", "Balanced v1 · A")
        check_overlay("Balanced v1", "Balanced v1 · A")
        with patch("duckndash.bootstrap._evaluate", side_effect=AssertionError("Bootstrap cache missed")):
            app.selectbox(key="baseline").select("Value v2 · B").run()
            check_pair("Value v2 · B", "Balanced v1 · A")
            app.selectbox(key="comparison").select("Balanced v1").run()
            check_pair("Value v2 · B", "Balanced v1")
            app.run()
        check_pair("Value v2 · B", "Balanced v1")
        check_overlay("Value v2 · B", "Balanced v1")

        displays = app.sidebar.multiselect(key="Trading performance:plots")
        displays.set_value(["Quote conversion"]).run()
        self.assertFalse(app.exception)
        self.assertEqual([metric.label for metric in app.main.metric], ["Conversion"])
        self.assertFalse(app.main.get("plotly_chart"))
        self.assertEqual(len(app.main.markdown), 3)

    def test_duplicate_names_are_detected_across_rows(self):
        card = KPICard("Quotes", "quotes")
        with self.assertRaisesRegex(ValueError, "Duplicate plot names"):
            Dashboard("Trading", Dataset("unused"), (), layout=(card, Row(card)))

    def test_snapshot_rejects_unresolved_layout_callables(self):
        def widget():
            self.fail("Programmatic export ran a layout callable")

        for layout in ((widget,), (Row(KPICard("Quotes", "quotes"), widget),)):
            with self.subTest(layout=layout):
                with self.assertRaisesRegex(TypeError, "snapshot.*requires a resolved layout"):
                    snapshot("Trading", layout, ("Quotes",), None)

    def test_report_preserves_text_order_and_escapes_html(self):
        from duckndash import DuckDBEngine, Metric

        dataset = Dataset("data/quotes.parquet")
        card = KPICard("Quote count", "quotes")
        layout = (Markdown("Intro <script>"), Row(card, Markdown("After the card")))
        with DuckDBEngine(dataset, (Metric("quotes", "SUM(quotes)"),)) as engine:
            report = snapshot("Trading", layout, (card.name,), engine)
        self.assertEqual([section.kind for section in report.sections], ["text", "kpi", "text"])
        html = to_html(report)
        kpi = html.index('<section class="kpi-section">')
        self.assertLess(html.index("Intro &lt;script&gt;"), kpi)
        self.assertLess(kpi, html.index("After the card"))

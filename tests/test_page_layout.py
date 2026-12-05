import unittest

from streamlit.testing.v1 import AppTest

from duckndash import Dashboard, Dataset, KPICard, Markdown, Row
from duckndash.reports import snapshot, to_html


class PageLayoutTests(unittest.TestCase):
    def test_example_renders_in_page_order_and_resolves_controls(self):
        app = AppTest.from_file("../examples/page_layout.py", default_timeout=20).run()
        self.assertFalse(app.exception)
        content = [node.type for node in app.main
                   if node.type in {"markdown", "metric", "plotly_chart", "dataframe"}]
        self.assertEqual(content, [
            "markdown", "metric", "metric", "plotly_chart", "markdown",
            "markdown", "plotly_chart", "dataframe",
        ])
        self.assertEqual(app.main.markdown[1].value, "## Where conversion differs")
        self.assertEqual([item.label for item in app.main.expander], ["Analysis settings"])
        self.assertTrue(app.sidebar.multiselect)

        app.selectbox(key="Trading performance:control:trend:grain").select("monthly")
        next(button for button in app.main.button if button.label == "Apply settings").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["Trading performance:control:trend:applied"],
                         {"grain": "monthly"})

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

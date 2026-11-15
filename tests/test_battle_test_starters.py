"""Public-API integration over committed data; no model training needed."""
from pathlib import Path
import unittest

import duckdb
import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d


ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'/'duck_and_cover'


@unittest.skipUnless(all((DATA/name).is_file() for name in
    ('trading.parquet','competitor_quotes.parquet','demand_evaluation.parquet','pricing_scenarios.parquet')),
    'Requires committed Duck and Cover datasets')
class StarterTests(unittest.TestCase):
    def open(self, module):
        app=AppTest.from_file(str(ROOT/(module+'.py')),default_timeout=60).run()
        self.assertFalse(app.exception);self.assertFalse(app.error)
        engine=app.session_state[f'dashboard:{app.title[0].value}:engine'][1]
        self.addCleanup(engine.close)
        return app,engine

    def test_trading_apply_clear_keeps_quote_denominator(self):
        app,engine=self.open('trading_dashboard');name=app.title[0].value
        self.assertEqual(app.metric[0].value,'300,000')
        app.multiselect(key=f'{name}:filter:customers:0').set_value(['Direct'])
        self.assertEqual(app.metric[0].value,'300,000')
        app.button(key=f'FormSubmitter:{name}:filter:customers:form-Apply filters').click().run()
        with duckdb.connect() as con:
            expected=con.sql('SELECT count(*) FROM read_parquet(?) WHERE channel=\'Direct\'',params=[str(DATA/'trading.parquet')]).fetchall()[0][0]
        self.assertEqual(app.metric[0].value,format(expected,',.0f'))
        app.button(key=f'FormSubmitter:{name}:filter:customers:form-Clear filters').click().run()
        self.assertEqual(app.metric[0].value,'300,000');self.assertFalse(app.error)

    def test_competitor_rank_uses_shared_market_before_scoped_selection(self):
        app,engine=self.open('competitor_dashboard');name=app.title[0].value
        app.selectbox(key=f'{name}:filter:rank_competitor:0').set_value('FeatherSure')
        app.button(key=f'FormSubmitter:{name}:filter:rank_competitor:form-Apply filters').click().run()
        self.assertFalse(app.error);self.assertFalse(app.exception)
        filters=tuple(p for group in ('period','market','rank_competitor') for p in app.session_state[f'{name}:filter:{group}:applied'])
        actual=engine.query(d.QuerySpec(('rank',),x='snapshot_month',grain='monthly',group_by=('cover_tier',),filters=filters))
        with duckdb.connect() as con:
            expected=con.sql('''WITH market AS (SELECT *,RANK() OVER (
                PARTITION BY snapshot_month, risk_id, comparison_site, cover_tier ORDER BY premium) AS price_rank
                FROM read_parquet(?) WHERE comparison_site='PondCompare')
                SELECT snapshot_month,cover_tier,AVG(price_rank) AS rank FROM market WHERE insurer='FeatherSure'
                GROUP BY 1,2 ORDER BY 1,2''',params=[str(DATA/'competitor_quotes.parquet')]).pl()
        assert_frame_equal(actual,expected,check_exact=False)
        self.assertEqual(actual.height,54)
        # Changing the shared competitor set recalculates rank; the scoped pick
        # above selected whose ranks to average without reducing the market.
        app.multiselect(key=f'{name}:filter:market:2').set_value(['Duck and Cover','FeatherSure'])
        app.button(key=f'FormSubmitter:{name}:filter:market:form-Apply filters').click().run()
        self.assertFalse(app.error);self.assertFalse(app.exception)
        shared=(d.Predicate('comparison_site','eq','PondCompare'),
                d.Predicate('insurer','in',('Duck and Cover','FeatherSure')),
                d.Predicate('insurer','eq','FeatherSure',scope='rank_competitor'))
        filtered=engine.query(d.QuerySpec(('rank',),x='snapshot_month',grain='monthly',group_by=('cover_tier',),filters=shared))
        self.assertLessEqual(filtered['rank'].max(),2.)

    def test_demand_defaults_metrics_and_exact_roc(self):
        app,engine=self.open('demand_dashboard')
        self.assertEqual(app.selectbox[0].value,'out_of_time_test')
        self.assertIsNone(app.selectbox[1].value)  # Preserve the author's all-cover default.
        name=app.title[0].value
        app.selectbox(key=f'{name}:filter:evaluation:1').set_value('Silver')
        app.button(key=f'FormSubmitter:{name}:filter:evaluation:form-Apply filters').click().run()
        self.assertFalse(app.error);self.assertFalse(app.exception)
        filters=(d.Predicate('evaluation_split','eq','out_of_time_test'),d.Predicate('cover_level','eq','Silver'))
        result=engine.roc('purchased',('prediction_logistic','prediction_gbm'),filters=filters)
        import json
        saved=json.loads((DATA/'model_evaluation.json').read_text())
        for model,prediction in (('logistic','prediction_logistic'),('gbm','prediction_gbm')):
            record=next(r for r in saved if r['model']==model and r['split']=='out_of_time_test' and r['cover_level']=='Silver')
            self.assertAlmostEqual(result.auc.filter(pl.col('model')==prediction)['auc'][0],record['roc_auc'],places=12)
        self.assertEqual(len(app.get('plotly_chart')),6)
        from demand_dashboard import build_dashboard
        table=next(p for p in build_dashboard().leaf_plots if p.name=='GBM confusion table')
        matrix=table.data(engine,filters)
        self.assertEqual(matrix.shape,(2,3))
        self.assertEqual(matrix['Actual'].to_list(),['Not purchased','Purchased'])
        self.assertEqual(matrix['Purchased'].sum(),0)  # No Silver score reaches .5.
        self.assertEqual(matrix['Not purchased'].sum(),result.diagnostics['prediction_gbm']['eligible_rows'])
        empty=table.data(engine,(d.Predicate('evaluation_split','eq','missing'),))
        self.assertEqual(empty['Not purchased'].sum()+empty['Purchased'].sum(),0)

    def test_scenarios_keep_alternative_portfolios_separate(self):
        app,engine=self.open('scenario_dashboard')
        result=engine.query(d.QuerySpec(('quotes','expected_sales','expected_profit'),group_by=('scenario',)))
        self.assertEqual(result.height,3)
        self.assertEqual(result['quotes'].to_list(),[30000]*3)
        with duckdb.connect() as con:
            expected=con.sql('''SELECT scenario,count(DISTINCT quote_id) AS quotes,
                SUM(probability_bronze+probability_silver+probability_gold) AS expected_sales,
                SUM(probability_bronze*(premium_bronze-risk_cost_bronze-expense_if_sold)+
                    probability_silver*(premium_silver-risk_cost_silver-expense_if_sold)+
                    probability_gold*(premium_gold-risk_cost_gold-expense_if_sold)) AS expected_profit
                FROM read_parquet(?) GROUP BY 1 ORDER BY 1''',params=[str(DATA/'pricing_scenarios.parquet')]).pl()
        assert_frame_equal(result,expected,check_exact=False,check_dtypes=False)


if __name__=='__main__': unittest.main()

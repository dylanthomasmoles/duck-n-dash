"""Independent persisted-output contract, accounting, model and statistical checks."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import numpy as np
import polars as pl
import duckdb
import pyarrow.parquet as pq
from .schemas import SCHEMAS, COVERS


def json_default(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f'Unsupported JSON value: {type(value).__name__}')


def validate(output):
    output=Path(output)
    manifest=json.loads((output/'manifest.json').read_text())
    checks=[]
    con=duckdb.connect(config={'threads':1,'memory_limit':'768MB','temp_directory':str(output/'.duckdb_tmp')})
    def check(name,condition,details=None,kind='exact'):
        checks.append(dict(check=name,kind=kind,passed=bool(condition),details=details))
    def rows(sql,params=None): return con.sql(sql,params=params).fetchall()
    def scalar(sql,params=None): return rows(sql,params)[0][0]
    def zero(name,sql):
        value=scalar(sql)
        check(name,value==0,dict(violations=int(value)))
    try:
        for name,declared in SCHEMAS.items():
            path=output/f'{name}.parquet'
            parquet=pq.ParquetFile(path)
            check(f'{name}: explicit Arrow schema',parquet.schema_arrow.equals(declared))
            check(f'{name}: manifest row count',parquet.metadata.num_rows==manifest['files'][path.name]['rows'])
            check(f'{name}: content hash',hashlib.sha256(path.read_bytes()).hexdigest()==manifest['files'][path.name]['sha256'])
            con.read_parquet(str(path)).create_view(name)
            required=[f'"{field.name}" IS NULL' for field in declared if not field.nullable]
            if required: zero(f'{name}: required values',f'SELECT count(*) FROM {name} WHERE '+ ' OR '.join(required))
        for name,record in manifest.get('artifacts',{}).items():
            check(f'artifact: {name} hash',hashlib.sha256((output/name).read_bytes()).hexdigest()==record['sha256'])
        n=manifest['parameters']['trading_rows'];panel=manifest['parameters']['panel_risks']
        check('trading: requested count',scalar('SELECT count(*) FROM trading')==n)
        zero('trading: unique quote ID','SELECT count(*)-count(DISTINCT quote_id) FROM trading')
        zero('trading truth: one row per quote','SELECT count(*) FROM (SELECT quote_id,count(*) n FROM trading_truth GROUP BY 1 HAVING n!=1)')
        zero('trading truth: exact join','SELECT count(*) FROM trading FULL JOIN trading_truth USING(quote_id) WHERE trading.quote_id IS NULL OR trading_truth.quote_id IS NULL')
        zero('trading: timestamps',"SELECT count(*) FROM trading WHERE quote_datetime < TIMESTAMP '2025-01-01' OR quote_datetime >= TIMESTAMP '2026-07-01'")
        zero('trading: valid factors',"SELECT count(*) FROM trading WHERE duck_age_months<1 OR flock_size<1 OR channel NOT IN ('Direct','PondCompare','QuackQuote','WaddleMarket') OR cover_level_purchased NOT IN ('Bronze','Silver','Gold')")
        zero('trading: positive ordered prices','SELECT count(*) FROM trading WHERE NOT (premium_bronze>0 AND premium_bronze<premium_silver AND premium_silver<premium_gold)')
        zero('trading: MDD household rule','SELECT count(*) FROM trading WHERE flock_size=1 AND mdd_applied')
        zero('trading: null and zero sale rules', '''SELECT count(*) FROM trading WHERE
            (sold AND (cover_level_purchased IS NULL OR inception_date IS NULL OR written_premium<=0 OR expected_risk_cost<=0)) OR
            (NOT sold AND (cover_level_purchased IS NOT NULL OR inception_date IS NOT NULL OR written_premium!=0 OR expected_risk_cost!=0))''')
        zero('trading: inception limits', '''SELECT count(*) FROM trading WHERE sold AND
            (inception_date<CAST(quote_datetime AS DATE) OR inception_date>CAST(quote_datetime AS DATE)+28)''')
        zero('trading: exact selected price/cost', '''SELECT count(*) FROM trading t JOIN trading_truth u USING(quote_id) WHERE sold AND
            (written_premium != CASE cover_level_purchased WHEN 'Bronze' THEN premium_bronze WHEN 'Silver' THEN premium_silver ELSE premium_gold END OR
             expected_risk_cost != CASE cover_level_purchased WHEN 'Bronze' THEN risk_cost_bronze WHEN 'Silver' THEN risk_cost_silver ELSE risk_cost_gold END)''')
        zero('trading: stable risk attributes and advancing age', '''SELECT count(*) FROM trading t LEFT JOIN risk_truth r USING(risk_id)
            WHERE r.risk_id IS NULL OR t.breed!=r.breed OR t.region!=r.region OR t.sex!=r.sex OR t.flock_size!=r.flock_size
            OR t.mdd_applied!=r.mdd_eligible OR t.duck_age_months!=r.age_at_origin_months+date_diff('month',DATE '2025-01-01',t.quote_datetime)''')
        for c in ('bronze','silver','gold'):
            zero(f'trading: fixed MDD {c}',f'''SELECT count(*) FROM trading JOIN trading_truth USING(quote_id)
                WHERE abs(premium_{c}-CASE WHEN mdd_applied THEN round(undiscounted_premium_{c}*.9,2) ELSE undiscounted_premium_{c} END)>.00001''')
        zero('truth: probability bounds', '''SELECT count(*) FROM trading_truth WHERE
            probability_bronze<0 OR probability_silver<0 OR probability_gold<0 OR probability_no_sale<0 OR
            abs(probability_bronze+probability_silver+probability_gold+probability_no_sale-1)>1e-12''')
        zero('trading: replayed mutually-exclusive outcome', '''SELECT count(*) FROM trading t JOIN trading_truth u USING(quote_id)
            WHERE COALESCE(cover_level_purchased,'No sale') != CASE
            WHEN outcome_uniform < probability_bronze THEN 'Bronze'
            WHEN outcome_uniform < probability_bronze+probability_silver THEN 'Silver'
            WHEN outcome_uniform < probability_bronze+probability_silver+probability_gold THEN 'Gold' ELSE 'No sale' END''')
        # Independently reconstruct the saved latent choice equation in SQL, not the generator's scoring function.
        con.sql('''SELECT *, -1.0-.5*coverage_preference+channel_intent+time_effect-elasticity*ln(CAST(premium_bronze AS DOUBLE)/reference_bronze) AS ub,
            -1.1+.3*coverage_preference+channel_intent+time_effect+.4*segment_effect-elasticity*ln(CAST(premium_silver AS DOUBLE)/reference_silver) AS us,
            -1.45+coverage_preference+channel_intent+time_effect+segment_effect-elasticity*ln(CAST(premium_gold AS DOUBLE)/reference_gold)
                -.7*(CAST(premium_gold AS DOUBLE)-CAST(premium_silver AS DOUBLE))/reference_silver AS ug
            FROM trading JOIN trading_truth USING(quote_id)''').create_view('latent_reconstructed')
        zero('truth: independently scored complete-offer probabilities', '''SELECT count(*) FROM latent_reconstructed WHERE
            abs(probability_bronze-exp(ub)/(1+exp(ub)+exp(us)+exp(ug)))>1e-12 OR
            abs(probability_silver-exp(us)/(1+exp(ub)+exp(us)+exp(ug)))>1e-12 OR
            abs(probability_gold-exp(ug)/(1+exp(ub)+exp(us)+exp(ug)))>1e-12''')
        check('panel: requested fixed count',scalar('SELECT count(*) FROM competitor_risks')==panel)
        zero('panel: unique risks','SELECT count(*)-count(DISTINCT risk_id) FROM competitor_risks')
        zero('panel: MDD rule','SELECT count(*) FROM competitor_risks WHERE mdd_eligible AND flock_size=1')
        check('competitors: all attempt populations',scalar('SELECT count(*) FROM competitor_response_truth')==18*panel*3*10)
        zero('competitors: stable risk/site quote IDs', '''SELECT count(*) FROM (SELECT quote_id,count(DISTINCT risk_id) r,count(DISTINCT comparison_site) s,
            count(DISTINCT snapshot_month) month_count FROM competitor_response_truth GROUP BY 1 HAVING r!=1 OR s!=1 OR month_count!=18)''')
        zero('competitors: attempt grain', '''SELECT count(*) FROM (SELECT snapshot_month,quote_id,insurer,count(*) n FROM competitor_response_truth GROUP BY 1,2,3 HAVING n!=1)''')
        zero('competitors: offer grain', '''SELECT count(*) FROM (SELECT snapshot_month,quote_id,insurer,cover_name,count(*) n FROM competitor_quotes GROUP BY 1,2,3,4 HAVING n!=1)''')
        zero('competitors: valid prices/months/keys', '''SELECT count(*) FROM competitor_quotes q LEFT JOIN competitor_risks r USING(risk_id)
            WHERE r.risk_id IS NULL OR premium<=0 OR snapshot_month!=CAST(date_trunc('month',snapshot_month) AS DATE)
            OR snapshot_month<DATE '2025-01-01' OR snapshot_month>=DATE '2026-07-01' ''')
        zero('competitors: stable product-tier mapping', '''SELECT count(*) FROM (SELECT insurer,cover_name,count(DISTINCT cover_tier) n FROM competitor_quotes GROUP BY 1,2 HAVING n!=1)''')
        own=rows("SELECT count(*),count(DISTINCT quote_id),count(DISTINCT snapshot_month) FROM competitor_quotes WHERE insurer='Duck and Cover'")[0]
        check('competitors: complete own product panel',own==(18*panel*3*3,panel*3,18))
        zero('competitors: three own covers per collection', '''SELECT count(*) FROM (SELECT snapshot_month,quote_id,count(*) n,count(DISTINCT cover_tier) k
            FROM competitor_quotes WHERE insurer='Duck and Cover' GROUP BY 1,2 HAVING n!=3 OR k!=3)''')
        zero('competitors: no offers for failed attempts', '''SELECT count(*) FROM competitor_quotes q LEFT JOIN competitor_response_truth r
            ON q.snapshot_month=r.snapshot_month AND q.quote_id=r.quote_id AND q.insurer=r.insurer WHERE r.quote_id IS NULL OR NOT r.responded''')
        rules=json.loads((output/'competitor_rules.json').read_text())['rules']
        for rule in rules:
            insurer=rule['insurer']; products=rule['products']
            missing=scalar('''SELECT count(*) FROM (SELECT a.snapshot_month,a.quote_id,count(q.cover_name) n
                FROM competitor_response_truth a LEFT JOIN competitor_quotes q
                ON a.snapshot_month=q.snapshot_month AND a.quote_id=q.quote_id AND a.insurer=q.insurer
                WHERE a.insurer=? AND a.responded GROUP BY 1,2 HAVING n!=?)''',[insurer,len(products)])
            check(f'competitors: complete response products {insurer}',missing==0)
            for product in products:
                wrong=scalar('SELECT count(*) FROM competitor_quotes WHERE insurer=? AND cover_name=? AND cover_tier!=?',
                             [insurer,product['cover_name'],product['cover_tier']])
                check(f'competitors: catalog {product["cover_name"]}',wrong==0)
            violations=0
            attempted=rows('''SELECT a.reason,r.duck_age_months,r.breed,r.region FROM competitor_response_truth a
                JOIN competitor_risks r USING(risk_id) WHERE a.insurer=?''',[insurer])
            for reason,age,breed,region in attempted:
                expected=('age_ceiling' if rule['age_ceiling_months'] is not None and age>rule['age_ceiling_months'] else
                          'breed_exclusion' if breed in rule['excluded_breeds'] else
                          'region_exclusion' if region in rule['excluded_regions'] else None)
                if (expected is not None and reason!=expected) or (expected is None and reason not in ('offer_returned','timeout')):
                    violations+=1
            check(f'competitors: underwriting causes {insurer}',violations==0)
        check('demand: three product rows',scalar('SELECT count(*) FROM demand_evaluation')==n*3)
        zero('demand: complete quote product grain', '''SELECT count(*) FROM (SELECT quote_id,count(*) n,count(DISTINCT cover_level) covers,
            count(DISTINCT evaluation_split) splits FROM demand_evaluation GROUP BY 1 HAVING n!=3 OR covers!=3 OR splits!=1)''')
        zero('demand: targets and split chronology', '''SELECT count(*) FROM demand_evaluation d LEFT JOIN trading t USING(quote_id) WHERE
            t.quote_id IS NULL OR purchased!=CASE WHEN d.cover_level=t.cover_level_purchased THEN 1 ELSE 0 END OR
            d.evaluation_split!=CASE WHEN quote_datetime<TIMESTAMP '2026-01-01' THEN 'train'
                WHEN quote_datetime<TIMESTAMP '2026-04-01' THEN 'validation' ELSE 'out_of_time_test' END OR
            d.cover_level NOT IN ('Bronze','Silver','Gold')''')
        zero('demand: mutually exclusive purchased sum', '''SELECT count(*) FROM (SELECT t.quote_id,CAST(any_value(sold) AS INTEGER) sold,sum(purchased) p
            FROM trading t JOIN demand_evaluation d USING(quote_id) GROUP BY 1 HAVING sold!=p)''')
        zero('demand: finite binary probabilities', '''SELECT count(*) FROM demand_evaluation WHERE NOT isfinite(prediction_logistic)
            OR NOT isfinite(prediction_gbm) OR prediction_logistic NOT BETWEEN 0 AND 1 OR prediction_gbm NOT BETWEEN 0 AND 1''')
        selected=manifest['realized_scenario_quotes']
        check('scenarios: requested paired population',selected==min(manifest['parameters']['scenario_sample'],scalar("SELECT count(*) FROM trading WHERE quote_datetime>=TIMESTAMP '2026-04-01'")))
        check('scenarios: row count',scalar('SELECT count(*) FROM pricing_scenarios')==selected*3)
        zero('scenarios: same quote set and unique scenarios', '''SELECT count(*) FROM (SELECT quote_id,count(*) n,count(DISTINCT scenario) k
            FROM pricing_scenarios GROUP BY 1 HAVING n!=3 OR k!=3)''')
        zero('scenarios: out-of-time join', '''SELECT count(*) FROM pricing_scenarios s LEFT JOIN trading t USING(quote_id)
            WHERE t.quote_id IS NULL OR quote_datetime<TIMESTAMP '2026-04-01' OR scenario NOT IN ('base','price_up_10pct','price_down_10pct')''')
        for c in ('bronze','silver','gold'):
            zero(f'scenarios: rounded price multipliers {c}',f'''SELECT count(*) FROM pricing_scenarios s JOIN trading t USING(quote_id)
                WHERE s.premium_{c} != round(t.premium_{c}*CASE scenario WHEN 'base' THEN 1 WHEN 'price_up_10pct' THEN 1.1 ELSE .9 END,2)''')
            zero(f'scenarios: fixed risk cost {c}',f'''SELECT count(*) FROM pricing_scenarios s JOIN trading_truth t USING(quote_id) WHERE s.risk_cost_{c}!=t.risk_cost_{c}''')
        zero('scenarios: expenses and probabilities', '''SELECT count(*) FROM pricing_scenarios WHERE expense_if_sold!=20
            OR NOT isfinite(profit) OR probability_bronze<0 OR probability_silver<0 OR probability_gold<0
            OR NOT isfinite(probability_bronze+probability_silver+probability_gold)
            OR probability_bronze+probability_silver+probability_gold>1+1e-12''')
        zero('scenarios: independently recomputed expected profit', '''SELECT count(*) FROM pricing_scenarios WHERE abs(profit-(
            probability_bronze*(CAST(premium_bronze AS DOUBLE)-CAST(risk_cost_bronze AS DOUBLE)-20)+
            probability_silver*(CAST(premium_silver AS DOUBLE)-CAST(risk_cost_silver AS DOUBLE)-20)+
            probability_gold*(CAST(premium_gold AS DOUBLE)-CAST(risk_cost_gold AS DOUBLE)-20)))>1e-9''')
        con.sql('''SELECT s.*, -1.0-.5*coverage_preference+channel_intent+time_effect-elasticity*ln(CAST(premium_bronze AS DOUBLE)/reference_bronze) AS ub,
            -1.1+.3*coverage_preference+channel_intent+time_effect+.4*segment_effect-elasticity*ln(CAST(premium_silver AS DOUBLE)/reference_silver) AS us,
            -1.45+coverage_preference+channel_intent+time_effect+segment_effect-elasticity*ln(CAST(premium_gold AS DOUBLE)/reference_gold)
                -.7*(CAST(premium_gold AS DOUBLE)-CAST(premium_silver AS DOUBLE))/reference_silver AS ug
            FROM pricing_scenarios s JOIN trading_truth t USING(quote_id)''').create_view('scenario_reconstructed')
        zero('scenarios: latent re-scoring not fitted predictions', '''SELECT count(*) FROM scenario_reconstructed WHERE
            abs(probability_bronze-exp(ub)/(1+exp(ub)+exp(us)+exp(ug)))>1e-12 OR
            abs(probability_silver-exp(us)/(1+exp(ub)+exp(us)+exp(ug)))>1e-12 OR
            abs(probability_gold-exp(ug)/(1+exp(ub)+exp(us)+exp(ug)))>1e-12''')
        zero('scenarios: base matches trading truth', '''SELECT count(*) FROM pricing_scenarios s JOIN trading_truth t USING(quote_id) WHERE scenario='base' AND
            (abs(s.probability_bronze-t.probability_bronze)>1e-12 OR abs(s.probability_silver-t.probability_silver)>1e-12 OR abs(s.probability_gold-t.probability_gold)>1e-12)''')
        zero('competitors: canonical collection keys', """SELECT count(*) FROM competitor_response_truth
            WHERE quote_id!=risk_id||':'||comparison_site OR comparison_site NOT IN ('PondCompare','QuackQuote','WaddleMarket')
            OR snapshot_month!=CAST(date_trunc('month',snapshot_month) AS DATE)
            OR snapshot_month<DATE '2025-01-01' OR snapshot_month>=DATE '2026-07-01' """)
        changes=scalar('''WITH consecutive AS (SELECT premium,lag(premium) OVER
            (PARTITION BY quote_id,insurer,cover_name ORDER BY snapshot_month) previous FROM competitor_quotes)
            SELECT avg(abs(ln(CAST(premium AS DOUBLE)/CAST(previous AS DOUBLE)))) FROM consecutive WHERE previous IS NOT NULL''')
        check('statistical: persistent monthly competitor prices',changes<.08,float(changes),'expectation')
        zero('truth: AB eligibility and model versions', '''SELECT count(*) FROM trading JOIN trading_truth USING(quote_id)
            WHERE ab_eligible != (quote_datetime>=TIMESTAMP '2025-05-01' AND quote_datetime<TIMESTAMP '2025-07-01' AND channel!='Direct')
            OR (ab_treatment AND NOT ab_eligible) OR pricing_model != CASE
              WHEN quote_datetime>=TIMESTAMP '2025-09-01' THEN 'Value v2 · rollout'
              WHEN ab_treatment THEN 'Value v2 · B' WHEN ab_eligible THEN 'Balanced v1 · A' ELSE 'Balanced v1' END''')
        zero('truth: segment demand event', '''SELECT count(*) FROM trading JOIN trading_truth USING(quote_id)
            WHERE segment_effect != CASE WHEN quote_datetime>=TIMESTAMP '2026-04-01'
            AND region IN ('Marshlands','Lake District','Highlands') AND flock_size>=3 THEN .8 ELSE 0 END''')
        zero('traffic: hourly actual counts independently reconstructed', '''SELECT count(*) FROM traffic_expectations e
            LEFT JOIN (SELECT date_trunc('hour',quote_datetime) h,count(*) n FROM trading GROUP BY 1) t
            ON e.hour_start=t.h WHERE e.actual_quotes!=coalesce(t.n,0)''')
        check('traffic: expected count conservation',abs(scalar('SELECT sum(expected_quotes) FROM traffic_expectations')-n)<1e-6)
        check('trading: repeated duck population',scalar('SELECT count(DISTINCT risk_id) FROM trading')<n)
        for column in ('breed','region','channel'):
            ratio=scalar(f'SELECT max(n)::DOUBLE/min(n) FROM (SELECT "{column}",count(*) n FROM trading GROUP BY 1)')
            check(f'statistical: uneven {column} frequencies',ratio>1.8,float(ratio),'expectation')
        mdd=rows('''SELECT avg(CAST(mdd_applied AS INTEGER)) FILTER (WHERE flock_size=2),
            avg(CAST(mdd_applied AS INTEGER)) FILTER (WHERE flock_size>=4),
            count(*) FILTER (WHERE flock_size>1 AND NOT mdd_applied) FROM trading''')[0]
        check('statistical: flock-dependent non-guaranteed eligibility',mdd[1]>mdd[0] and mdd[2]>0,
              dict(two_duck_rate=mdd[0],four_plus_rate=mdd[1],eligible_household_without_discount=mdd[2]),'expectation')
        # Persist reference results and statistical expectations, separately from exact identities.
        accounting=con.sql('''SELECT count(*) quotes,count(DISTINCT risk_id) risks,count(*) FILTER (WHERE sold) sold,
            sum(written_premium)::DOUBLE written_premium,sum(expected_risk_cost)::DOUBLE expected_risk_cost,
            sum(written_premium-expected_risk_cost-20*CAST(sold AS INTEGER))::DOUBLE expected_accounting_profit FROM trading''').pl().row(0,named=True)
        scenario_metrics=con.sql('''SELECT scenario,count(*) quotes,sum(probability_bronze+probability_silver+probability_gold) expected_sales,
            sum(CAST(premium_bronze AS DOUBLE)*probability_bronze+CAST(premium_silver AS DOUBLE)*probability_silver+CAST(premium_gold AS DOUBLE)*probability_gold) expected_gwp,
            sum(profit) expected_profit FROM pricing_scenarios GROUP BY 1 ORDER BY 1''').pl().to_dicts()
        scenario_by_breed=con.sql('''SELECT t.breed,s.scenario,count(*) quotes,sum(profit) expected_profit,
            sum(probability_bronze+probability_silver+probability_gold) expected_sales FROM pricing_scenarios s JOIN trading t USING(quote_id) GROUP BY 1,2 ORDER BY 1,2''').pl().to_dicts()
        effect = con.sql('''SELECT corr(duck_age_months,risk_cost_silver) AS age_cost_correlation,
            quantile_cont(risk_cost_silver,.95)/quantile_cont(risk_cost_silver,.5) AS cost_p95_to_median,
            avg(CAST(channel='QuackQuote' AS INTEGER)) FILTER (WHERE quote_datetime>=TIMESTAMP '2025-11-01' AND quote_datetime<TIMESTAMP '2026-01-01') AS campaign_site_share,
            avg(CAST(channel='QuackQuote' AS INTEGER)) FILTER (WHERE quote_datetime<TIMESTAMP '2025-11-01' OR quote_datetime>=TIMESTAMP '2026-01-01') AS ordinary_site_share,
            avg(duck_age_months) FILTER (WHERE ab_eligible AND ab_treatment)-avg(duck_age_months) FILTER (WHERE ab_eligible AND NOT ab_treatment) AS ab_age_difference,
            stddev_pop(duck_age_months) FILTER (WHERE ab_eligible) AS ab_age_sd,
            avg(CAST(ab_treatment AS INTEGER)) FILTER (WHERE ab_eligible) AS ab_treatment_share,
            avg(CAST(premium_bronze AS DOUBLE)/(CAST(risk_cost_bronze AS DOUBLE)*1.43+32)) FILTER (WHERE ab_eligible AND ab_treatment AND duck_age_months<65) AS ab_b_price_index,
            avg(CAST(premium_bronze AS DOUBLE)/(CAST(risk_cost_bronze AS DOUBLE)*1.43+32)) FILTER (WHERE ab_eligible AND NOT ab_treatment AND duck_age_months<65) AS ab_a_price_index
            FROM trading JOIN trading_truth USING(quote_id)''').pl().row(0,named=True)
        segment=con.sql("""SELECT count(*) AS affected_quotes,
            avg(probability_gold) AS affected_gold_probability,avg(CAST(coalesce(cover_level_purchased='Gold',FALSE) AS INTEGER)) AS affected_observed_gold_rate,
            avg(probability_gold-exp(ug-segment_effect)/(1+exp(ub)+exp(us-.4*segment_effect)+exp(ug-segment_effect))) AS gold_probability_lift
            FROM latent_reconstructed WHERE segment_effect>0""").pl().row(0,named=True)
        monthly=con.sql("""SELECT strftime(hour_start,'%Y-%m') month_label,sum(actual_quotes)::BIGINT actual,
            sum(expected_quotes) expected FROM traffic_expectations GROUP BY 1 ORDER BY 1""").pl().to_dicts()
        check('statistical: monthly arrivals match growth and seasonality',all(abs(r['actual']-r['expected'])<8*np.sqrt(r['expected'])+20 for r in monthly),monthly,'expectation')
        signal=con.sql('''SELECT sum(actual_quotes) FILTER (WHERE hour_start>=TIMESTAMP '2026-02-11 12:00:00' AND hour_start<TIMESTAMP '2026-02-11 16:00:00')::BIGINT AS interruption_actual,
            sum(expected_quotes) FILTER (WHERE hour_start>=TIMESTAMP '2026-02-11 12:00:00' AND hour_start<TIMESTAMP '2026-02-11 16:00:00') AS interruption_expected,
            sum(actual_quotes) FILTER (WHERE hour_start>=TIMESTAMP '2026-04-01')/91.0/(sum(actual_quotes) FILTER (WHERE hour_start<TIMESTAMP '2025-04-01')/90.0) AS growth_daily_ratio,
            sum(actual_quotes) FILTER (WHERE hour(hour_start)=14)::DOUBLE/nullif(sum(actual_quotes) FILTER (WHERE hour(hour_start)=3),0) AS hour14_to_hour3
            FROM traffic_expectations''').pl().row(0,named=True)
        winners=con.sql('''WITH paired AS (SELECT quote_id,max(profit) FILTER (WHERE scenario='base') b,
            max(profit) FILTER (WHERE scenario='price_up_10pct') u,max(profit) FILTER (WHERE scenario='price_down_10pct') d FROM pricing_scenarios GROUP BY 1)
            SELECT avg(CAST(u>b AS INTEGER)) up_beats_base_share,avg(CAST(d>b AS INTEGER)) down_beats_base_share,avg(CAST(u>d AS INTEGER)) up_beats_down_share FROM paired''').pl().row(0,named=True)
        demand_signal=con.sql('''SELECT
            stddev_pop(ln(reference_silver/((CAST(risk_cost_silver AS DOUBLE)*1.42+42)*budget_factor))) AS observable_log_budget_sd,
            stddev_pop(ln(budget_factor)) AS hidden_log_budget_sd,
            stddev_pop(t.coverage_preference-r.coverage_preference) AS observable_preference_sd,
            stddev_pop(r.coverage_preference) AS hidden_preference_sd
            FROM trading q JOIN trading_truth t USING(quote_id) JOIN risk_truth r USING(risk_id)''').pl().row(0,named=True)
        check('statistical: correlated claims',effect['age_cost_correlation']>.4,effect['age_cost_correlation'],'expectation')
        check('statistical: skewed risk costs',effect['cost_p95_to_median']>1.6,effect['cost_p95_to_median'],'expectation')
        if n>=30_000:
            check('statistical: observable budget dominates hidden variation',
                  demand_signal['observable_log_budget_sd']>3*demand_signal['hidden_log_budget_sd'],demand_signal,'expectation')
            check('statistical: observable cover preference dominates hidden variation',
                  demand_signal['observable_preference_sd']>3*demand_signal['hidden_preference_sd'],demand_signal,'expectation')
            check('statistical: campaign channel shift',effect['campaign_site_share']>effect['ordinary_site_share']+.07,effect,'expectation')
            check('statistical: randomised AB balance',abs(effect['ab_age_difference'])/effect['ab_age_sd']<.08 and .47<effect['ab_treatment_share']<.53,effect,'expectation')
            check('statistical: AB pricing signal',effect['ab_b_price_index']<effect['ab_a_price_index']-.025,effect,'expectation')
            check('statistical: traffic growth/hour patterns',signal['growth_daily_ratio']>1.1 and signal['hour14_to_hour3']>3,signal,'expectation')
            check('statistical: short interruption arrivals',abs(signal['interruption_actual']-signal['interruption_expected'])<8*np.sqrt(signal['interruption_expected'])+10,signal,'expectation')
            check('statistical: segment demand signal',segment['gold_probability_lift']>.03,segment,'expectation')
            check('statistical: scenario tradeoffs',winners['up_beats_base_share']>.01 and winners['down_beats_base_share']>.01 and .01<winners['up_beats_down_share']<.99,winners,'expectation')
        reference=dict(accounting=accounting,scenarios=scenario_metrics,scenarios_by_breed=scenario_by_breed,
                       monthly_traffic=monthly,planted_effects=dict(**effect,**signal,**winners,**segment),demand_signal=demand_signal,
                       distinction='Accounting/schema/scoring checks are exact; planted distribution/signal checks use tolerances and are not promises of model/scenario superiority.')
        (output/'reference_results.json').write_text(json.dumps(reference,indent=2,allow_nan=False,default=json_default)+'\n')
        _validate_models(output,con,manifest,check)
    except Exception as error:
        (output/'validation.json').write_text(json.dumps(dict(passed=False,checks=checks,error=str(error)),indent=2,default=json_default)+'\n')
        raise
    finally:
        con.close()
    result=dict(passed=all(item['passed'] for item in checks),checks_run=len(checks),
                failed=[item for item in checks if not item['passed']],checks=checks)
    (output/'validation.json').write_text(json.dumps(result,indent=2,allow_nan=False,default=json_default)+'\n')
    if not result['passed']:
        raise AssertionError('Dataset validation failed: '+', '.join(item['check'] for item in result['failed']))
    return {k:v for k,v in result.items() if k!='checks'}


def _validate_models(output,con,manifest,check):
    import os
    os.environ.setdefault('LOKY_MAX_CPU_COUNT','1')
    import joblib
    from sklearn.linear_model import LogisticRegression
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import roc_auc_score,log_loss,brier_score_loss
    from threadpoolctl import threadpool_limits
    from .demand import FEATURES,NUMERIC,CATEGORICAL,VOCABULARIES,features
    config=json.loads((output/'model_configuration.json').read_text())
    check('models: explicit quote-time feature allowlist',tuple(config['feature_names'])==FEATURES)
    check('models: training split count',config['training_product_rows']==con.sql("SELECT count(*) FROM demand_evaluation WHERE evaluation_split='train'").fetchall()[0][0])
    means=con.sql('''SELECT avg(duck_age_months),avg(flock_size),avg(CAST(mdd_applied AS INTEGER)),
        avg(date_diff('month',DATE '2025-01-01',quote_datetime)),avg(isodow(quote_datetime)-1),avg(hour(quote_datetime)),
        avg(ln(CAST(premium_bronze AS DOUBLE))),avg(ln(CAST(premium_silver AS DOUBLE))),avg(ln(CAST(premium_gold AS DOUBLE))),
        avg(premium_silver/premium_bronze),avg(premium_gold/premium_silver),
        avg((ln(CAST(premium_bronze AS DOUBLE))+ln(CAST(premium_silver AS DOUBLE))+ln(CAST(premium_gold AS DOUBLE)))/3),
        avg((premium_bronze/premium_silver+1+premium_gold/premium_silver)/3)
        FROM trading WHERE quote_datetime<TIMESTAMP '2026-01-01' ''').fetchall()[0]
    check('models: independently checked training-only scaler',np.allclose(config['training_numeric_means'],means,rtol=1e-10,atol=1e-10))
    sample=con.sql('''SELECT * FROM (SELECT *,row_number() OVER (PARTITION BY CASE
        WHEN quote_datetime<TIMESTAMP '2026-01-01' THEN 0 WHEN quote_datetime<TIMESTAMP '2026-04-01' THEN 1 ELSE 2 END ORDER BY quote_id) AS rn
        FROM trading) WHERE rn<=100 ORDER BY quote_id''').pl()
    columns={name:sample[name].to_numpy() for name in sample.columns}
    prices=np.column_stack([np.rint(sample[f'premium_{c.lower()}'].cast(pl.Float64).to_numpy()*100).astype(np.int64) for c in COVERS])
    X,_=features(columns,prices)
    con.register('__sample_ids',sample.select('quote_id').to_arrow())
    stored=con.sql('''SELECT d.* FROM demand_evaluation d JOIN __sample_ids USING(quote_id)
        ORDER BY quote_id,CASE cover_level WHEN 'Bronze' THEN 0 WHEN 'Silver' THEN 1 ELSE 2 END''').pl()
    stats=json.loads((output/'model_evaluation.json').read_text())
    all_evaluation=con.sql('SELECT * FROM demand_evaluation').pl()
    with threadpool_limits(limits=1):
        for name,expected_type in [('logistic',LogisticRegression),('gbm',HistGradientBoostingClassifier)]:
            model=joblib.load(output/f'model_{name}.joblib')
            check(f'models: actual fitted {name}',isinstance(model.named_steps['classifier'],expected_type))
            if name=='logistic':
                check('models: fitted scaler training-row count',int(model.named_steps['preprocess'].named_transformers_['numeric'].n_samples_seen_)==config['training_product_rows'])
            else:
                baseline=float(np.asarray(model.named_steps['classifier']._baseline_prediction).ravel()[0])
                train_rate=con.sql("SELECT avg(purchased) FROM demand_evaluation WHERE evaluation_split='train'").fetchall()[0][0]
                check('models: GBM fitted training prior',np.isclose(1/(1+np.exp(-baseline)),train_rate,atol=1e-12))
            check(f'models: saved {name} probability replay',np.allclose(model.predict_proba(X)[:,1],stored[f'prediction_{name}'].to_numpy(),rtol=0,atol=1e-14))
            categories=model.named_steps['preprocess'].named_transformers_['categorical'].categories_
            for index,feature in enumerate(CATEGORICAL):
                actual=(list(COVERS) if feature=='cover_level' else [v[0] for v in con.sql(f'SELECT DISTINCT "{feature}" FROM trading WHERE quote_datetime<TIMESTAMP \'2026-01-01\'').fetchall()])
                lookup={v:i for i,v in enumerate(VOCABULARIES[feature])}
                expected=sorted(lookup[v] for v in actual)
                check(f'models: {name} training-only encoder {feature}',categories[index].tolist()==expected)
            # Exercise unknown categories without refitting either preprocessor.
            unknown=X[:3].copy();unknown[:,-6:]=999
            check(f'models: {name} unseen categories',np.isfinite(model.predict_proba(unknown)).all())
    for entry in stats:
        mask=(all_evaluation['evaluation_split'].to_numpy()==entry['split'])
        if entry['cover_level']!='all':mask&=all_evaluation['cover_level'].to_numpy()==entry['cover_level']
        y=all_evaluation['purchased'].to_numpy()[mask];p=all_evaluation[f'prediction_{entry["model"]}'].to_numpy()[mask]
        expected=dict(rows=len(y),observed_total=int(y.sum()),predicted_total=float(p.sum()),purchase_rate=float(y.mean()),
            roc_auc=float(roc_auc_score(y,p)) if len(np.unique(y))==2 else None,
            log_loss=float(log_loss(y,p,labels=[0,1])),brier_score=float(brier_score_loss(y,p)))
        check(f'models: reference statistics {entry["model"]}/{entry["split"]}/{entry["cover_level"]}',
              all(entry[k] is None if value is None else np.isclose(entry[k],value,rtol=1e-10,atol=1e-12) for k,value in expected.items()))

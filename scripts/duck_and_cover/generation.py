"""Vectorised market draws and bounded-batch public/truth Parquet output."""
import json
import numpy as np
import pyarrow as pa
from .schemas import (COVERS, SITES, TRADING, PANEL, OFFERS, TRUTH, RISK_TRUTH,
                      RESPONSES, SCENARIOS, EVENTS, TRAFFIC, Writer, write, pennies, scale_pennies)
from .market import ORIGIN, CHANNELS, ASSUMPTIONS, population, traffic, risk_costs, probabilities, events, observable_demand


def trading(output, n, rngs):
    risks = population(max(100,n*65//100),rngs['risks'],'D')
    timestamp, channel, expectation = traffic(n,rngs['traffic'])
    idx = rngs['traffic'].integers(0,len(risks['risk_id']),n)
    months = timestamp.astype('datetime64[M]').astype(int)-ORIGIN.astype('datetime64[M]').astype(int)
    age = risks['age'][idx]+months
    costs = risk_costs(risks,idx,age)
    pricing = rngs['pricing']
    ab = (timestamp>=np.datetime64('2025-05-01'))&(timestamp<np.datetime64('2025-07-01'))&(channel!=0)
    treatment = ab & (pricing.random(n)<.5)
    rollout = timestamp>=np.datetime64('2025-09-01')
    version = np.full(n,'Balanced v1',dtype=object)
    version[ab] = 'Balanced v1 · A'
    version[treatment] = 'Value v2 · B'
    version[rollout] = 'Value v2 · rollout'
    new = treatment|rollout
    adjustment = np.where(new,np.where(age<65,.95,1.015),1.)
    gross = pennies((costs/100*1.43+np.array([32,42,55]))
                    * adjustment[:,None]*np.array([.98,1.,1.015,.99])[channel,None]
                    *pricing.lognormal(0,.025,n)[:,None])
    mdd = risks['mdd_eligible'][idx]
    prices = np.where(mdd[:,None],scale_pennies(gross,90),gross)
    budget, preference = observable_demand(age,risks['breed_code'][idx],risks['region_code'][idx],
                                           risks['flock_size'][idx])
    reference = ((costs/100*1.42+np.array([32,42,55]))
                 *(budget*risks['budget_factor'][idx])[:,None])
    campaign = (timestamp>=np.datetime64('2025-11-01'))&(timestamp<np.datetime64('2026-01-01'))&(channel==2)
    rural_flock = np.isin(risks['region_code'][idx],[0,3,6])&(risks['flock_size'][idx]>=3)
    demand = ASSUMPTIONS['observable_demand']
    context = dict(reference=reference,
                   elasticity=(risks['elasticity_trait'][idx]+demand['elasticity_comparison_uplift']*(channel!=0)
                               +demand['elasticity_young_uplift']*(age<demand['elasticity_young_age_limit'])
                               +np.array(demand['elasticity_breed'])[risks['breed_code'][idx]]),
                   coverage_preference=preference+risks['coverage_preference'][idx],
                   channel_intent=np.array([.25,-.05,-.10,-.15])[channel]+.4*campaign,
                   time_effect=.13*np.sin(2*np.pi*months/12),
                   segment_effect=.8*((timestamp>=np.datetime64('2026-04-01'))&rural_flock))
    probs = probabilities(prices,context)
    uniform = rngs['outcomes'].random(n)
    choice = (uniform[:,None]>=np.cumsum(probs,axis=1)).sum(axis=1)
    sold = choice<3
    purchased = np.array(COVERS,dtype=object)[np.minimum(choice,2)]
    purchased[~sold] = None
    inception = timestamp.astype('datetime64[D]') + rngs['outcomes'].integers(0,29,n).astype('timedelta64[D]')
    columns = dict(quote_id=np.array([f'Q{i:09d}' for i in range(n)]),risk_id=risks['risk_id'][idx],
                   quote_datetime=timestamp,channel=np.array(CHANNELS)[channel],duck_age_months=age,
                   breed=risks['breed'][idx],region=risks['region'][idx],sex=risks['sex'][idx],
                   flock_size=risks['flock_size'][idx],mdd_applied=mdd,pricing_model=version,
                   sold=sold,cover_level_purchased=purchased,
                   inception_date=pa.array(inception,mask=~sold,type=pa.date32()),
                   written_premium=np.where(sold,prices[np.arange(n),np.minimum(choice,2)],0),
                   expected_risk_cost=np.where(sold,costs[np.arange(n),np.minimum(choice,2)],0))
    columns.update({f'premium_{c.lower()}':prices[:,i] for i,c in enumerate(COVERS)})
    write(output/'trading.parquet',TRADING,columns)
    truth = dict(quote_id=columns['quote_id'],probability_no_sale=1-probs.sum(axis=1),
                 outcome_uniform=uniform,ab_eligible=ab,ab_treatment=treatment)
    for i,c in enumerate(COVERS):
        truth.update({f'probability_{c.lower()}':probs[:,i],f'risk_cost_{c.lower()}':costs[:,i],
                      f'undiscounted_premium_{c.lower()}':gross[:,i],f'reference_{c.lower()}':reference[:,i]})
    truth.update({key:context[key] for key in ('elasticity','coverage_preference','channel_intent','time_effect','segment_effect')})
    write(output/'trading_truth.parquet',TRUTH,truth)
    risk_truth = {key:risks[key] for key in ('risk_id','breed','region','sex','flock_size','mdd_eligible','frailty','budget_factor','elasticity_trait','coverage_preference')}
    risk_truth['age_at_origin_months']=risks['age']
    write(output/'risk_truth.parquet',RISK_TRUTH,risk_truth)
    write(output/'traffic_expectations.parquet',TRAFFIC,expectation)
    return columns,prices,costs,context,choice


def competitor_catalog():
    names = ['Duck and Cover','FeatherSure','BillShield','PondProtect','QuackAssure','ReedMutual','MarshGuard','DrakeDirect','WingWise','DownCover']
    tiers = [[1,2,3],[1,2,3],[1,1,3],[2,2],[1,2,3,3],[2,3],[1,2],[1],[1,2,3],[1,2,3]]
    age_limits = [None,156,120,180,96,150,132,108,168,144]
    rules=[]
    for i,name in enumerate(names):
        products = [{'cover_name':COVERS[j] if i==0 else f'{name} {("Essential","Select","Premier","Elite")[j]}',
                     'cover_tier':tier,'product_factor':1+.025*j if i else 1.} for j,tier in enumerate(tiers[i])]
        rules.append(dict(insurer=name,products=products,age_ceiling_months=age_limits[i],
                          excluded_breeds=['Muscovy'] if i in (2,5,7) else (['Call'] if i==4 else []),
                          excluded_regions=['Highlands'] if i in (1,6) else (['Greater London'] if i==3 else []),
                          price_factor=1. if i==0 else .83+.045*i,
                          age_slope=0. if i==0 else (i%3-1)*.12,
                          timeout_probability=0. if i==0 else .012+.002*(i%3)))
    return rules


def competitors(output,n,rngs):
    panel=population(n,rngs['panel'],'P')
    write(output/'competitor_risks.parquet',PANEL,dict(risk_id=panel['risk_id'],duck_age_months=panel['age'],
          breed=panel['breed'],region=panel['region'],sex=panel['sex'],flock_size=panel['flock_size'],mdd_eligible=panel['mdd_eligible']))
    rules=competitor_catalog()
    (output/'competitor_rules.json').write_text(json.dumps(dict(
        rules=rules,site_factors=dict(zip(SITES,[1.,1.01,.985])),
        month_inflation_factor=1.004,feathersure_reprice=dict(month='2025-10-01',factor=1.12),
        own_rollout=dict(month='2025-09-01',factor=.97),
        fixed_panel=True,nonresponse_priority=['age_ceiling','breed_exclusion','region_exclusion','timeout'],
        persistent_log_price_sd=.02,monthly_ar1=.90,monthly_innovation_sd=.006),indent=2)+'\n')
    costs=risk_costs(panel,np.arange(n),panel['age'])/100
    noise=rngs['competitors'].normal(0,.02,(n,10))
    with Writer(output/'competitor_quotes.parquet',OFFERS) as offers, Writer(output/'competitor_response_truth.parquet',RESPONSES) as attempts:
        for month in range(18):
            snapshot=(ORIGIN.astype('datetime64[M]')+np.timedelta64(month,'M')).astype('datetime64[D]')
            noise=.9*noise+rngs['competitors'].normal(0,.006,(n,10))
            for site_id,site in enumerate(SITES):
                quote_id=np.array([f'{risk}:{site}' for risk in panel['risk_id']])
                for insurer_id,rule in enumerate(rules):
                    reason=np.full(n,'offer_returned',dtype=object)
                    if insurer_id:
                        reason[rngs['failures'].random(n)<rule['timeout_probability']]='timeout'
                        reason[np.isin(panel['region'],rule['excluded_regions'])]='region_exclusion'
                        reason[np.isin(panel['breed'],rule['excluded_breeds'])]='breed_exclusion'
                        reason[panel['age']>rule['age_ceiling_months']]='age_ceiling'
                    responded=reason=='offer_returned'
                    attempts.write(dict(snapshot_month=np.repeat(snapshot,n),quote_id=quote_id,risk_id=panel['risk_id'],
                        comparison_site=np.repeat(site,n),insurer=np.repeat(rule['insurer'],n),responded=responded,reason=reason))
                    selected=np.flatnonzero(responded)
                    for product in rule['products']:
                        tier=product['cover_tier']-1
                        factor=rule['price_factor']*product['product_factor']*(1.004**month)*[1.,1.01,.985][site_id]
                        factor*=1.12 if insurer_id==1 and month>=9 else 1.
                        factor*=.97 if insurer_id==0 and month>=8 else 1.
                        gross=pennies((costs[:,tier]*1.43+[32,42,55][tier])*factor
                            *np.exp(noise[:,insurer_id]+rule['age_slope']*(panel['age']/100-.5)))
                        price=np.where(panel['mdd_eligible'],scale_pennies(gross,90),gross)
                        offers.write(dict(snapshot_month=np.repeat(snapshot,len(selected)),quote_id=quote_id[selected],
                            risk_id=panel['risk_id'][selected],comparison_site=np.repeat(site,len(selected)),
                            insurer=np.repeat(rule['insurer'],len(selected)),cover_name=np.repeat(product['cover_name'],len(selected)),
                            cover_tier=np.repeat(product['cover_tier'],len(selected)),premium=price[selected]))
    return rules


def scenarios(output,trading_columns,prices,costs,context,n,rng):
    oot=np.flatnonzero(trading_columns['quote_datetime']>=np.datetime64('2026-04-01'))
    chosen=np.sort(rng.choice(oot,min(n,len(oot)),replace=False))
    selected_context={key:value[chosen] for key,value in context.items()}
    with Writer(output/'pricing_scenarios.parquet',SCENARIOS) as writer:
        for label,percent in [('base',100),('price_up_10pct',110),('price_down_10pct',90)]:
            offer=scale_pennies(prices[chosen],percent)
            probs=probabilities(offer,selected_context)
            columns=dict(quote_id=trading_columns['quote_id'][chosen],scenario=np.repeat(label,len(chosen)),
                         expense_if_sold=np.repeat(2000,len(chosen)),
                         profit=np.sum(probs*(offer-costs[chosen]-2000)/100,axis=1))
            for i,c in enumerate(COVERS):
                columns.update({f'premium_{c.lower()}':offer[:,i],f'probability_{c.lower()}':probs[:,i],
                                f'risk_cost_{c.lower()}':costs[chosen,i]})
            writer.write(columns)
    return len(chosen)


def write_events(output):
    rows=events()
    columns={key:[] for key in EVENTS.names}
    for event in rows:
        for key,value in zip(EVENTS.names,event):
            columns[key].append(np.datetime64(value,'us').astype(object) if 'datetime' in key and value is not None else value)
    write(output/'events.parquet',EVENTS,columns)

"""Shared correlated risk, claims, pricing and complete-offer choice process."""
import numpy as np
from .schemas import BREEDS, REGIONS, COVERS, pennies, scale_pennies

ORIGIN = np.datetime64('2025-01-01', 'D')
END = np.datetime64('2026-07-01', 'D')
CHANNELS = ('Direct', 'PondCompare', 'QuackQuote', 'WaddleMarket')
STREAM_NAMES = ('risks', 'traffic', 'pricing', 'outcomes', 'failures', 'panel', 'competitors', 'scenarios', 'models')
ASSUMPTIONS = {
    'origin': '2025-01-01', 'end_exclusive': '2026-07-01', 'currency': 'GBP',
    'rounding': 'positive monetary values half-up to pennies; integer percent scaling half-up',
    'mdd_percent': 10, 'expense_if_sold': 20,
    'cover_cost_multipliers': [.65, 1., 1.55],
    'choice_intercepts': [-1.0, -1.1, -1.45], 'preference_multipliers': [-.5, .3, 1.],
    'upgrade_penalty': .7,
    'choice_formula': 'u_c = intercept_c + preference_multiplier_c*preference + intent + time_effect + segment_effect*upgrade_multiplier_c - elasticity*log(price_c/reference_c); Gold additionally subtracts .7*(Gold-Silver)/reference_Silver. p_c=exp(u_c)/(1+sum(exp(u))); outside=1/(1+sum(exp(u))).',
    'segment_upgrade_multipliers': [0., .4, 1.],
    'observable_demand': {
        'log_budget_age': [.30, 48., 30.],  # coefficient, centre, tanh scale (months)
        'log_budget_breed': [0., .12, -.16, .20, -.22, .08],
        'log_budget_region': [-.08, .16, .02, .10, 0., .06, -.12],
        'log_budget_log_flock': .12,
        'preference_intercept': -.35,
        'preference_age': [.75, 60., 35.],
        'preference_breed': [0., .35, -.35, .55, -.45, .15],
        'preference_region': [.05, .25, -.10, .35, 0., .10, -.15],
        'preference_log_flock': .45,
        'elasticity_comparison_uplift': 1.7,
        'elasticity_young_uplift': 1.8, 'elasticity_young_age_limit': 36,
        'elasticity_breed': [0., 0., 1., 0., 1., 0.],
        'category_order': {'breed': list(BREEDS), 'region': list(REGIONS)},
    },
    'hidden_demand': {'log_budget_sd': .055, 'log_elasticity_mean': .9,
                      'log_elasticity_sd': .12, 'elasticity_clip': [1.3, 6.5],
                      'coverage_preference_sd': .18},
    'interpretation': 'Probabilities target each product in the actual complete three-cover choice set; independent fitted binary probabilities are not joint choice distributions.',
}

def streams(seed):
    return {name: np.random.default_rng(child) for name, child in zip(STREAM_NAMES, np.random.SeedSequence(seed).spawn(len(STREAM_NAMES)))}

def population(n, rng, prefix):
    region = rng.choice(7, n, p=[.24,.20,.15,.14,.12,.10,.05])
    breed_weights = np.tile([.40,.25,.15,.09,.07,.04], (n,1))
    rural = np.isin(region, [0,3,6])
    breed_weights[rural,2] *= 1.7
    breed_weights[region == 1,1] *= 1.5
    breed_weights /= breed_weights.sum(axis=1,keepdims=True)
    breed = (rng.random(n)[:,None] > np.cumsum(breed_weights,axis=1)).sum(axis=1)
    age = np.clip(np.floor(rng.gamma(2.1, 22, n) + breed*2), 1, 180).astype(np.int32)
    flock = np.clip(1 + rng.negative_binomial(1.3, np.where(rural,.43,.70), n),1,35).astype(np.int32)
    eligible = (flock > 1) & (rng.random(n) < (1 - np.exp(-.38*(flock-1))))
    return dict(risk_id=np.array([f'{prefix}{i:07d}' for i in range(n)]), age=age, breed_code=breed,
                breed=np.array(BREEDS)[breed], region_code=region, region=np.array(REGIONS)[region],
                sex=np.where(rng.random(n)<.51,'Male','Female'), flock_size=flock, mdd_eligible=eligible,
                frailty=rng.lognormal(-.025,.23,n),
                budget_factor=np.exp(rng.normal(0,ASSUMPTIONS['hidden_demand']['log_budget_sd'],n)),
                elasticity_trait=np.clip(rng.lognormal(ASSUMPTIONS['hidden_demand']['log_elasticity_mean'],
                                                      ASSUMPTIONS['hidden_demand']['log_elasticity_sd'],n),
                                         *ASSUMPTIONS['hidden_demand']['elasticity_clip']),
                coverage_preference=rng.normal(0,ASSUMPTIONS['hidden_demand']['coverage_preference_sd'],n))

def observable_demand(age, breed, region, flock):
    """Quote-time willingness to pay and upgrade appetite, separate from claims cost.

    Age effects saturate rather than exploding for the oldest ducks. Larger flocks
    and demographic preferences change demand even when prices track claims cost.
    Individual residuals are added separately; these values are never model inputs.
    """
    coefficients = ASSUMPTIONS['observable_demand']
    def age_effect(name):
        weight, centre, scale = coefficients[name]
        return weight*np.tanh((np.asarray(age)-centre)/scale)
    log_budget = (age_effect('log_budget_age')
                  +np.array(coefficients['log_budget_breed'])[breed]
                  +np.array(coefficients['log_budget_region'])[region]
                  +coefficients['log_budget_log_flock']*np.log(flock))
    preference = (coefficients['preference_intercept']+age_effect('preference_age')
                  +np.array(coefficients['preference_breed'])[breed]
                  +np.array(coefficients['preference_region'])[region]
                  +coefficients['preference_log_flock']*np.log(flock))
    return np.exp(log_budget), preference

def risk_costs(risks, indices, age):
    breed = risks['breed_code'][indices]
    region = risks['region_code'][indices]
    base = 38*np.exp(.007*age + .38*(age/100)**2 + np.array([.05,.15,-.08,.38,-.10,.20])[breed]
                     +np.array([.15,.10,.05,.23,0.,.12,-.03])[region]
                     + .06*(risks['sex'][indices]=='Male') + .025*np.log(risks['flock_size'][indices])
                     + .25*((breed==3)&(age>80))) * risks['frailty'][indices]
    return pennies(base[:,None]*np.array([.65,1.,1.55]))

def probabilities(prices, context):
    prices = np.asarray(prices, dtype=float)/100
    reference = np.asarray(context['reference'])
    utility = (np.array(ASSUMPTIONS['choice_intercepts'])
               + context['coverage_preference'][:,None]*np.array(ASSUMPTIONS['preference_multipliers'])
               + (context['channel_intent']+context['time_effect'])[:,None]
               + context['segment_effect'][:,None]*np.array([0.,.4,1.])
               - context['elasticity'][:,None]*np.log(prices/reference))
    utility[:,2] -= .7*(prices[:,2]-prices[:,1])/reference[:,1]
    # Stable softmax including the zero-utility outside option.
    normalizer = np.maximum(0,utility.max(axis=1))
    exponent = np.exp(utility-normalizer[:,None])
    return exponent/(np.exp(-normalizer)+exponent.sum(axis=1))[:,None]

def traffic(n, rng):
    days = np.arange(ORIGIN, END, dtype='datetime64[D]')
    day_index = np.repeat(np.arange(len(days)),24)
    hours = np.tile(np.arange(24),len(days))
    weekday = ((days.astype(int)+3)%7)[day_index]
    rate = (np.exp(.0009*day_index)*(1+.13*np.sin(2*np.pi*day_index/365))
            *np.array([1.12,1.15,1.1,1.05,1.08,.8,.7])[weekday]
            *(.12+np.exp(-((hours-13)/5)**2)+.6*np.exp(-((hours-20)/3)**2)))
    hour_times = days[day_index].astype('datetime64[h]') + hours.astype('timedelta64[h]')
    interruption = (hour_times>=np.datetime64('2026-02-11T12'))&(hour_times<np.datetime64('2026-02-11T16'))
    rate[interruption] *= .03
    weights = rate/rate.sum()
    selected = rng.choice(len(weights),n,p=weights)
    timestamps = hour_times[selected].astype('datetime64[us]') + rng.integers(0,3_600_000_000,n).astype('timedelta64[us]')
    timestamps.sort()
    campaign = (timestamps>=np.datetime64('2025-11-01'))&(timestamps<np.datetime64('2026-01-01'))
    channel_p = np.tile([.40,.28,.21,.11],(n,1))
    channel_p[campaign,2] += .22
    channel_p /= channel_p.sum(axis=1,keepdims=True)
    channels = (rng.random(n)[:,None]>np.cumsum(channel_p,axis=1)).sum(axis=1)
    actual = np.bincount(((timestamps.astype('datetime64[h]')-ORIGIN.astype('datetime64[h]')).astype(int)),minlength=len(weights))
    return timestamps, channels, dict(hour_start=hour_times.astype('datetime64[us]'),expected_quotes=n*weights,actual_quotes=actual)

def events():
    return [
      ('pricing_ab','2025-05-01','2025-07-01','pricing_experiment','Randomised pricing A/B',
       'Comparison-site traffic independently assigned Balanced v1 A or Value v2 B, approximately 50/50.','Comparison sites'),
      ('rollout','2025-09-01',None,'pricing_rollout','Value v2 rollout','Value v2 pricing deployed across channels.','All quotes'),
      ('campaign','2025-11-01','2026-01-01','channel_campaign','QuackQuote campaign','Extra QuackQuote acquisition traffic and higher purchase intent.','QuackQuote'),
      ('demand_shift','2026-04-01',None,'segment_demand','Rural flock cover preference shift','Higher Gold utility for rural multiple-duck households; affects out-of-time test.','Marshlands/Lake District/Highlands and flock_size >= 3'),
      ('interruption','2026-02-11T12:00:00','2026-02-11T16:00:00','traffic_interruption','Short quote-traffic interruption','Expected hourly arrivals multiplied by 0.03, not a complete data-loss interval.','All channels'),
      ('competitor_reprice','2025-10-01',None,'competitor_repricing','FeatherSure repricing','FeatherSure increases offers by 12%; underlying appetite remains unchanged.','FeatherSure'),
    ]

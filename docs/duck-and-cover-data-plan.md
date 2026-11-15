# Duck and Cover synthetic dataset suite

Status: agreed and implemented 14 November 2026.

## Goal and deliverables

Generate four related, reproducible dataset families for Duck and Cover, an
individual-duck insurer. The primary deliverables are datasets and the code to
generate them, plus supporting truth/events, documentation and validation.

Do not build dashboards, add model-evaluation displays or modify DuckNDash
analytical/plot functionality. We will subsequently build against these data and
record capability gaps/friction. Preserve local edits, existing fixtures and demo.
Write new outputs under data/duck_and_cover/.

Use a coherent synthetic market: correlated risk factors determine claims costs,
insurers apply differing strategies, and customer choices respond to complete
three-cover offers. Avoid independently uniform columns.

## 1. Trading

File: trading.parquet. Grain: one quote attempt offering Bronze, Silver and Gold.

| Column | Type | Meaning |
|---|---|---|
| quote_id | string | Unique quote attempt |
| risk_id | string | Duck identifier; repeats allowed |
| quote_datetime | timestamp | Quote time; sale attributed here |
| channel | string | Direct or one of three comparison sites |
| duck_age_months | integer | Age at quote |
| breed | string | Duck breed |
| region | string | Geographic region |
| sex | string | Duck sex |
| flock_size | integer | Household ducks including this duck |
| mdd_applied | boolean | Multi-duck discount applied |
| pricing_model | string | Descriptive version, including A/B variants |
| premium_bronze | decimal(18,2) | Final annual price |
| premium_silver | decimal(18,2) | Final annual price |
| premium_gold | decimal(18,2) | Final annual price |
| sold | boolean | Any cover purchased |
| cover_level_purchased | nullable string | Purchased cover |
| inception_date | nullable date | Policy start |
| written_premium | decimal(18,2) | Purchased cover price, otherwise zero |
| expected_risk_cost | decimal(18,2) | Purchased cover's annual claims estimate, otherwise zero |

- Default 300,000 quotes, 1 January 2025 through 30 June 2026, timezone-free timestamps.
- Uneven breed/region/channel frequencies, plausible ages, right-skewed flock
  sizes and correlated factors. Persist risk characteristics across repeat quotes;
  advance age appropriately.
- Nonlinear claims costs and positively skewed prices; Bronze < Silver < Gold.
- Fixed 10% MDD, impossible for flock_size=1. Larger flocks increase eligibility
  likelihood but do not guarantee another duck is insured with us. All prices
  already include the discount.
- Generate mutually exclusive no-sale/Bronze/Silver/Gold outcomes.
- Sold inception is quote date through 28 days later. Unsold purchased fields are
  null; written_premium and expected_risk_cost are zero.
- No previous claims, excess, expense, experiment ID or arm fields in trading.
- Include weekday/hour patterns, seasonality and growth. Plant a randomised
  pricing A/B period, rollout, channel campaign, segment demand change and short
  traffic interruption. A/B assignment is independent of risk within eligible traffic.
- Keep latent probabilities and all-cover costs in separate truth outputs.

## 2. Competitor monitoring

### Fixed panel: competitor_risks.parquet

Exactly 3,000 risks. Columns: risk_id, duck_age_months, breed, region, sex,
flock_size, mdd_eligible, following trading definitions.

Use the same correlated population. Submitted attributes stay fixed across
monthly collections: this is a repeated test panel, not an ageing customer cohort.

### Offers: competitor_quotes.parquet

| Column | Type | Meaning |
|---|---|---|
| snapshot_month | date | Month start |
| quote_id | string | Stable risk/site combination across months |
| risk_id | string | Panel join key |
| comparison_site | string | One of three sites |
| insurer | string | Duck and Cover or one of nine fictional competitors |
| cover_name | string | Insurer's own product name |
| cover_tier | integer | 1 comparable to Bronze, 2 Silver, 3 Gold |
| premium | decimal(18,2) | Final annual offer |

- Grain: month x risk x site x insurer x cover_name.
- All 3,000 risks collected on every site monthly over the same 18 months.
- Duck and Cover always returns all three covers for every risk/site/month.
- Competitors have different product counts, multiple products per tier or tier
  gaps, with stable product-tier mappings.
- Persistent insurer appetites: age ceilings and selected breed/region exclusions.
  Add occasional random timeouts/no-quotes, site pricing differences and repricing.
- Nonresponses produce no offer rows, not null-price/status placeholders. Record
  attempt failures and underwriting causes separately in truth outputs.
- Prices remain correlated across months, not independently redrawn.

## 3. Demand-model evaluation

File: demand_evaluation.parquet. Grain: quote x cover, exactly three rows per
trading quote. Probabilities target purchasing that cover from the actual
three-cover offer, not conversion if offered alone.

| Column | Type | Meaning |
|---|---|---|
| quote_id | string | Trading join key |
| cover_level | string | Bronze, Silver or Gold |
| evaluation_split | string | Train, validation or out-of-time test |
| purchased | integer | 1 if this product purchased, otherwise 0 |
| prediction_logistic | float64 | Logistic regression purchase probability |
| prediction_gbm | float64 | Binary-logistic GBM purchase probability |

- Sum(purchased) per quote equals trading sold. All three rows share a split.
- First 12 months train, next three validate, final three test.
- Fit actual LogisticRegression and HistGradientBoostingClassifier models using
  scikit-learn, training-only preprocessing and deterministic seeds.
- Add scikit-learn in a generation/test dependency group, not runtime dependencies.
  Preserve existing runtime versions.
- Use quote-time risk details, product identity, all offered prices and price
  relationships. Exclude outcomes, inception, written premium and outcome-dependent
  risk costs; do not expose latent truth as a feature.
- Use appropriate scaling/categorical encoding and handle unseen categories.
- Retain fitted binary probabilities; independent product predictions need not
  sum to a coherent choice distribution. Document this limitation.
- Nonlinear latent choice creates opportunities to examine calibration,
  discrimination, interactions and drift without guaranteeing GBM superiority.
- Produce reference model/split counts, purchase rates, ROC AUC, log loss, Brier
  scores and observed/predicted totals as artifacts, not plotting features.

## 4. Offline pricing scenarios

File: pricing_scenarios.parquet. Grain: quote x scenario, wide three-cover offer.
Deterministically sample up to 30,000 out-of-time trading quotes, identical across
the three scenarios.

| Column(s) | Type | Meaning |
|---|---|---|
| quote_id | string | Trading join key |
| scenario | string | base, price_up_10pct, price_down_10pct |
| premium_bronze/silver/gold | decimal(18,2) | Scenario offer prices |
| probability_bronze/silver/gold | float64 | Mutually exclusive purchase probabilities |
| risk_cost_bronze/silver/gold | decimal(18,2) | Claims costs conditional on purchase |
| expense_if_sold | decimal(18,2) | Per-policy acquisition/servicing expense |
| profit | float64 | Expected in-year profit for complete offer |

- Base prices equal trading; alternatives multiply all prices by 1.10/0.90 and
  round to pennies before scoring.
- Recalculate joint choices using the same latent process as trading, not model
  predictions or mechanically scaled probabilities. Sum probabilities <= 1;
  remainder is no sale.
- Risk costs and expense do not change across scenarios. Default expense is £20.
- No LTV or counterfactual observed sales. Store profit as probability-weighted
  expected profit, not profit conditional on purchase.

```text
expected_sales = sum(probability_cover)
expected_gwp = sum(premium_cover * probability_cover)
profit = sum(probability_cover * (premium_cover - risk_cost_cover - expense_if_sold))
```

Expected sales/GWP are derivable from components. Generate credible volume/margin
trade-offs and segment differences, not a universal scenario winner.

## Generation, truth and validation

### Implementation

- Entry point scripts/generate_duck_and_cover.py with seed, output directory,
  trading-row and scenario-sample options. Default seed 42; fixed default panel
  size 3,000 with three sites.
- Independent seeded streams for risks, traffic, pricing, outcomes and failures.
- Keep fixtures.py and existing outputs unchanged. Add small test profiles using
  the same process. Write manageable Parquet batches with explicit Arrow schemas;
  do not introduce pandas processing.
- Manifest records seed, parameters, versions, schemas, range, row counts,
  model configuration and reproduction command.

### Supporting artifacts

- events.parquet: event_id, event_datetime, nullable event_end_datetime, event_type,
  label, description and affected_segment.
- Separate keyed truth outputs: latent probabilities/costs, demand assumptions,
  competitor rules and response failures.
- Reference results: accounting totals, scenario metrics, evaluation statistics
  and planted effects. Distinguish exact identities from statistical expectations.
- Document joins and multiplicity hazards: scenario/product rows are not separate
  underlying quotes.

### Acceptance

- Check keys, row grains, joins, null rules, positive finite prices, cover ordering,
  MDD, purchased targets, written premium/cost identities and inception limits.
- Check three Duck and Cover products per panel risk/site/month, stable IDs/tiers.
- Check split chronology, bounds, training-only preprocessing and no truth/outcome
  leakage. Check scenario pairing, price multipliers, probability sums, fixed costs
  and independently recomputed profit.
- Check reproducibility within a fixed environment, non-uniform distributions,
  correlations, temporal patterns and underwriting missingness.
- Use tolerances for planted statistical effects; do not require model/scenario
  superiority in every sample or segment.
- Run project and generator tests. Generate and validate the full default suite.
- Update schema docs and handoff with output locations, counts, commands and
  validation results. No dashboards or DuckNDash engine/display changes.


## Completion

Implemented scripts/generate_duck_and_cover.py and its data-only helpers, explicit
Arrow schemas, independent seeded market streams, real sklearn training pipelines,
truth/events/reference outputs, validation and full-content comparison. The full
default suite is generated under data/duck_and_cover/: 300,000 trading quotes,
3,000 fixed panel risks, 3,833,072 competitor offers, 900,000 demand rows and
90,000 scenario rows. All 209 output checks pass; the full suite was independently
reproduced with matching data/model/report content. All 109 project/generator tests
pass with the optional generation group. Existing runtime versions, DuckNDash
engine/displays, demo and fixtures were preserved. See duck-and-cover-data.md and
HANDOFF.md for schemas, exact output paths and reproduction commands. Dashboard
construction and battle testing remain subsequent work.

### Follow-up: observable demand signal

After reviewing weak model discrimination, the author requested more signal in
observable quote-time factors. Implemented separate age/breed/region/flock budget
and cover-preference effects, more observable price-sensitivity differences and
smaller hidden residuals. Model features/configurations, prices, costs, traffic,
competitor process and random-choice mechanism were retained. Regenerated and
independently reproduced the full suite: 211 validation checks and 110 tests pass.
OOT pooled product AUC is now 0.6169 (logistic) / 0.6501 (GBM), versus 0.5630 /
0.5708 previously. Current coefficients and measured results are documented in
duck-and-cover-data.md and HANDOFF.md; the original completion figures above are
historical.

# Duck and Cover synthetic data

This is a data-only, reproducible market for an individual-duck insurer. The
existing demo fixtures, dashboards and DuckNDash engine/display code are unchanged.
All default outputs are under `data/duck_and_cover/` (about 109 MiB in this run).
Amounts are annual GBP; timestamps are timezone-free synthetic business time.

## Generate, validate and test

```sh
uv sync --locked --group generation
uv run --locked --group generation python scripts/generate_duck_and_cover.py
uv run --locked --group generation python scripts/generate_duck_and_cover.py --validate-only
uv run --locked --group dashboard --group generation python -m unittest discover -s tests
```

Defaults: seed 42, 300,000 trading rows, a fixed panel of 3,000 risks, 18 months
(1 January 2025 through 30 June 2026), three comparison sites, and up to 30,000
out-of-time scenario quotes. Repeat into a new directory, or pass `--overwrite`
to intentionally replace this generator's outputs. Existing output files are
otherwise protected. The minimum trading profile is 1,000 rows, so both binary
classes and chronological splits can be represented in model training.

```sh
# Small profile, using exactly the same process and both real model fits:
uv run --locked --group generation python scripts/generate_duck_and_cover.py \
  --seed 71 --trading-rows 1800 --panel-risks 12 --scenario-sample 80 \
  --output-dir /tmp/duck-and-cover-small

# Reproduce the full default suite into another directory:
uv run --locked --group generation python scripts/generate_duck_and_cover.py \
  --seed 42 --trading-rows 300000 --panel-risks 3000 --scenario-sample 30000 \
  --output-dir /tmp/duck-and-cover-default-reproduction

# Validate and compare actual bytes, model artifacts, reports and manifests:
uv run --locked --group generation python scripts/generate_duck_and_cover.py \
  --validate-only --output-dir data/duck_and_cover \
  --compare-to /tmp/duck-and-cover-default-reproduction
```

`--panel-risks` is a small-test override, not a change to the 3,000-risk default.
The generation-only dependency group adds scikit-learn and its dependencies;
runtime dependencies and their locked versions are unchanged. Tests requiring
model fitting skip when that optional group is absent; the command above runs
both the original project tests and generator tests.

## Files and grains

| File | Default rows | Grain / role |
|---|---:|---|
| trading.parquet | 300,000 | One quote attempt, complete three-cover offer and one mutually exclusive outcome |
| competitor_risks.parquet | 3,000 | Fixed submitted panel risk; does not age across collections |
| competitor_quotes.parquet | 3,833,072 | Month × risk/site quote ID × insurer × named product; only returned offers |
| demand_evaluation.parquet | 900,000 | Trading quote × cover, three binary-target rows per quote |
| pricing_scenarios.parquet | 90,000 | Same 30,000 OOT quotes × three wide offer scenarios |
| trading_truth.parquet | 300,000 | Quote-keyed latent joint probabilities, costs, budget references, demand parameters and experiment truth |
| risk_truth.parquet | 195,000 | Persistent trading risk universe; 153,220 of these risks appear in quotes |
| competitor_response_truth.parquet | 1,620,000 | Every monthly risk/site/insurer attempt, including nonresponses and reasons |
| traffic_expectations.parquet | 13,104 | Complete hourly expected and actual arrival counts |
| events.parquet | 6 | Planted events; start inclusive, nullable end exclusive |

Additional artifacts:

- `manifest.json`: seed, sizes, dates, named RNG stream derivation, environment
  versions, explicit schemas/nullability, counts, file hashes, model configuration,
  generator source hashes and exact reproduction command. No wall-clock generation
  timestamps are embedded, so content remains reproducible.
- `demand_assumptions.json`: choice equation, coefficients, rounding, MDD, annual
  cover cost multipliers and expense assumptions.
- `competitor_rules.json`: named catalog/tier mappings, age ceilings, breed/region
  exclusions, timeout probabilities, site factors, inflation, persistent price
  process and scheduled repricing.
- `model_logistic.joblib`, `model_gbm.joblib`: fitted sklearn pipelines, including
  their training-only preprocessors.
- `model_configuration.json`: explicit feature allowlist/domain codes, fitted
  training-category codes/scaler means, training counts and classifier settings.
- `model_evaluation.json`: model/split/product rows, purchase rates, observed and
  predicted totals, ROC AUC, log loss and Brier score. `all` pools binary **product
  rows**, not quote conversion. ROC AUC is null for a single-class small subset.
- `reference_results.json`: accounting totals, scenario metrics/by-breed results,
  monthly traffic and planted-effect observations, distinguishing exact identities
  from statistical expectations.
- `reproducibility.json`: written by --validate-only --compare-to; full-suite
  content comparison against a separately generated directory. It is excluded
  from generator artifact hashes and cleared on intentional overwrite.
- `validation.json`: named checks, their scope/type, details, overall pass status
  and failures. Require `passed: true` before using an output suite. Failed or
  interrupted generation must not be treated as a validated dataset.

The source is in `scripts/duck_and_cover/`, with the public entry point in
`scripts/generate_duck_and_cover.py`. Parquet writes use explicit Arrow schemas,
Zstandard compression and batches of at most 50,000 rows. No pandas processing is
used. Reproducibility is within the recorded fixed environment: changing NumPy,
sklearn, Arrow, CPU libraries or generator code can change bytes/probabilities.

## Market process

Risks have uneven breed and region frequencies, gamma-like ages, right-skewed
flocks, region-conditioned breeds/flocks, and persistent frailty/budget/elasticity
traits. Sex, breed, region, flock size and MDD eligibility persist across repeat
quotes. Age advances by elapsed calendar months from the January 2025 baseline;
exact birthdays are not simulated. Claims costs depend nonlinearly on age, breed,
region, sex, flock and breed/age interactions, with persistent lognormal frailty.
Three cover costs and pricing loadings produce ordered, positively skewed offers.

MDD eligibility is a latent household state with probability increasing with flock
size; it is impossible for one-duck flocks, and multiple ducks do not guarantee
eligibility. Prices include exactly 10% off the pre-MDD price, rounded half-up to
pennies. The purchased claims estimate and written premium are populated only
when a product is bought. There are no previous-claims, excess, expense, experiment
ID/arm or all-cover latent probability/cost fields in trading.

Traffic has weekday/hour patterns, annual seasonality and growth. Separate
SeedSequence streams drive risks, traffic, pricing, outcomes, failures, panel,
competitor prices, scenario sampling and model seeds. A random choice draw over
the three product probabilities plus outside/no-sale generates mutually exclusive
outcomes. Prices, cover upgrades, persistent preferences, channel intent and drift
all influence the **complete-offer** choice process.

Demand has its own observable structure, separate from the claims-cost/pricing
formula. Quote-time age has saturating effects on willingness to pay and cover
preference; breed, region and log flock size also affect both. Larger flocks and
older ducks generally have higher budgets and upgrade appetite. Comparison-site
customers, ducks under 36 months, and Runner/Call breeds are more price sensitive.
These are synthetic market assumptions, not claims about real insurance demand.
The exact coefficients and category order are recorded in `demand_assumptions.json`
and used by both trading outcomes and scenario rescoring.

Persistent hidden residuals remain: log-budget SD 0.055, cover-preference SD 0.18,
and log-elasticity SD 0.12 (mean 0.9, clipped to 1.3–6.5 after exponentiation).
The budget and preference residuals have mean zero on their respective log/utility
scales. These replace the original, much larger hidden variation; claims frailty,
quote prices, traffic, competitor pricing and random outcome draws are unchanged.
Models receive the original quote-time fields, never the calculated demand
components or residuals. Purchases remain random, mutually exclusive choices.

Events include a May–June 2025 independently randomised comparison-site pricing
A/B, September 2025 rollout, November–December QuackQuote campaign, April 2026
rural-flock demand shift, February 2026 four-hour traffic interruption and October
2025 FeatherSure repricing. The interruption reduces arrival intensity by 97%;
it is not fabricated ingestion loss. Descriptive pricing-model versions expose
A/B pricing variants without adding arm/experiment columns to trading.

Competitors share the population/cost process but have different loadings,
appetites and product catalogs. Some have multiple products per tier or tier gaps.
A persistent insurer/risk log-price effect evolves with AR(1) monthly innovations,
plus site differences and scheduled repricing. Attributes on the test panel stay
fixed. Underwriting exclusions take precedence over random timeouts; failed
attempts have no offer rows. Duck and Cover always returns all three products.

## Models and scenarios

The logistic pipeline uses scaled numerical features and one-hot categories;
the binary-logistic histogram GBM uses numerical features and native categorical
splits after ordinal encoding. Unknown categories are handled without refitting.
Both are actual deterministic sklearn fits over **all training product rows**,
with a one-thread training limit and independent seeded model state. Training is
January–December 2025; validation is January–March 2026; OOT test is April–June 2026.
There is no split-specific refitting or preprocessing learned from holdout data.

Features are quote-time age/flock/MDD, calendar/hour fields, breed/region/sex,
channel, descriptive pricing version, product identity, all three offered prices
and price relationships. IDs, outcomes, inception, written premium, purchased
claims cost and all latent truth are excluded. Binary product forecasts are kept
as fitted; they may sum above one and are not coherent joint choice probabilities.
Nonlinear effects and drift provide opportunities for evaluation, not a guarantee
that GBM beats logistic in every split or segment.

The strengthened demand signal was checked on a full seed-42 regeneration:

| Pooled product-row OOT AUC | Original demand | Stronger observable demand |
|---|---:|---:|
| Logistic | 0.5630 | 0.6169 |
| GBM | 0.5708 | 0.6501 |
| True latent probabilities (diagnostic only) | 0.6613 | 0.6748 |

The model configuration and feature allowlist were unchanged. On the new data,
GBM log loss is 0.5101 versus 0.5385 for a constant using the exact OOT purchase
rate (an optimistic constant benchmark). Raw log loss/Brier scores across the two
datasets are not directly comparable: the product purchase rate changed from
19.21% to 22.94%. These AUCs pool three product rows per quote; they do not measure
quote-level conversion. The April segment shift still challenges OOT calibration.

Scenario quotes are sampled without replacement from OOT trading. Base prices
match trading; alternatives apply 110%/90% to integer pennies, rounded before
rescoring. The same latent **joint** choice process is used, not fitted forecasts
or scaled baseline probabilities. All-cover claims costs and £20 per-policy
expense remain fixed. `profit` is the sum of each cover's purchase probability
multiplied by (price − annual claims cost − £20). No LTV or counterfactual observed
sales are generated. Expected sales and GWP can be derived from components.

## Joins and counting hazards

- Trading → demand/trading truth/scenarios joins on quote_id. Demand rows multiply
  a quote three times; scenarios multiply a sampled quote three times. Do not sum
  quote-level measures after these joins without restoring the intended grain.
- Purchased product totals come from trading or product targets, not three repeated
  sold flags. Training split is shared by all three product rows of a quote.
- Competitor quote_id is a stable risk/site key **reused across months, insurers
  and products**. The offer key is (snapshot_month, quote_id, insurer, cover_name).
  Panel joins on risk_id are many offers to one fixed risk.
- Response truth uses (snapshot_month, quote_id, insurer), including unsuccessful
  attempts. Absence from offers is not absence of collection. Different product
  counts per tier can also distort naive price comparisons.
- The P-prefixed fixed panel and D-prefixed trading risks are independent draws
  from the same market, not a shared literal identity universe.
- Truth is supporting information, never a training feature. Purchased-only
  expected_risk_cost is outcome-dependent, so it is also excluded from training.

## Validation scope

Validation checks keys, grains, schemas/nullability/hashes, all join identities,
prices/MDD/ordering, persistent risks/ageing, outcomes/inception, complete competitor
collections/catalogs/response causes, split chronology and target alignment,
training-only fitted preprocessors/model replay, finite forecasts, independent
choice rescoring, fixed scenario costs and independently recomputed expected profit.
Checks also cover observed-versus-expected arrivals, non-uniform/correlated risk
factors, persistent competitor prices, randomised A/B balance, campaign/demand
signals and heterogeneous scenario tradeoffs. Exact accounting checks do not
stand in for statistical tests; statistical thresholds are tolerant and the
large-sample event gates run only on profiles with at least 30,000 quotes.
Two additional large-sample checks require observable log-budget and cover-
preference variation each to exceed hidden residual variation by a factor of
three. The persisted reference report records their standard deviations. In the
default suite these are 0.2411 versus 0.0552 and 0.6157 versus 0.1799 respectively.
Scenario tradeoffs still vary: a 10% increase beats base expected profit for
85.83% of sampled OOT quotes, while a 10% reduction beats base for 4.80%.

Small integration tests generate twice with the same seed, compare all Parquet
and model/artifact hashes, mutate outcomes to prove feature independence, and
corrupt persisted scenario profit to prove validation fails beyond a hash check.
The full default suite is also generated, validated and reproduced separately.
The current full suite passes 211 validation checks and 110 project/generator
tests. All generated Parquet/model/config artifacts and reference/validation
reports match a separate full generation in the recorded environment.

## Column schemas

These tables are derived from the explicit Arrow declarations. Monetary types
are decimal128(18, 2); data fields marked “no” cannot be null. The manifest stores
machine-readable versions of the same schema contract.

### trading.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| quote_id | string | no | Quote/offer join key; see grain-specific key rules above. |
| risk_id | string | no | Persistent duck identifier (D trading universe, P fixed panel). |
| quote_datetime | timestamp[us] | no | Quote timestamp; sales are attributed to this instant. |
| channel | string | no | Direct, PondCompare, QuackQuote or WaddleMarket. |
| duck_age_months | int32 | no | Age at quote, or fixed submitted age on the competitor panel. |
| breed | string | no | Correlated, uneven breed category. |
| region | string | no | Correlated, uneven geographic region. |
| sex | string | no | Persistent duck sex. |
| flock_size | int32 | no | Household duck count, including the quoted duck. |
| mdd_applied | bool | no | Fixed 10% discount applied to every offered cover. |
| pricing_model | string | no | Descriptive pricing version, including randomised A/B variants. |
| premium_bronze | decimal128(18, 2) | no | Final annual complete-offer price, including any MDD/scenario adjustment. |
| premium_silver | decimal128(18, 2) | no | Final annual complete-offer price, including any MDD/scenario adjustment. |
| premium_gold | decimal128(18, 2) | no | Final annual complete-offer price, including any MDD/scenario adjustment. |
| sold | bool | no | Exactly one of the covers purchased. |
| cover_level_purchased | string | yes | Purchased Bronze/Silver/Gold; null for no sale. |
| inception_date | date32[day] | yes | Purchased policy start, quote date through 28 days later; null if unsold. |
| written_premium | decimal128(18, 2) | no | Purchased annual price, otherwise zero. |
| expected_risk_cost | decimal128(18, 2) | no | Purchased cover annual claims estimate, otherwise zero; outcome-dependent. |

### competitor_risks.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| risk_id | string | no | Persistent duck identifier (D trading universe, P fixed panel). |
| duck_age_months | int32 | no | Age at quote, or fixed submitted age on the competitor panel. |
| breed | string | no | Correlated, uneven breed category. |
| region | string | no | Correlated, uneven geographic region. |
| sex | string | no | Persistent duck sex. |
| flock_size | int32 | no | Household duck count, including the quoted duck. |
| mdd_eligible | bool | no | Persistent household multi-duck eligibility state. |

### competitor_quotes.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| snapshot_month | date32[day] | no | Collection month start, January 2025–June 2026. |
| quote_id | string | no | Quote/offer join key; see grain-specific key rules above. |
| risk_id | string | no | Persistent duck identifier (D trading universe, P fixed panel). |
| comparison_site | string | no | One of the three comparison sites. |
| insurer | string | no | Duck and Cover or one of nine fictional competitors. |
| cover_name | string | no | Insurer-specific product name; stable tier mapping. |
| cover_tier | int32 | no | Comparable tier 1 Bronze / 2 Silver / 3 Gold; not identical coverage terms. |
| premium | decimal128(18, 2) | no | Final annual offer including MDD/site/strategy effects. |

### demand_evaluation.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| quote_id | string | no | Quote/offer join key; see grain-specific key rules above. |
| cover_level | string | no | Bronze, Silver or Gold product within the actual complete offer. |
| evaluation_split | string | no | train / validation / out_of_time_test, assigned by quote chronology. |
| purchased | int32 | no | Binary target for this product; sum per quote equals trading sold. |
| prediction_logistic | double | no | Actual fitted LogisticRegression binary product probability. |
| prediction_gbm | double | no | Actual fitted HistGradientBoostingClassifier binary product probability. |

### pricing_scenarios.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| quote_id | string | no | Quote/offer join key; see grain-specific key rules above. |
| scenario | string | no | base / price_up_10pct / price_down_10pct. |
| premium_bronze | decimal128(18, 2) | no | Final annual complete-offer price, including any MDD/scenario adjustment. |
| premium_silver | decimal128(18, 2) | no | Final annual complete-offer price, including any MDD/scenario adjustment. |
| premium_gold | decimal128(18, 2) | no | Final annual complete-offer price, including any MDD/scenario adjustment. |
| probability_bronze | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| probability_silver | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| probability_gold | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| risk_cost_bronze | decimal128(18, 2) | no | Latent annual claims cost conditional on purchasing this cover. |
| risk_cost_silver | decimal128(18, 2) | no | Latent annual claims cost conditional on purchasing this cover. |
| risk_cost_gold | decimal128(18, 2) | no | Latent annual claims cost conditional on purchasing this cover. |
| expense_if_sold | decimal128(18, 2) | no | £20 acquisition/servicing expense, paid only if a cover is purchased. |
| profit | double | no | Expected complete-offer annual profit, probability weighted, not conditional on sale. |

### events.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| event_id | string | no | Stable planted-event identifier. |
| event_datetime | timestamp[us] | no | Event start, inclusive. |
| event_end_datetime | timestamp[us] | yes | Event end, exclusive; null for ongoing changes. |
| event_type | string | no | Experiment, rollout, campaign, demand, traffic or repricing category. |
| label | string | no | Short event label. |
| description | string | no | Planted mechanism and interpretation. |
| affected_segment | string | no | Human-readable affected population. |

### trading_truth.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| quote_id | string | no | Quote/offer join key; see grain-specific key rules above. |
| probability_bronze | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| probability_silver | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| probability_gold | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| probability_no_sale | double | no | Joint complete-offer probability of this cover or outside/no-sale. |
| risk_cost_bronze | decimal128(18, 2) | no | Latent annual claims cost conditional on purchasing this cover. |
| risk_cost_silver | decimal128(18, 2) | no | Latent annual claims cost conditional on purchasing this cover. |
| risk_cost_gold | decimal128(18, 2) | no | Latent annual claims cost conditional on purchasing this cover. |
| undiscounted_premium_bronze | decimal128(18, 2) | no | Annual offer before the fixed MDD; preserves quote pricing noise and strategy. |
| undiscounted_premium_silver | decimal128(18, 2) | no | Annual offer before the fixed MDD; preserves quote pricing noise and strategy. |
| undiscounted_premium_gold | decimal128(18, 2) | no | Annual offer before the fixed MDD; preserves quote pricing noise and strategy. |
| reference_bronze | double | no | Latent annual market/budget reference in pounds, for choice scoring. |
| reference_silver | double | no | Latent annual market/budget reference in pounds, for choice scoring. |
| reference_gold | double | no | Latent annual market/budget reference in pounds, for choice scoring. |
| elasticity | double | no | Latent price-response coefficient, not a model feature. |
| coverage_preference | double | no | Observable age/breed/region/flock cover preference plus persistent hidden residual. |
| channel_intent | double | no | Latent channel intent, including campaign uplift. |
| time_effect | double | no | Latent seasonal purchase-intent term. |
| segment_effect | double | no | Latent upgrade-preference event term. |
| outcome_uniform | double | no | Uniform draw used to replay the mutually exclusive observed outcome. |
| ab_eligible | bool | no | Eligible comparison-site traffic during the A/B window. |
| ab_treatment | bool | no | Independent 50/50 treatment draw within eligible traffic; false outside it. |

### risk_truth.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| risk_id | string | no | Persistent duck identifier (D trading universe, P fixed panel). |
| age_at_origin_months | int32 | no | Trading-universe age at January 2025 baseline. |
| breed | string | no | Correlated, uneven breed category. |
| region | string | no | Correlated, uneven geographic region. |
| sex | string | no | Persistent duck sex. |
| flock_size | int32 | no | Household duck count, including the quoted duck. |
| mdd_eligible | bool | no | Persistent household multi-duck eligibility state. |
| frailty | double | no | Persistent lognormal claims-cost multiplier. |
| budget_factor | double | no | Persistent hidden reference-price multiplier; observable budget effects applied separately. |
| elasticity_trait | double | no | Persistent individual component of price sensitivity. |
| coverage_preference | double | no | Persistent hidden cover-preference residual; observable effects applied separately at quote time. |

### competitor_response_truth.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| snapshot_month | date32[day] | no | Collection month start, January 2025–June 2026. |
| quote_id | string | no | Quote/offer join key; see grain-specific key rules above. |
| risk_id | string | no | Persistent duck identifier (D trading universe, P fixed panel). |
| comparison_site | string | no | One of the three comparison sites. |
| insurer | string | no | Duck and Cover or one of nine fictional competitors. |
| responded | bool | no | Whether the insurer returned its complete applicable product set. |
| reason | string | no | offer_returned, timeout, age_ceiling, breed_exclusion or region_exclusion. |

### traffic_expectations.parquet

| Column | Arrow type | Nullable | Meaning |
|---|---|---|---|
| hour_start | timestamp[us] | no | Complete hourly arrival grid, timezone free. |
| expected_quotes | double | no | Expected arrivals given all temporal intensity effects and requested size. |
| actual_quotes | int64 | no | Actual generated quote attempts in this hour. |

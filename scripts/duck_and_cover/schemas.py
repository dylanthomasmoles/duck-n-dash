"""Explicit public and truth schemas. Monetary inputs to writers are integer pennies."""
from decimal import Decimal
from pathlib import Path
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

MONEY = pa.decimal128(18, 2)
COVERS = ('Bronze', 'Silver', 'Gold')
SITES = ('PondCompare', 'QuackQuote', 'WaddleMarket')
BREEDS = ('Mallard', 'Pekin', 'Runner', 'Muscovy', 'Call', 'Aylesbury')
REGIONS = ('Marshlands', 'Greater London', 'North West', 'Lake District', 'Midlands', 'Coast', 'Highlands')
S, I, F, B, T, D = pa.string(), pa.int32(), pa.float64(), pa.bool_(), pa.timestamp('us'), pa.date32()

def schema(fields, nullable=()):
    return pa.schema([pa.field(name, dtype, nullable=name in nullable) for name, dtype in fields])

RISK_FIELDS = [('risk_id', S), ('duck_age_months', I), ('breed', S), ('region', S), ('sex', S), ('flock_size', I)]
TRADING = schema([('quote_id', S), ('risk_id', S), ('quote_datetime', T), ('channel', S),
                  *RISK_FIELDS[1:], ('mdd_applied', B), ('pricing_model', S),
                  *[(f'premium_{c.lower()}', MONEY) for c in COVERS], ('sold', B),
                  ('cover_level_purchased', S), ('inception_date', D),
                  ('written_premium', MONEY), ('expected_risk_cost', MONEY)],
                 nullable=('cover_level_purchased', 'inception_date'))
PANEL = schema(RISK_FIELDS + [('mdd_eligible', B)])
OFFERS = schema([('snapshot_month', D), ('quote_id', S), ('risk_id', S), ('comparison_site', S),
                 ('insurer', S), ('cover_name', S), ('cover_tier', I), ('premium', MONEY)])
EVALUATION = schema([('quote_id', S), ('cover_level', S), ('evaluation_split', S), ('purchased', I),
                     ('prediction_logistic', F), ('prediction_gbm', F)])
SCENARIOS = schema([('quote_id', S), ('scenario', S),
                    *[(f'premium_{c.lower()}', MONEY) for c in COVERS],
                    *[(f'probability_{c.lower()}', F) for c in COVERS],
                    *[(f'risk_cost_{c.lower()}', MONEY) for c in COVERS],
                    ('expense_if_sold', MONEY), ('profit', F)])
EVENTS = schema([('event_id', S), ('event_datetime', T), ('event_end_datetime', T), ('event_type', S),
                 ('label', S), ('description', S), ('affected_segment', S)], nullable=('event_end_datetime',))
TRUTH = schema([('quote_id', S),
                *[(f'probability_{c.lower()}', F) for c in COVERS], ('probability_no_sale', F),
                *[(f'risk_cost_{c.lower()}', MONEY) for c in COVERS],
                *[(f'undiscounted_premium_{c.lower()}', MONEY) for c in COVERS],
                *[(f'reference_{c.lower()}', F) for c in COVERS],
                ('elasticity', F), ('coverage_preference', F), ('channel_intent', F),
                ('time_effect', F), ('segment_effect', F), ('outcome_uniform', F),
                ('ab_eligible', B), ('ab_treatment', B)])
RISK_TRUTH = schema([('risk_id', S), ('age_at_origin_months', I), ('breed', S), ('region', S), ('sex', S),
                     ('flock_size', I), ('mdd_eligible', B), ('frailty', F), ('budget_factor', F),
                     ('elasticity_trait', F), ('coverage_preference', F)])
RESPONSES = schema([('snapshot_month', D), ('quote_id', S), ('risk_id', S), ('comparison_site', S),
                    ('insurer', S), ('responded', B), ('reason', S)])
TRAFFIC = schema([('hour_start', T), ('expected_quotes', F), ('actual_quotes', pa.int64())])
SCHEMAS = {'trading': TRADING, 'competitor_risks': PANEL, 'competitor_quotes': OFFERS,
           'demand_evaluation': EVALUATION, 'pricing_scenarios': SCENARIOS, 'events': EVENTS,
           'trading_truth': TRUTH, 'risk_truth': RISK_TRUTH, 'competitor_response_truth': RESPONSES,
           'traffic_expectations': TRAFFIC}

def pennies(values):
    return np.floor(np.asarray(values) * 100 + .5).astype(np.int64)

def scale_pennies(values, percent):
    return (np.asarray(values, dtype=np.int64) * percent + 50) // 100

def arrow_money(cents):
    return pc.multiply(pa.array(cents, type=pa.int64()).cast(pa.decimal128(19, 0)),
                       pa.scalar(Decimal('.01'))).cast(MONEY)

class Writer:
    def __init__(self, path, declared_schema):
        self.path, self.schema = Path(path), declared_schema
        self.writer = pq.ParquetWriter(self.path, self.schema, compression='zstd', version='2.6')
        self.rows = 0

    def write(self, columns, batch_size=50_000):
        length = len(next(iter(columns.values())))
        for start in range(0, length, batch_size):
            arrays = []
            for field in self.schema:
                values = columns[field.name][start:start+batch_size]
                arrays.append(arrow_money(values) if field.type == MONEY else pa.array(values, type=field.type))
            table = pa.Table.from_arrays(arrays, schema=self.schema)
            self.writer.write_table(table)
            self.rows += table.num_rows

    def close(self):
        self.writer.close()

    def __enter__(self): return self
    def __exit__(self, *args): self.close()

def write(path, declared_schema, columns):
    with Writer(path, declared_schema) as writer:
        writer.write(columns)
    return writer.rows

"""Data-only integration tests; install the optional generation dependency group."""
import contextlib
from decimal import Decimal
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

GENERATION_AVAILABLE = importlib.util.find_spec('sklearn') is not None


@unittest.skipUnless(GENERATION_AVAILABLE,'Install the generation group: uv sync --locked --group generation')
class DuckAndCoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scripts.duck_and_cover.runner import generate
        cls.temp=tempfile.TemporaryDirectory()
        cls.a=Path(cls.temp.name)/'a'
        cls.b=Path(cls.temp.name)/'b'
        cls.protected={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in
            [Path('fixtures.py'),Path('main.py'),*Path('duckndash').glob('*.py'),*Path('data').glob('*.parquet')]}
        with contextlib.redirect_stdout(io.StringIO()):
            cls.result=generate(cls.a,seed=71,trading_rows=1800,scenario_sample=80,panel_risks=12)
            generate(cls.b,seed=71,trading_rows=1800,scenario_sample=80,panel_risks=12)
        cls.manifest=json.loads((cls.a/'manifest.json').read_text())

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def test_all_families_and_truth_contracts_are_validated(self):
        self.assertTrue(self.result['passed'])
        self.assertGreaterEqual(self.result['checks_run'],190)
        counts={name:record['rows'] for name,record in self.manifest['files'].items()}
        self.assertEqual(counts['trading.parquet'],1800)
        self.assertEqual(counts['demand_evaluation.parquet'],5400)
        self.assertEqual(counts['competitor_risks.parquet'],12)
        self.assertEqual(counts['competitor_response_truth.parquet'],12*18*3*10)
        self.assertEqual(counts['pricing_scenarios.parquet'],80*3)
        self.assertEqual(counts['events.parquet'],6)
        names=pq.ParquetFile(self.a/'trading.parquet').schema_arrow.names
        for forbidden in ('previous_claims','excess','expense','experiment_id','arm','probability_bronze','risk_cost_bronze'):
            self.assertNotIn(forbidden,names)
        self.assertEqual(pq.ParquetFile(self.a/'trading.parquet').schema_arrow.field('premium_gold').type,pa.decimal128(18,2))

    def test_fixed_environment_reproducible_outputs(self):
        other=json.loads((self.b/'manifest.json').read_text())
        for filename,record in self.manifest['files'].items():
            with self.subTest(filename=filename):
                self.assertEqual(record['sha256'],other['files'][filename]['sha256'])
        for filename,record in self.manifest['artifacts'].items():
            with self.subTest(filename=filename):
                self.assertEqual(record['sha256'],other['artifacts'][filename]['sha256'])
        self.assertEqual((self.a/'reference_results.json').read_bytes(),(self.b/'reference_results.json').read_bytes())
        self.assertEqual(self.manifest['seed'],71)
        self.assertEqual(self.manifest['parameters'],other['parameters'])
        self.assertIn('--trading-rows 1800',self.manifest['reproduction_command'])

    def test_existing_fixtures_demo_and_engine_untouched(self):
        for path,before in self.protected.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),before,str(path))
        from scripts.duck_and_cover.runner import generate
        with self.assertRaises(FileExistsError):
            generate(self.a,trading_rows=1800,panel_risks=12)

    def test_choice_probabilities_and_scenario_tradeoffs(self):
        from scripts.duck_and_cover.market import probabilities
        context=dict(reference=np.array([[100.,150.,220.],[100.,150.,220.]]),
                     coverage_preference=np.array([0.,1.]),elasticity=np.array([2.,8.]),
                     channel_intent=np.array([0.,-.5]),time_effect=np.zeros(2),segment_effect=np.zeros(2))
        offer=np.array([[10000,15000,22000],[10000,15000,22000]])
        base=probabilities(offer,context)
        cheaper=probabilities(offer*.9,context)
        dearer=probabilities(offer*1.1,context)
        self.assertTrue(np.all(base>=0))
        self.assertTrue(np.all(base.sum(axis=1)<1))
        self.assertTrue(np.all(cheaper.sum(axis=1)>base.sum(axis=1)))
        self.assertTrue(np.all(base.sum(axis=1)>dearer.sum(axis=1)))

    def test_independent_rng_streams(self):
        from scripts.duck_and_cover.market import streams,population
        one=streams(123);two=streams(123)
        one['outcomes'].random(1000);one['failures'].random(1000);one['pricing'].random(1000)
        a=population(100,one['risks'],'T');b=population(100,two['risks'],'T')
        for key in a:np.testing.assert_array_equal(a[key],b[key])
        self.assertEqual(one['traffic'].random(),two['traffic'].random())

    def test_observable_demand_signal_exceeds_hidden_variation(self):
        from scripts.duck_and_cover.market import streams,population,observable_demand,probabilities
        risks=population(10000,streams(5)['risks'],'T')
        budget,preference=observable_demand(risks['age'],risks['breed_code'],
                                            risks['region_code'],risks['flock_size'])
        self.assertGreater(np.std(np.log(budget)),3*np.std(np.log(risks['budget_factor'])))
        self.assertGreater(np.std(preference),3*np.std(risks['coverage_preference']))
        # Hold the complete offer, channel and hidden traits fixed: quote-time
        # age alone must now change purchase intent and the product mix.
        budget,preference=observable_demand(np.array([12,100]),np.zeros(2,dtype=int),
                                            np.zeros(2,dtype=int),np.ones(2))
        context=dict(reference=np.array([[100.,150.,220.]])*budget[:,None],
                     coverage_preference=preference,elasticity=np.full(2,3.),
                     channel_intent=np.zeros(2),time_effect=np.zeros(2),segment_effect=np.zeros(2))
        p=probabilities(np.tile([10000,15000,22000],(2,1)),context)
        self.assertGreater(p[1].sum()-p[0].sum(),.15)
        self.assertGreater(p[1,2]-p[0,2],.15)
        # Noise and the outside option remain: neither profile is deterministic.
        self.assertTrue(np.all((p>0)&(p<1)))
        self.assertTrue(np.all(p.sum(axis=1)<1))

    def test_outcomes_and_truth_are_not_features(self):
        from scripts.duck_and_cover.demand import features,FEATURES
        t=pq.read_table(self.a/'trading.parquet')
        columns={name:t[name].to_numpy() for name in t.column_names}
        prices=np.column_stack([np.rint(t[f'premium_{c}'].cast(pa.float64()).to_numpy()*100).astype(np.int64)
                                for c in ('bronze','silver','gold')])
        X,_=features(columns,prices)
        modified=dict(columns)
        for name in ('sold','cover_level_purchased','inception_date','written_premium','expected_risk_cost','risk_id','quote_id'):
            modified[name]=np.repeat('forbidden outcome or identifier',len(prices))
        modified['probability_bronze']=np.ones(len(prices))
        Y,_=features(modified,prices)
        np.testing.assert_array_equal(X,Y)
        self.assertEqual(X.shape,(1800*3,len(FEATURES)))
        other=prices.copy();other[:,2]+=1000
        Z,_=features(columns,other)
        self.assertFalse(np.array_equal(X[:,8],Z[:,8]))
        config=self.manifest['model_configuration']
        self.assertEqual(config['preprocessing_fit_split'],'train')
        self.assertTrue(config['fit_uses_all_training_rows'])
        self.assertFalse(config['gbm']['early_stopping'])

    def test_validation_detects_profit_corruption_not_just_file_hash(self):
        from scripts.duck_and_cover.validation import validate
        bad=Path(self.temp.name)/'bad'
        shutil.copytree(self.a,bad)
        table=pq.read_table(bad/'pricing_scenarios.parquet')
        table=table.set_column(table.schema.get_field_index('profit'),table.schema.field('profit'),
                               pc.add(table['profit'],pa.scalar(1.)))
        pq.write_table(table,bad/'pricing_scenarios.parquet',compression='zstd')
        with self.assertRaisesRegex(AssertionError,'independently recomputed expected profit'):
            validate(bad)
        report=json.loads((bad/'validation.json').read_text())
        self.assertFalse(report['passed'])
        self.assertTrue(any('expected profit' in item['check'] for item in report['failed']))

    def test_full_content_comparison_report(self):
        from scripts.duck_and_cover.reproducibility import compare_outputs
        result=compare_outputs(self.a,self.b)
        self.assertTrue(result['passed'])
        self.assertEqual(len(result['files_compared']),18)
        self.assertTrue((self.a/'reproducibility.json').exists())

    def test_validation_can_replay_without_regeneration(self):
        from scripts.duck_and_cover.validation import validate
        before={name:hashlib.sha256((self.a/name).read_bytes()).hexdigest() for name in self.manifest['files']}
        self.assertTrue(validate(self.a)['passed'])
        self.assertEqual(before,{name:hashlib.sha256((self.a/name).read_bytes()).hexdigest() for name in self.manifest['files']})


if __name__=='__main__':unittest.main()

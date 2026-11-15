import argparse
import hashlib
import importlib.metadata
import json
import platform
import shlex
from pathlib import Path
import pyarrow.parquet as pq
from .market import streams, ASSUMPTIONS
from .schemas import SCHEMAS
from .generation import trading,competitors,scenarios,write_events
from .demand import fit_and_evaluate


def generate(output,seed=42,trading_rows=300_000,scenario_sample=30_000,panel_risks=3000,overwrite=False):
    output=Path(output)
    if trading_rows<1000 or panel_risks<1 or scenario_sample<1:
        raise ValueError('Use >=1000 trading rows and positive panel/scenario sizes')
    output.mkdir(parents=True,exist_ok=True)
    existing=[p for p in output.iterdir() if p.name in {f'{name}.parquet' for name in SCHEMAS}|{
        'manifest.json','validation.json','reference_results.json','reproducibility.json','model_logistic.joblib','model_gbm.joblib',
        'model_configuration.json','model_evaluation.json','competitor_rules.json','demand_assumptions.json'}]
    if existing and not overwrite:
        raise FileExistsError('Generated outputs already exist; use --overwrite explicitly or a new --output-dir')
    if overwrite:
        for name in ('manifest.json', 'validation.json', 'reference_results.json', 'reproducibility.json'):
            (output/name).unlink(missing_ok=True)
    rngs=streams(seed)
    print(f'Generating {trading_rows:,} quotes in {output}',flush=True)
    columns,prices,costs,context,choice=trading(output,trading_rows,rngs)
    print(f'Generating 18 monthly collections for {panel_risks:,} fixed risks',flush=True)
    competitors(output,panel_risks,rngs)
    sampled=scenarios(output,columns,prices,costs,context,scenario_sample,rngs['scenarios'])
    write_events(output)
    (output/'demand_assumptions.json').write_text(json.dumps(ASSUMPTIONS,indent=2)+'\n')
    config=fit_and_evaluate(output,columns,prices,choice,int(rngs['models'].integers(0,2**31-1)))
    files={}
    for name,declared in SCHEMAS.items():
        path=output/f'{name}.parquet'
        files[path.name]=dict(rows=pq.ParquetFile(path).metadata.num_rows,bytes=path.stat().st_size,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            schema=[dict(name=f.name,type=str(f.type),nullable=f.nullable) for f in declared])
    command=f'uv run --locked --group generation python scripts/generate_duck_and_cover.py --seed {seed} --output-dir {shlex.quote(str(output))} --trading-rows {trading_rows} --scenario-sample {scenario_sample} --panel-risks {panel_risks}'
    manifest=dict(generator='Duck and Cover v1',seed=seed,
        parameters=dict(trading_rows=trading_rows,scenario_sample=scenario_sample,panel_risks=panel_risks,months=18,sites=3),
        realized_scenario_quotes=sampled,date_range=dict(start='2025-01-01',end_exclusive='2026-07-01'),
        versions={name:importlib.metadata.version(name) for name in ('numpy','pyarrow','duckdb','scikit-learn','scipy','joblib','threadpoolctl')},
        python=platform.python_version(),streams={name:dict(bit_generator=rng.bit_generator.__class__.__name__,spawn_index=i) for i,(name,rng) in enumerate(rngs.items())},
        stream_derivation='numpy.random.SeedSequence(seed).spawn() in recorded named order',
        model_configuration=config,files=files,reproduction_command=command,
        artifacts={path.name:dict(bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                   for path in sorted(output.iterdir()) if path.name in ('model_logistic.joblib','model_gbm.joblib','model_configuration.json','model_evaluation.json','competitor_rules.json','demand_assumptions.json')},
        entrypoint_sha256=hashlib.sha256((Path(__file__).parent.parent/'generate_duck_and_cover.py').read_bytes()).hexdigest(),
        generator_source_hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parent.glob('*.py'))})
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2,allow_nan=False)+'\n')
    from .validation import validate
    return validate(output)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed',type=int,default=42)
    parser.add_argument('--output-dir',type=Path,default=Path('data/duck_and_cover'))
    parser.add_argument('--trading-rows',type=int,default=300_000)
    parser.add_argument('--scenario-sample',type=int,default=30_000)
    parser.add_argument('--panel-risks',type=int,default=3000,help='Small-test override; default fixed panel is 3000')
    parser.add_argument('--overwrite',action='store_true')
    parser.add_argument('--validate-only',action='store_true')
    parser.add_argument('--compare-to',type=Path,help='With --validate-only, verify full content identity against another generated suite')
    args=parser.parse_args()
    if args.compare_to is not None and not args.validate_only:
        parser.error('--compare-to requires --validate-only')
    if args.validate_only:
        from .validation import validate
        result=validate(args.output_dir)
        if args.compare_to is not None:
            from .reproducibility import compare_outputs
            result=dict(validation=result,reproducibility=compare_outputs(args.output_dir,args.compare_to))
    else:
        result=generate(args.output_dir,args.seed,args.trading_rows,args.scenario_sample,args.panel_risks,args.overwrite)
    print(json.dumps(result,indent=2),flush=True)

"""Compare independently generated suites against their recorded and actual bytes."""
import hashlib
import json
from pathlib import Path


def compare_outputs(output,other):
    output,other=Path(output),Path(other)
    first=json.loads((output/'manifest.json').read_text())
    second=json.loads((other/'manifest.json').read_text())
    left,right=dict(first),dict(second)
    left.pop('reproduction_command');right.pop('reproduction_command')
    if left!=right:
        raise AssertionError('Suite manifests differ beyond the output-directory reproduction command')
    compared=[]
    for section in ('files','artifacts'):
        for name,record in first[section].items():
            a=hashlib.sha256((output/name).read_bytes()).hexdigest()
            b=hashlib.sha256((other/name).read_bytes()).hexdigest()
            if a!=record['sha256'] or a!=b:
                raise AssertionError(f'Reproduced content mismatch: {name}')
            compared.append(name)
    for name in ('reference_results.json','validation.json'):
        if (output/name).read_bytes()!=(other/name).read_bytes():
            raise AssertionError(f'Reproduced report mismatch: {name}')
        compared.append(name)
    for directory in (output,other):
        if not json.loads((directory/'validation.json').read_text())['passed']:
            raise AssertionError('Only validated suites can be compared')
    result=dict(passed=True,scope='entire generated suite',seed=first['seed'],parameters=first['parameters'],
                files_compared=compared,comparison='Actual SHA-256 identity and recorded hashes; byte-identical reference/validation reports',
                manifest_difference='Only the reproduction_command output-directory path differs')
    (output/'reproducibility.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

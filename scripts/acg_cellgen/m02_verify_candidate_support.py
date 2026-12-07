"""Exercise the Web qualification worker's support-catalog step against exported plans."""
import argparse
import json
from pathlib import Path
import subprocess
import re
from support_role_resolver import lef_blocks

from m02_ibex_finish_from_floorplan import checked, save
from m02_7t_dff_catalog import read, ref


def verify(bootstrap, output):
    release = read(bootstrap)
    proof = release['bootstrap']
    plan = read(checked(proof['qualificationPlan']))
    template, = read(checked(proof['candidateConfig']))['templates']
    qualification = template['qualification']
    executable = checked(qualification['python'])
    script = checked(qualification['sources'][0])
    if script.resolve() != Path(__file__).with_name('candidate_support_catalog.py').resolve():
        raise ValueError('Unexpected candidate support worker')
    request = dict(schemaVersion='acg.candidate-support-request.v1',branches=plan['branches'],
                   commonGds=plan['common']['gds'],policies=qualification['policies'],sources=qualification['sources'])
    output.mkdir(parents=True,exist_ok=True)
    input_file = output/'request.json'
    save(input_file,request)
    result = subprocess.run([executable,'-I','-B',script,'--request',input_file,'--request-sha256',ref(input_file)['sha256']],
                            capture_output=True,text=True,timeout=15,
                            env=dict(PATH='/usr/bin:/bin',LANG='C.UTF-8',LC_ALL='C.UTF-8',PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1'))
    (output/'worker.log').write_text(result.stderr)
    if result.returncode:
        inventory = {}
        for side,branch in plan['branches'].items():
            macros = lef_blocks(checked(branch['lef']).read_text(), 'MACRO')
            classes = {}
            for body in macros.values():
                match = re.search(r'(?im)^\s*CLASS\s+([^;]+);',body)
                key = match[1].strip() if match else 'unspecified'
                classes[key] = classes.get(key,0)+1
            inventory[side] = dict(macros=len(macros),classes=classes,
                                   roleAnnotated=sum(bool(re.search(r'(?im)^\s*PROPERTY\s+ACG_SUPPORT_ROLE\s+',body)) for body in macros.values()))
        save(output/'status.json',dict(point=release['point'],status='blocked',request=ref(input_file),
             detail=result.stderr.strip(),lefInventory=inventory))
        result.check_returncode()
    generated = json.loads(result.stdout)
    receipt = read(checked(release['receipt']))
    expected = sorted(item['actualMaster'] for item in receipt['preparation']['items'])
    if not set(expected).issubset(generated['masters']['treatment']):
        raise ValueError('Qualification support master list differs from export')
    save(output/'support-catalog.json',generated['catalog'])
    save(output/'readback.json',dict(point=release['point'],plan=proof['qualificationPlan'],request=ref(input_file),
         catalog=ref(output/'support-catalog.json'),masters=generated['masters']))
    save(output/'status.json',dict(point=release['point'],status='support-catalog-verified',readback=ref(output/'readback.json')))
    print(release['point'], {branch:len(names) for branch,names in generated['masters'].items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bootstrap',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    verify(args.bootstrap.resolve(),args.output.resolve())

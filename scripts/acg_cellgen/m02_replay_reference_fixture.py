"""Reconcile a failed candidate SITE fixture with SKY130HD's pinned cell-use policy and a placed Ibex."""
import argparse
import os
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save


def run(web,placed,repo,out):
    qualification=read(web/'web-qualification.json')
    chain=load(qualification['chain'])
    plan=load(qualification['plan'])
    worker_path=web/'web-plan/worker/readback.json'
    worker=read(worker_path)
    if (worker['plan']['sha256']!=qualification['plan']['sha256'] or
            chain['view']['data']['id']!=qualification['candidate']):
        raise ValueError('Candidate and worker disagree')
    row,=chain['checks']['data']
    job,=[j for j in row['sitePdnJobs'] if j['branch']=='reference' and j['kind']=='fixture']
    if row['candidateId']!=qualification['candidate'] or job['status']!='failed':
        raise ValueError('Expected a failed fixture for the selected candidate')
    jobdir=checked(qualification['chain']).parent/'storage/jobs'/job['jobId']
    request_path=jobdir/'input/site-pdn-request.json'
    original=read(request_path)
    manifest,=read(jobdir/'manifest.json')['files']
    error=jobdir/'logs/fixture.stderr.log'
    if (manifest['sha256']!=ref(request_path)['sha256'] or original['phase']!='fixture'
            or not error.read_text().strip().endswith('ValueError: no common layer/edge/polarity rail interface')):
        raise ValueError('Unexpected fixture failure or input manifest')
    inputs=original['inputs']
    if (inputs['lef']!=plan['branches']['reference']['lef'] or inputs['liberty']!=plan['branches']['reference']['liberty']
            or set(load(inputs['catalog'])['candidateMasters'])!=set(worker['masters']['reference'])):
        raise ValueError('Managed fixture uses different candidate inputs')
    executable,=[s.split('=',1)[1] for s in read(placed/'cts.json')['command'] if s.startswith('OPENROAD_EXE=')]
    db=checked(read(placed/'clock-readback.json')['database'])
    tools=Path(__file__).resolve().parent
    env=dict(os.environ,PYTHONPATH=str(tools))
    out.mkdir(exist_ok=False,parents=True)
    def native(name,script,*args):
        with (out/(name+'.log')).open('w') as log:
            subprocess.run([executable,'-no_init','-exit','-threads','1','-python',str(tools/script),*map(str,args)],
                           env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
    native('inventory','m02_reference_site_inventory.py',repo,worker_path,db,out)
    audit_path,=out.glob('policy-audit-*.json')
    audit=read(audit_path)
    from m02_effective_reference_policy import effective
    actual_policy=effective(read(placed/'cts.json')['command'],audit)
    request=out/'request.json'
    save(request,dict(original,inputs=dict(inputs,catalog=audit['selected']),output=str(out/'fixture')))
    native('fixture','site_pdn_managed_step_v1.py','--request',request,'--request-sha256',ref(request)['sha256'])
    report=out/'fixture/report.json'
    measured=read(report)
    if {m['name'] for m in measured['masters']}!=set(load(audit['selected'])['candidateMasters']):
        raise ValueError('Native fixture measured another inventory')
    worker_request=checked(worker['request'])
    if read(worker_request)['commonGds']!=plan['common']['gds']:
        raise ValueError('Selected GDS differs from worker request')
    def klayout(name,script,**variables):
        args=['klayout','-b','-r',str(tools/script)]
        for key,value in variables.items():
            args.extend(['-rd',f'{key}={value}'])
        with (out/(name+'.log')).open('w') as log:
            subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=240)
    physical=out/'physical.json'
    klayout('physical','m02_audit_reference_pins.py',fixture_file=request,candidate_file=worker_request,output_file=physical)
    pins=read(physical)
    if set(pins['masters'])!=set(load(audit['selected'])['candidateMasters']) or pins['commonGds']!=plan['common']['gds']:
        raise ValueError('Physical measurement inventory differs')
    errors={name:item['error'] for name,item in pins['masters'].items() if 'error' in item}
    traced=None
    if errors:
        upstream=out/'upstream.json'
        klayout('upstream','m02_trace_well_markers.py',repository=repo,report=physical,output=upstream)
        traced=ref(upstream)
    save(out/'comparison.json',dict(candidate=qualification['candidate'],plan=qualification['plan'],
        effectivePolicy=actual_policy,originalJob=job,originalRequest=ref(request_path),originalError=ref(error),database=ref(db),
        policy=ref(audit_path),fixtureRequest=ref(request),fixtureReport=ref(report),
        physical=ref(physical),strictPinFailures=errors,upstream=traced,fullCount=audit['allDeclared'],policyCount=len(measured['masters']),usedMasters=len(audit['observedCounts']),
        placedInstances=sum(audit['observedCounts'].values()),rail=measured['rail']))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('web','placed','repo','output'): p.add_argument(k,type=Path)
    args=p.parse_args()
    run(*(v.resolve() for v in vars(args).values()))

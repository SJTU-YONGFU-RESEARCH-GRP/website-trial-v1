"""Read each selected DFF constraint against its contract and list unmeasured boundaries."""
import argparse
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_async_state_contract import verify as async_brackets
from m02_clock_state_binding import parent_request
from m02_release_state_binding import resolve
from m02_dff_pex_event import read_sources
from m02_ibex_finish_from_floorplan import checked, save
from sequential_bridge_contract import _bracket, expected_metrics


def measured_constraints(req):
    clock_request,_ = resolve(req)
    base = parent_request(clock_request)
    async_source = base.pop('asyncStateEvidence',None)
    data_source = base.pop('stateDataEvidence',None)
    if async_source:
        pulse = load(async_source)
        require(pulse['stateData']==data_source and load(pulse['request'])==base
                and pulse['master']==req['master'],'Different asynchronous constraint parent')
    if data_source:
        data = load(data_source)
        require(load(data['request'])==base and data['master']==req['master'],'Different data constraint parent')
        for arc, source in data['repeatedMeasurements'].items():
            job = load(source)
            require(job['master']==req['master'] and job['arc']==arc and job['request']==data['request']
                    and job['qualification']==data['qualification'] and job['source']==base['extractedDataEvidence']['arcs'][arc],
                    'Different data constraint selection')
            proof = job['measurement']['repeatedBracket']
            yield arc.replace('-','_D_'), source, proof['paths']
    if 'asyncStateEvidence' in req:
        source = req['asyncStateEvidence']
        proof = async_brackets(checked(source))
        yield proof['metric'], source, proof['paths']
    for level, source in req.get('clockStateEvidence',{}).items():
        scan = load(load(source)['measurement'])
        proof = load(scan['contractBrackets'])
        require(scan['level']==level and proof['request']==scan['request']
                and proof['metric']=='pulse_C_'+level,'Different clock constraint selection')
        yield proof['metric'], source, proof['paths']
    if 'releaseStateEvidence' in req:
        for kind, source in load(req['releaseStateEvidence'])['measurements'].items():
            proof = load(source)
            require(proof['metric']['identity'].split('_')[0]==kind,'Different release constraint selection')
            yield proof['metric']['identity'], source, proof['paths']


def coverage(qualification):
    web = read(qualification)
    release = load(web['releaseReadback'])
    require(release['coordinate']==web['coordinate'] and
            release['liberty']==load(web['plan'])['branches']['treatment']['liberty'],
            'Different selected research library')
    chain = load(web['chain'])
    require(chain['view']['data']['id']==web['candidate'] and chain['coordinate']==web['coordinate'],
            'Different web candidate')
    rows = {}
    seen = set()
    for master, selected in release['cells'].items():
        req = load(selected['template'])
        require(req['master']==master,'Different selected cell')
        contract = read_sources({'reset':16,'set':0}[req['asyncControl']['kind']])[0]['contract']
        metrics = {m['identity']:m for m in expected_metrics(contract).values() if m['category']=='constraint'}
        verified = {}
        for name, source, paths in measured_constraints(req):
            require(name in metrics and name not in verified and
                    set(paths) in ({'direct','independent'},{'libcharx','independent'}),'Unexpected constraint paths')
            for path in paths.values():
                runs = set()
                _bracket(path,metrics[name],runs)
                require(runs.isdisjoint(seen),'Endpoint acquisition reused across constraints or paths')
                seen.update(runs)
            verified[name] = dict(source=source,passingPs={side:row['value']*1e12 for side,row in paths.items()})
        rows[master] = dict(template=selected['template'],verified=verified,missing=sorted(metrics.keys()-verified.keys()))
    return dict(candidate=web['candidate'],coordinate=web['coordinate'],qualification=ref(qualification),
                liberty=release['liberty'],distinctRuns=len(seen),cells=rows)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    save(args.output,coverage(args.qualification.resolve()))

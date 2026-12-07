import copy,json
from pathlib import Path
import pytest
import sequential_latch_capacitance_v1 as a
from sequential_bridge_contract import make_contract,constraint_arcs,expected_metrics

def fixture(tmp_path):
    policies={x['id']:dict(passDirection='increasing',resolutionSeconds=1e-12,repeats=2,
        constraintAcceptanceCriterion=dict(kind='state_only')) for x in constraint_arcs('negative_latch')}
    c=make_contract('negative_latch',dict(D='D',G='GATE_N',Q='Q',VDD='VDD',VSS='VSS'),
        [dict(vddV=1.8,vssV=0.,temperatureC=25.,corner='tt')],
        dict(slewsSeconds=[1e-10],loadsFarads=[1e-14],constraintSlewsSeconds=[1e-10]),
        policies,dict(minimumDurationSeconds=1e-9,maximumSampleGapSeconds=2.5e-10))
    def put(name,value):
        p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(value if isinstance(value,str) else json.dumps(value))
        return a.ref(p)
    events={k:m for k,m in expected_metrics(c).items() if m['category']=='eventEnergy'}
    pairs={}
    for n,(key,m) in enumerate(events.items()):
        pair={};e=m['event'];role=e['input'];delta=1.8*(e['after'][role]-e['before'][role])
        for path in ('direct','independent'):
            base=str(n)+'/'+path+'/'
            names=['time']+(['v(sd_d)','v(sd_g)','v(sd_q)'] if path=='direct' else
                ['v(D)','v(GATE_N)','v(Q)'])+(['i(vin_'+role.lower()+')'] if path=='direct'
                else ['i(V'+c['pins'][role]+')'])
            rows=[]
            for tick in range(41):
                t=tick/4
                w=max(0.,min(1.,(t-4)/2))
                volts=[1.8*(e['before'][p]+(e['after'][p]-e['before'][p])*w) for p in ('D','G','Q')]
                current=-2e-15*delta/1e-9*max(0.,1-abs(t-5))
                rows.append([t*1e-9]+volts+[current])
            wave=put(base+'wave.dat',' '.join(names)+'\n'+'\n'.join(' '.join(map(str,r)) for r in rows))
            plan=dict(before=e['before'],after=e['after'],slewSeconds=1e-10,
                energyInterval=[3e-9,7e-9])
            spec=put(base+'spec.json',dict(plan=plan,meta=m,maximumStepSeconds=2.5e-10,
                baselineWindows=dict(before=[[1e-9,2e-9],[0.,1e-9]],
                    after=[[8e-9,9e-9],[9e-9,10e-9]])))
            deck=put(base+'deck.cir','independently prepared '+path)
            process=put(base+'process.json',dict(exitCode=0,runId=base))
            raw=-2e-15*delta
            measurement=put(base+'measurement.json',dict(spec=spec,waveform=wave,deck=deck,
                process=process,acquisitionPath=path,measuredInputT50Seconds=5e-9,
                signedDiagnosticInputChargeCoulombs=-raw,
                rawCharges={names[-1].lower():dict(savedCoulombs=raw,nativeCoulombs=raw)}))
            pair[path]=dict(measurement=measurement,spec=spec,waveform=wave,deck=deck,
                process=process,voltageColumn=names[1 if role=='D' else 2],currentColumn=names[-1])
        pairs[key]=pair
    evidence=put('paired-review.json',dict(scope='test-only'))
    return c,pairs,[evidence]

def test_complete_signed_fall_and_rise_inventory(tmp_path):
    c,p,r=fixture(tmp_path);result=a.assemble(c,p,binding_references=r)
    assert len(result['records'])==12
    assert all(v['value']==pytest.approx(2e-15) for v in result['records'].values())
    fall=[x for rows in result['provenance'].values() for x in rows
          if x['direct']['transform']['measurement']['edge']=='fall']
    assert fall and all(x['direct']['transform']['signedChargeIntoCellC']<0 and
        x['direct']['transform']['measuredSignedDeltaV']<0 for x in fall)
    assert not result['eligibleForFlow'] and not result['physicalBindingAuthoritative']

@pytest.mark.parametrize('mutation',['missing','extra','source','wave','wrongrole','state','polarity','paired'])
def test_fail_closed_on_inventory_artifact_or_semantic_mismatch(tmp_path,mutation):
    c,p,r=fixture(tmp_path);key=next(iter(p));v=p[key]['direct']
    if mutation=='missing':del p[key]
    elif mutation=='extra':p['extra']=copy.deepcopy(p[key])
    elif mutation=='source':Path(v['deck']['path']).write_text('modified')
    elif mutation=='wave':Path(v['waveform']['path']).unlink()
    elif mutation=='wrongrole':v['voltageColumn']='v(sd_g)'
    elif mutation=='state':
        d=json.loads(Path(v['spec']['path']).read_text());d['plan']['before']['Q']^=1
        Path(v['spec']['path']).write_text(json.dumps(d));v['spec']=a.ref(v['spec']['path'])
    else:
        v=p[key]['independent'] if mutation=='paired' else v
        d=json.loads(Path(v['measurement']['path']).read_text())
        d['signedDiagnosticInputChargeCoulombs']*=(-1 if mutation=='polarity' else 2)
        Path(v['measurement']['path']).write_text(json.dumps(d));v['measurement']=a.ref(v['measurement']['path'])
    with pytest.raises((ValueError,FileNotFoundError)):a.assemble(c,p,binding_references=r)

def test_no_extrapolation_or_missing_measurement_tail(tmp_path):
    with pytest.raises(ValueError):a.window([[0.,0.],[1.,1.],[2.,2.]],.5,2.01,1.)
    with pytest.raises(ValueError):a.window([[0.,0.],[1.01,1.],[2.,2.]],0.,2.,1.)



def test_actual_held_state_is_checked_not_only_declared_state(tmp_path):
    c,p,r=fixture(tmp_path);v=p[next(iter(p))]['direct']
    wave=Path(v['waveform']['path']);lines=wave.read_text().splitlines()
    altered=[lines[0]]
    for line in lines[1:]:
        row=line.split();row[3]=str(1.8-float(row[3]));altered.append(' '.join(row))
    wave.write_text('\n'.join(altered));v['waveform']=a.ref(wave)
    m=Path(v['measurement']['path']);data=json.loads(m.read_text())
    data['waveform']=v['waveform'];m.write_text(json.dumps(data));v['measurement']=a.ref(m)
    with pytest.raises(ValueError,match='full-state plateau'):
        a.assemble(c,p,binding_references=r)


@pytest.mark.parametrize('start,end', [(9,12), (1,4), (5,6)])
def test_clipping_cannot_hide_missing_raw_samples(start,end):
    rows=[[t,0.] for t in (0,1,2,10,11,12)]
    with pytest.raises(ValueError,match='raw waveform gap'):
        a.window(rows,start,end,2)
    assert a.window(rows,10,12,2)==rows[-3:]

"""Actual nominal latch record assembly for scoped diagnostic Liberty only.

Hash checks do not grant admission or replace the source/PV/PEX and waveform
verifiers. A tested censored pulse is explicitly different from a measured limit.
"""
import json
import math
from pathlib import Path
from sequential_bridge_contract import _rebuild, expected_metrics
from sequential_latch_capacitance_v1 import checked, difference, require, assemble as replay_caps
from sequential_liberty_v1 import serialize


def load(reference):
    return json.loads(checked(reference))


def references(value):
    """Authenticate referenced actual artifacts, retaining historical verdicts."""
    if isinstance(value, dict):
        if set(value)=={'path','sha256'}:
            checked(value)
        else:
            for item in value.values(): references(item)
    elif isinstance(value,list):
        for item in value: references(item)


def numeric(value):
    require(type(value) in (int,float) and math.isfinite(value),'nonfinite actual metric')
    return value


def timing_records(report_ref, expected):
    r=load(report_ref);references(r)
    require(r.get('timingDomainComplete') is True and r.get('finalInputRevalidation')=='passed',
            'actual timing domain/revalidation unavailable')
    comparison=load(r['comparison']);records={}
    required={m['identity']:k for k,m in expected.items() if m['category']=='timing'}
    require(set(comparison)==set(required),'exact actual eight timing metrics required')
    for name,key in required.items():
        pair=comparison[name]['fine']
        d=numeric(pair['direct']);i=numeric(pair['independent'])
        require(d>0 and i>0 and difference(d,i)<=.05,'actual timing fixed 5% failed')
        records[key]={'value':d,'unit':'s'}
    return records


def bracket_value(report_ref, identity, pass_direction):
    require(pass_direction in ('increasing','decreasing'),'declared constraint pass direction required')
    r=load(report_ref);references(r)
    require(r.get('arc', 'setup_D_rise' if 'directBracket' in r else None)==identity,
            'constraint arc identity mismatch')
    if 'bracket' in r:
        b=r['bracket'];passed=b['passedSeconds'];failed=b['failedSeconds'];cross=b['crossPath']
    else:
        a,b=r['directBracket'],r['independentBracket'];cross=r['crossPath']
        passed={'direct':a['passedSeconds'],'independent':b['passedSeconds']}
        failed={'direct':a['failedSeconds'],'independent':b['failedSeconds']}
    require(cross.get('limit')==.05 and cross.get('status')=='PASS' and
            numeric(cross['worstRelativeDifference'])<=.05,'constraint interval fixed 5% unavailable')
    trials=list(r['trials'])
    for path in ('direct','independent'):
        if path+'Bracket' in r:
            for row in r[path+'Bracket']['history']:
                for item in row['records']:
                    item=dict(item,path=path,coordinateSeconds=row['coordinateSeconds'])
                    if 'record' in item:item['measurement']=item.pop('record')
                    trials.append(item)
        require(numeric(passed[path])!=numeric(failed[path]),'unbracketed constraint')
        require((passed[path]>failed[path])==(pass_direction=='increasing'),
                'measured bracket contradicts declared pass direction')
        for coordinate,outcome in ((passed[path],True),(failed[path],False)):
            hits=[t for t in trials if t.get('path')==path and
                t.get('coordinateSeconds')==coordinate and t.get('passed') is outcome]
            require(len({t.get('runId') for t in hits if t.get('runId')})>=2,
                    'actual repeated final endpoint trials required')
            for trial in hits:authenticate_trial(trial)
    # Preserve the more restrictive passing bound, including signed offsets.
    select=max if pass_direction=='increasing' else min
    return select(numeric(passed['direct']),numeric(passed['independent'])),r


def leakage_value(pair, state):
    report=load(pair['report']);references(report)
    require(report.get('comparisons',{}).get(state)=='PASS' or
            (state=='G0D0Q0' and report.get('matrix',{}).get('status')=='PASS' and
             report['matrix'].get('comparisons')==12),'actual state comparison unavailable')
    authenticated=set()
    for owner in pair.get('artifactReports',[pair['report']]):
        owner_report=load(owner);folder=Path(owner['path']).parent
        for relative,sha in owner_report.get('artifacts',{}).items():
            ref={'path':str(folder/relative),'sha256':sha};checked(ref)
            authenticated.add((str(Path(ref['path']).resolve()),sha))
    values=[]
    for path in ('direct','independent'):
        c=load(pair[path]);references(c)
        require((str(Path(pair[path]['path']).resolve()),pair[path]['sha256']) in authenticated,
                'case not bound by retained report artifact inventory')
        require(c.get('status')=='PASS' and c['case']['state']['id']==state and
                c['case']['path']==('libcharx' if path=='independent' else 'direct') and
                c['metrics'].get('quietCheck') is True,
                'actual quiet state/path mismatch')
        power=numeric(c['metrics']['windows'][-1]['supplyPowerW'])
        require(power>=0,'negative actual leakage')
        values.append(power)
    require(difference(*values)<=.05,'leakage fixed 5% failed')
    return values[0]


def verify_high_pulse_runs(trials):
    """Repeated measurements must come from distinct simulator runs and waveform files."""
    folders, waves, ids = set(), set(), set()
    for trial in trials:
        if trial['path'] == 'direct':
            measurement = load(trial['measurement'])
            process = measurement['nativeProcess']
            folder = Path(trial['measurement']['path']).resolve().parent
            wave = Path(measurement['waveform']['path']).resolve(strict=True)
        elif trial['path'] == 'independent':
            folder = Path(trial['workDir']).resolve(strict=True)
            process = json.loads((folder/'process.json').read_bytes())
            wave = (folder/'wave.dat').resolve(strict=True)
        else:
            raise ValueError('Unexpected high-pulse measurement path')
        require(Path(process['cwd']).resolve() == folder and wave.parent == folder
                and process.get('exitCode') == 0, 'Pulse files differ from simulator working directory')
        stat = wave.stat()
        key = (stat.st_dev, stat.st_ino)
        require(folder not in folders and key not in waves and trial['runId'] not in ids,
                'Repeated high-pulse trial reused a run or waveform')
        folders.add(folder)
        waves.add(key)
        ids.add(trial['runId'])


def tested_high_width(record):
    """Conservative operational test, NEVER a threshold-comparison pass."""
    r=load(record);references(r)
    require(r.get('criterion')=='opaque-high-isolation-at-most-20-percent-and-postcapture-at-least-80-percent-v2' and
            r.get('boundary')=='UNKNOWN' and r.get('thresholdAgreement')=='UNAVAILABLE',
            'explicit censored pulse criterion required')
    trials=r['trials'];width=numeric(r['widthSeconds'])
    require(width>0,'positive tested width required')
    verify_high_pulse_runs(trials)
    for path in ('direct','independent'):
        hits=[t for t in trials if t.get('path')==path and t.get('passed') is True]
        require(len({t.get('runId') for t in hits if t.get('runId')})>=2,'repeated actual pulse predicates required')
        for t in hits:
            authenticate_trial(t)
            require(t['coordinateSeconds']==width,'mixed tested pulse coordinates')
            p=t['pulseCheck']
            require(p.get('status')=='PASS' and numeric(p['measuredWidthSeconds'])>0,
                    'actual pulse observation unavailable')
            require(abs(p['measuredWidthSeconds']-width)<=width*1e-10,
                    'tested pulse width does not match actual crossing')
    return width,dict(criterion=r['criterion'],testedWidthSeconds=width,
        thresholdBoundaryKnown=False,thresholdCrossPath5Percent='UNAVAILABLE',
        scope='tested conservative operating width; not a measured minimum',evidence=record)


def authenticate_trial(trial):
    if 'measurement' in trial:
        m=load(trial['measurement']);references(m)
        require(m.get('runId')==trial['runId'] and m.get('passed') is trial['passed'],
                'trial/measurement identity differs')
    else:
        folder=Path(trial['workDir'])
        for name,key in [('wave.dat','waveSha256'),('process.json','processSha256'),('bench.sp','deckSha256')]:
            checked({'path':str(folder/name),'sha256':trial[key]})
        process=json.loads((folder/'process.json').read_text())
        require(process.get('exitCode',process.get('returncode'))==0,'trial native process failed')


def assemble(request):
    c=_rebuild(request['contract'])
    require(c['kind']=='negative_latch' and len(c['conditions'])==1 and
        all(len(c['grids'][k])==1 for k in ('slewsSeconds','loadsFarads','constraintSlewsSeconds')),
        'nominal single-coordinate latch only')
    references(request)
    expected=expected_metrics(c,'full');records={};provenance={};missing=[]
    records.update(timing_records(request['timing'],expected))
    for key,m in expected.items():
        if m['category']!='constraint':continue
        name=m['identity']
        if name=='pulse_G_high':
            if 'measuredHighPulse' in request:
                from m02_selected_latch_width_scan import verified_high_pulse
                value,metadata=verified_high_pulse(request,m)
            elif request.get('testedHighPulse'):
                value,metadata=tested_high_width(request['testedHighPulse'])
            else:
                missing.append(name);continue
            provenance[key]=metadata
        elif name not in request['constraints']:
            missing.append(name);continue
        else:
            value,r=bracket_value(request['constraints'][name],name,
                                  c['bracketPolicies'][name]['passDirection'])
            provenance[key]={'evidence':request['constraints'][name],
                'criterion':r.get('protocolScope',r.get('criterion'))}
        records[key]={'value':value,'unit':'s'}
    return complete_records(request,c,expected,records,provenance,missing)


def complete_records(request,c,expected,records,provenance,missing):
    cap_request=load(request['capacitanceRequest']);caps=load(request['capacitanceResult'])
    references(cap_request);references(caps)
    require(cap_request['contract']==c,'capacitance contract/source domain mismatch')
    replay=replay_caps(c,cap_request['pairedEvents'],binding_references=cap_request['bindingReferences'])
    require(caps==replay,'cached capacitance differs from authenticated actual waveform replay')
    capkeys={k for k,m in expected.items() if m['category']=='capacitance'}
    require(set(caps['records'])==capkeys,'exact twelve-state capacitance inventory required')
    require(set(cap_request['pairedEvents'])=={k for k,m in expected.items() if m['category']=='eventEnergy'},
            'exact twelve-event measured inventory required')
    for key in capkeys:
        require(caps['records'][key]['unit']=='F' and numeric(caps['records'][key]['value'])>0,
                'invalid actual capacitance')
        records[key]=caps['records'][key];provenance[key]=caps['provenance'][key]
    for key,pair in cap_request['pairedEvents'].items():
        d=load(pair['direct']['measurement']);i=load(pair['independent']['measurement'])
        require(pair['direct']['process']!=pair['independent']['process'],'distinct event acquisitions required')
        for path,m in [('direct',d),('independent',i)]:
            for name in ('waveform','deck','process'):
                if name in m:require(m[name]==pair[path][name],'event acquisition artifact mismatch')
        a=numeric(d['signedDiagnosticInternalEnergyJoules'])
        b=numeric(i['signedDiagnosticInternalEnergyJoules'])
        require(difference(a,b)<=.05,'signed actual event energy fixed 5% failed')
        records[key]={'value':a,'unit':'J'};provenance[key]=pair
    for key,m in expected.items():
        if m['category']!='leakage':continue
        state='G'+str(m['state']['G'])+'D'+str(m['state']['D'])+'Q'+str(m['state']['Q'])
        if state not in request['leakage']:
            missing.append(state);continue
        records[key]={'value':leakage_value(request['leakage'][state],state),'unit':'W'}
        provenance[key]=request['leakage'][state]
    return emit(request,c,expected,records,provenance,missing,cap_request.get("powerStateReference","internal-state"))


def emit(request,c,expected,records,provenance,missing,power_state_reference="internal-state"):
    result=dict(schema='acg.scoped-latch-liberty-assembly.v1',records=records,
        provenance=provenance,missing=sorted(missing),domain=dict(conditions=c['conditions'],grids=c['grids']),
        eligibility='diagnostic_only',eligibleForFlow=False,eligibleForPpa=False,
        fullCharacterizationSatisfied=False,artifactAdmissionAuthoritative=False,
        pulseScope='low: post-close capture; high: conservative tested opaque-isolation width, unknown threshold',
        energyScope='signed differential-supply event energy, quiet subtracted, rising-Q Cload*dV^2 subtracted; Liberty partition experimental',
        limitations=['one nominal coordinate; downstream extrapolation is not characterized coverage',
            'full M2 5% measured high-pulse-boundary agreement remains unavailable',
            'source/PV/PEX and complete empirical-budget authority remain with pinned external verifiers'])
    measured = 'measuredHighPulse' in request
    if measured:
        result['pulseScope']='high: measured opaque-isolation boundary; low: post-close capture'
        result['limitations'].remove('full M2 5% measured high-pulse-boundary agreement remains unavailable')
    if not missing:
        require(set(records)==set(expected),'complete actual metric inventory required')
        energy={k:records[k] for k,m in expected.items() if m['category']=='eventEnergy'}
        text=serialize(c,records,energy,cell_name=request['cellName'],area_um2=request['areaUm2'],
            energy_policy='diagnostic-v2-edge-partition-unverified',power_state_reference=power_state_reference)
        header = ('/* Scoped measured high-pulse boundary. */' if measured else
                  '/* Scoped conservative high-pulse operating width; unknown intrinsic minimum. */')
        result['liberty']=header+'\n'+text
        result['status']='SCOPED_DIAGNOSTIC_LIBERTY_READY'
    else:result['status']='MISSING_ACTUAL_MEASUREMENTS'
    references(request)
    return result

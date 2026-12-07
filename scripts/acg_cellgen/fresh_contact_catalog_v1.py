"""Host-only exact-source contact observations for fresh selected logical masters.

Reuses the pinned flat census. Tap-bearing/hierarchical cells stay unavailable;
absence is not connectivity, body-distance, latchup, row or PV qualification.
"""
import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from fractions import Fraction

import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import fresh_branch_mapping_v1 as mapping
from support_role_resolver import lef_blocks, one

SCHEMA='acg.fresh-contact-catalog-generation.v1'
KEYS={'schemaVersion','officialLibrary','officialLef','officialGds','commonGds','previousCatalog','censusHelper','unitsHelper','sources'}


def sources():
    # The only non-stdlib code used by interface()/flat census generation.
    root=Path(__file__).resolve().parent
    return [proof.reference(root/n) for n in ('fresh_contact_catalog_v1.py','fresh_branch_mapping_v1.py',
        'support_role_resolver.py','generic_latch_map.py','paired_stage_provenance_v1.py','paired_staged_flow_v1.py')]


def load_helper(ref,name):
    spec=importlib.util.spec_from_file_location(name,proof.checked(ref))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def helper_pair(request):
    units=load_helper(request['unitsHelper'],'fresh_contact_units')
    old=sys.modules.get('gds_units');sys.modules['gds_units']=units
    try:census=load_helper(request['censusHelper'],'fresh_contact_census')
    finally:
        if old is None:sys.modules.pop('gds_units',None)
        else:sys.modules['gds_units']=old
    return census,units


def typed_pg(body):
    pg={}
    for pin,p in lef_blocks(body,'PIN').items():
        uses=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',p)
        if len(uses)>1:raise ValueError('ambiguous pin USE')
        use=uses[0].upper() if uses else 'SIGNAL'
        if use in ('POWER','GROUND'):pg[pin]='VDD' if use=='POWER' else 'VSS'
        elif use not in ('SIGNAL','CLOCK'):raise ValueError('unknown pin USE')
    if set(pg.values())!={'VDD','VSS'}:raise ValueError('both typed supplies required')
    return pg


def frame(body):
    size=one(r'(?im)^\s*SIZE\s+(\S+)\s+BY\s+(\S+)\s*;',body,'actual selected LEF size')
    if any(Fraction(v)<=0 for v in size):raise ValueError('positive LEF dimensions required')
    origins=re.findall(r'(?im)^\s*ORIGIN\s+(\S+)\s+(\S+)\s*;',body)
    if len(origins)>1 or any(Fraction(v) for pair in origins for v in pair):raise ValueError('zero local LEF origin required')
    return dict(widthUm=size[0],heightUm=size[1])


def observe(census,record,dimensions):
    # A rejected geometry has its own explicit observation, never an absence flag.
    try:return census.classify(record,dimensions)
    except ValueError as error:
        return dict(status='UNSUPPORTED_LOCAL_CONTACT_OBSERVATION',reason=str(error),
            contacts=[],localTapGeometryAbsent=False,sourceRecord=record)


def nwell_components(record):
    result=[]
    for p in record['polygons'].get('(64, 20)',[]):
        xy=p['xy']
        if p['type']!=8 or not xy:raise ValueError('unsupported nwell element; no polygon inference')
        result.append(dict(rectDbu=[min(v[0] for v in xy),min(v[1] for v in xy),max(v[0] for v in xy),max(v[1] for v in xy)],
            vddConnectedTapComponents=0,geometryKind='source-polygon-bounding-rectangle',sourcePolygonDbu=xy))
    return result


def recheck(request_ref):
    q=proof.read(request_ref)
    if set(q)!=KEYS or q['schemaVersion']!=SCHEMA or q['sources']!=sources():raise ValueError('exact generation request/source closure required')
    for k in KEYS-{'schemaVersion','sources'}:proof.checked(q[k])
    return q


def observations(request_ref):
    q=recheck(request_ref);census,units=helper_pair(q)
    old=proof.read(q['previousCatalog'])
    if old.get('schemaVersion')!='acg.master-local-body-contact-catalog.v1':raise ValueError('previous contact source catalog schema')
    lef=proof.checked(q['officialLef']).read_text();macros=lef_blocks(lef,'MACRO')
    interface=mapping.interface(proof.checked(q['officialLibrary']).read_text(),lef)
    names=sorted(interface['masters']);source=census.scan(proof.checked(q['officialGds']),names)
    common=census.scan(proof.checked(q['commonGds']),names)
    _,unit_evidence=units.encoded_units(proof.checked(q['officialGds']))
    result={}
    for n in names:
        # Membership/absence observation only. Existing bundle's full geometry proof
        # remains separate; differing DBUs are never interpreted as identical XY.
        if source[n]['layerElements']!=common[n]['layerElements'] or source[n]['references']!=common[n]['references']:
            raise ValueError('common/source structure layer inventory differs '+n)
        body=macros[n];dim=frame(body)
        result[n]=dict(observe(census,source[n],dim),typedPg=typed_pg(body),dimensionsUm=dim,
            commonStructureObserved=True)
    preserved={n:copy.deepcopy(e) for n,e in old['masters'].items() if e['sourceGds']!=q['officialGds']}
    if len(preserved)!=8 or set(preserved)&set(names):raise ValueError('exact eight disjoint existing research entries required')
    for e in preserved.values():
        for key in ('sourceGds','lef','frameEvidence'):proof.checked(e[key])
    recheck(request_ref)
    return q,result,preserved,dict(**unit_evidence,nominalDbuUm='0.001',coordinateMutation=False),interface


def execute(request_ref,output):
    q,observed,preserved,unit_evidence,interface=observations(request_ref)
    out=Path(output)
    if out.resolve()!=out:raise ValueError('canonical exclusive output required')
    out.mkdir(exist_ok=False)
    census_ref=flow.write_new(out/'census.json',dict(schemaVersion=SCHEMA,request=request_ref,
        masters=observed,unitInterpretation=unit_evidence,commonGds=q['commonGds'],
        commonComparison='structure membership/layer counts only; no new complete union-equivalence claim',
        nativeEdaExecuted=False,eligibleForFlow=False,bodyDistanceQualification=False))
    masters=dict(preserved)
    for n,value in observed.items():
        supported=value['status']=='OBSERVED_NO_LOCAL_TAP_GEOMETRY'
        masters[n]=dict(sourceGds=q['officialGds'],lef=q['officialLef'],frameEvidence=census_ref,
            frame='master-local',frameMethod='raw236/0-extent-exact-selected-LEF-zero-origin' if supported else 'unavailable',
            dbuUm='0.001',unitInterpretation=unit_evidence,contacts=[],typedPg=value['typedPg'],
            nwellComponents=nwell_components(value['sourceRecord']) if supported else [],
            status=value['status'],localTapGeometryAbsent=supported,
            **({} if supported else dict(reason=value['reason'])))
    unsupported=sorted(n for n,v in observed.items() if v['status']!='OBSERVED_NO_LOCAL_TAP_GEOMETRY')
    counts=dict(officialMappable=len(observed),officialObservedAbsent=len(observed)-len(unsupported),
        officialUnsupported=len(unsupported),researchPreserved=len(preserved),totalEntries=len(masters))
    catalog_ref=flow.write_new(out/'master-local-contact-catalog.json',dict(schemaVersion='acg.master-local-body-contact-catalog.v1',
        status='SOURCE_LOCAL_CONTACT_OBSERVATIONS',masters=masters,counts=counts,
        unsupportedContactMasters=unsupported,previousCatalog=q['previousCatalog'],officialCensus=census_ref,
        inputs=[q[k] for k in sorted(KEYS-{'schemaVersion','sources'})]+q['sources'],
        coverageComplete=not unsupported,eligibleForFlow=False,bodyDistanceQualification=False,
        limitations=['Unknown/tap-bearing/hierarchical masters fail provider_mode; no missing observation becomes external.',
            'Source-local contact observations only; no whole-row/body-distance/latchup/PG/PV qualification.']))
    # Exact equality of all original research entries, including source evidence.
    if any(proof.read(catalog_ref)['masters'][n]!=v for n,v in preserved.items()):raise ValueError('research source entries changed')
    recheck(request_ref)
    receipt=flow.write_new(out/'receipt.json',dict(schemaVersion=SCHEMA,request=request_ref,census=census_ref,catalog=catalog_ref,
        counts=counts,unsupportedContactMasters=unsupported,researchEntriesUnchanged=True,nativeEdaExecuted=False,
        eligibleForFlow=False,bodyDistanceQualification=False))
    return receipt


if __name__=='__main__':
    if len(sys.argv)!=4:raise SystemExit('request-path request-sha256 exclusive-output')
    print(json.dumps(execute(dict(path=sys.argv[1],sha256=sys.argv[2]),sys.argv[3]),sort_keys=True))

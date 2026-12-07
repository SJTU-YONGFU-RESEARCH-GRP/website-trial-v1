"""Verify server-owned scoped R0 SITE/followpin geometry evidence.

Only complete source-bound platform producer results are eligible. This does
not establish body-contact distance, arbitrary placement or routed signoff.
"""
from research_site_pdn_geometry_v1 import checked, derive, hash_large


class SitePdnEvidenceError(ValueError):
    pass


def _names(value):
    if type(value) is not list or not value or any(type(n) is not str or not n for n in value) or len(set(value)) != len(value):
        raise SitePdnEvidenceError('unique nonempty selected master inventory required')
    return set(value)


def _rect(value):
    if type(value) is not list or len(value) != 4 or any(type(x) is not int for x in value):
        raise SitePdnEvidenceError('integer DBU rectangle required')
    x0,y0,x1,y1=value
    if x0>=x1 or y0>=y1: raise SitePdnEvidenceError('empty rectangle')
    return value


def inspect(request):
    """Validate pinned inputs and observations; never confer admission.

    selectedMasters is the *complete* selected inventory from the authoritative
    caller, not the intersection of requested and available names. Observations
    remain untrusted until an independent trusted producer authenticates them.
    """
    keys={'schemaVersion','technologyLef','selectedLef','commonGds','policy','selectedMasters','observations'}
    if type(request) is not dict or set(request)!=keys or request['schemaVersion']!='acg.scoped-site-pdn-observation-request.v1':
        raise SitePdnEvidenceError('invalid observation request')
    policy=request['policy']
    if policy != {'orientations':['R0'],'rowPitchHeights':2,'railPolicy':'continuous-followpin-bridges-gaps-v1'}:
        raise SitePdnEvidenceError('only exact R0 fixture policy is supported')
    tech=checked(request['technologyLef']).decode(); lef=checked(request['selectedLef']).decode()
    hash_large(request['commonGds'])
    required=_names(request['selectedMasters'])
    geometry=derive(tech,lef,request['selectedMasters'])
    masters=geometry['masters']
    by_name={m['name']:m for m in masters}
    if len(by_name)!=len(masters) or set(by_name)!=required:
        raise SitePdnEvidenceError('selected LEF master inventory differs from complete requested inventory')
    obs=request['observations']
    if type(obs) is not dict or set(obs)!={'instances','stripes'} or type(obs['instances']) is not list or type(obs['stripes']) is not list:
        raise SitePdnEvidenceError('invalid observation structure')
    stripe=[]
    for s in obs['stripes']:
        if type(s) is not dict or set(s)!={'net','layer','rectDbu'} or s['net'] not in ('POWER','GROUND') or type(s['layer']) is not str:
            raise SitePdnEvidenceError('invalid stripe')
        stripe.append((s['net'],s['layer'],_rect(s['rectDbu'])))
    seen={}; rail=geometry['rail']; site=geometry['site']
    for i in obs['instances']:
        if type(i) is not dict or set(i)!={'name','master','orientation','originDbu'} or type(i['name']) is not str or not i['name'] or i['name'] in seen or i['master'] not in required:
            raise SitePdnEvidenceError('invalid or duplicate instance')
        if i['orientation']!='R0': raise SitePdnEvidenceError('orientation outside measured R0 scope')
        xy=i['originDbu']
        if type(xy) is not list or len(xy)!=2 or any(type(x) is not int for x in xy): raise SitePdnEvidenceError('invalid instance origin')
        if xy[0] % site['widthDbu'] or xy[1] % site['heightDbu']: raise SitePdnEvidenceError('instance off site grid')
        for kind in ('POWER','GROUND'):
            for r in geometry['edgeRailEvidence'][i['master']][kind]['rectangles']:
                x0,y0,x1,y1=xy[0]+r[0],xy[1]+r[1],xy[0]+r[2],xy[1]+r[3]
                if not any(net==kind and layer==rail['layer'] and max(x0,b[0])<min(x1,b[2]) and max(y0,b[1])<min(y1,b[3]) for net,layer,b in stripe):
                    raise SitePdnEvidenceError('stripe does not contact selected PG segment')
        seen[i['name']]=i['master']
    if set(seen.values()) != required: raise SitePdnEvidenceError('observation omits selected master')
    # Recheck source bytes after analysis; caller cannot provide a status flag.
    checked(request['technologyLef']); checked(request['selectedLef']); hash_large(request['commonGds'])
    return {'schemaVersion':'acg.scoped-site-pdn-observation-result.v1',
            'status':'UNAVAILABLE','geometryObservation':'R0_CONTACTS_RECOMPUTED',
            'selectedMasters':sorted(required),'orientations':['R0'],
            'inputs':{k:request[k] for k in ('technologyLef','selectedLef','commonGds','policy')},
            'missing':['trusted producer process and source closure',
                       'authenticated native instances and actual stripe readback',
                       'source-bound GDS/LEF PG geometry replay',
                       'approved body-contact/distance and row-context policy'],
            'scope':'Finite observed R0 representatives only; no post-route, IR or signoff claim'}


def verify(request, registry_ref, *, expected_registry_sha256):
    """Verify a server-pinned producer record; no candidate-selected authority.

    Registry producer records are issued by the server after it has independently
    authenticated platform jobs, source closures and output ownership.
    The server creates the registry from owned successful platform artifacts.
    """
    import hashlib
    import json
    if type(expected_registry_sha256) is not str or registry_ref.get('sha256') != expected_registry_sha256:
        raise SitePdnEvidenceError('trusted registry pin required')
    registry=json.loads(checked(registry_ref))
    if type(registry) is not dict or set(registry)!={'schemaVersion','records'} or registry['schemaVersion']!='acg.site-pdn-producer-registry.v1' or type(registry['records']) is not list:
        raise SitePdnEvidenceError('invalid trusted producer registry')
    canonical=lambda x: json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
    digest=hashlib.sha256(canonical(request)).hexdigest()
    matches=[r for r in registry['records'] if type(r) is dict and r.get('requestSha256')==digest]
    if len(matches)!=1: raise SitePdnEvidenceError('exact trusted producer record absent or ambiguous')
    record=matches[0]
    if set(record)!={'requestSha256','fixtureReport','fixtureReceipt','physicalMeasurement','physicalReceipt'}:
        raise SitePdnEvidenceError('invalid producer record')
    report=json.loads(checked(record['fixtureReport']))
    physical=json.loads(checked(record['physicalMeasurement']))
    for receipt_key,output_key in (('fixtureReceipt','fixtureReport'),('physicalReceipt','physicalMeasurement')):
        receipt=json.loads(checked(record[receipt_key]))
        if type(receipt) is not dict or set(receipt)!={'schemaVersion','output','ownerId','jobId','resultId','exitCode','sourceClosure'} or receipt['schemaVersion']!='acg.site-pdn-platform-result-receipt.v1' or receipt['output']!=record[output_key] or receipt['exitCode']!=0 or any(type(receipt[k]) is not str or not receipt[k] for k in ('ownerId','jobId','resultId')) or type(receipt['sourceClosure']) is not list or not receipt['sourceClosure']:
            raise SitePdnEvidenceError('untrusted or incomplete owned process receipt')
        for ref in receipt['sourceClosure']: hash_large(ref)
    if report.get('schemaVersion')!='acg.common-site-pdn.v1' or report.get('inputSha256',{}).get('tech')!=request['technologyLef']['sha256'] or report.get('inputSha256',{}).get('lef')!=request['selectedLef']['sha256']:
        raise SitePdnEvidenceError('fixture input mismatch')
    raw_instances=report.get('observedInstances'); raw_stripes=report.get('nativePdnShapes')
    if raw_instances!=request['observations']['instances'] or raw_stripes!=request['observations']['stripes']:
        raise SitePdnEvidenceError('fixture observation mismatch')
    if physical.get('schemaVersion') not in ('acg.research-site-pdn-measurement.v1','acg.site-pdn-selected-measurement.v1') or physical.get('status')!='PRE_RUN_RAIL_SITE_GEOMETRY_MEASURED':
        raise SitePdnEvidenceError('missing physical measurement')
    physical_request=json.loads(checked(physical['request']))
    if any(physical_request.get(k)!=request[k] for k in ('technologyLef','selectedLef','commonGds')) or physical_request.get('placement')!=request['policy']:
        raise SitePdnEvidenceError('physical input or policy mismatch')
    if physical['schemaVersion']=='acg.site-pdn-selected-measurement.v1' and (physical_request.get('fixture')!=record['fixtureReport'] or physical_request.get('selectedMasters')!=request['selectedMasters']):
        raise SitePdnEvidenceError('physical fixture or selected inventory mismatch')
    masters=physical.get('masters')
    if type(masters) is not dict or set(masters)!=_names(request['selectedMasters']):
        raise SitePdnEvidenceError('physical measurement master coverage differs')
    for item in masters.values():
        if ((physical['schemaVersion']=='acg.research-site-pdn-measurement.v1' and (item.get('physicalUnionExact') is not True or item.get('labelsExact') is not True)) or (physical['schemaVersion']=='acg.site-pdn-selected-measurement.v1' and item.get('pgGeometryVerified') is not True) or set(item.get('typedSupplies',{}))!={'VDD','VSS'}):
            raise SitePdnEvidenceError('incomplete per-master physical measurement')
    result=inspect(request)
    result.update(status='SCOPED_R0_SITE_PDN_PASS',missing=[],producerRegistry=registry_ref,
                  scope='Observed R0 representative PG contacts and selected GDS/LEF PG geometry only; no arbitrary placement, body-distance, post-route, IR or signoff claim')
    return result

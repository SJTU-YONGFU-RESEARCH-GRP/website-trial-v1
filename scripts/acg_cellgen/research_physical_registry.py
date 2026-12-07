"""Platform-owned, content-addressed physical witness consumption; no native calls."""
import hashlib
import json
from pathlib import Path

SOURCE_NAMES=('research_admission.py','research_physical_registry.py','research_physical_latch.py','research_physical_prepare.py',
              'gds_source_frame.py','latch_row_pair.py','latch_row_pair_flatten.py','pv_sky130.py')
ARTIFACTS={'sourceGds','normalizedGds','sourceLef','boundary','layerMap','lefEvidence',
           'sourceReference','pairGds','pairReference','drcMr','drcFeol','lvsdb','extracted','reference','lvsLog'}
PROVENANCE={'pvRequest','pvPlan','pvArgv','pvSummary','profile','pdkInventory','imageInspection',
            'pvDriver','pvBackend','drcDeck','feolDeck','lvsDeck'}
class MissingPhysical(ValueError):pass

MASTER='research_hierarchical_latch'
PAIR='research_latch_r0_mx_pair'
ACTUAL_SHA={'sourceGds':'dfdac9d680678607c6f8af174648aa6f307b4ce92f615910ccfbbe2982931666','normalizedGds':'963520b7b18bda047ded66a4a92aebb9a7975b93a670adff74dccf5d87561e42','sourceLef':'5016a981038fb370947ee3250a4b0c1e92ccf7db1e49bbb031930a402950edd1','pairGds':'83c5f794c08d368908faeda07e7fb5419a1344b22b30d98f09233354c15b74c0'}

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()

def key_for(request):
    return hashlib.sha256(canonical(request)).hexdigest()

def load_request(ref):
    from research_admission import read_json,checked,exact
    r=read_json(ref)
    exact(r,('schemaVersion','artifacts','provenance','sources','tool'),'physical request')
    if r['schemaVersion']!='acg.latch-physical-request.v1':raise MissingPhysical('physical producer not supported')
    exact(r['artifacts'],ARTIFACTS,'physical artifacts');exact(r['provenance'],PROVENANCE,'physical provenance')
    if type(r['sources']) is not list or len(r['sources'])!=len(SOURCE_NAMES):raise ValueError('physical checker closure incomplete')
    for name,item in zip(SOURCE_NAMES,r['sources']):
        if checked(item)!=Path(__file__).resolve().with_name(name):raise ValueError('physical checker source mismatch')
    for item in [*r['artifacts'].values(),*[v for k,v in r['provenance'].items() if k!='feolDeck'],r['tool']]:checked(item)
    exact(r['provenance']['feolDeck'],('imageId','path','sha256'),'image-internal FEOL deck')
    if any(r['artifacts'][key]['sha256']!=sha for key,sha in ACTUAL_SHA.items()):raise ValueError('unsupported actual latch package')
    boundary=read_json(r['artifacts']['boundary'])
    if (boundary.get('topcell')!=MASTER or boundary.get('dbuUm')!='0.001'
        or boundary.get('sizeDbu')!=[54630,2700] or boundary.get('sourceOriginDbu')!=[1890,3400]
        or boundary.get('sourceGdsSha256')!=r['artifacts']['sourceGds']['sha256']):
        raise ValueError('only exact actual latch source frame supported')
    if r['artifacts']['sourceReference']['sha256']!='b3b473b27468b2c5579af4b7500c3116f69b7da6a2af725b4fdab8505ea613dc':
        raise ValueError('actual original latch source required')
    summary=read_json(r['provenance']['pvSummary'])
    if summary.get('layout_topcell')!=PAIR or summary.get('gds_hash')!='sha256:'+r['artifacts']['pairGds']['sha256']:
        raise ValueError('PV actual GDS/top binding mismatch')
    decks=summary.get('drc',{}).get('decks',[])
    if len(decks)!=2:raise ValueError('both DRC deck identities required')
    for item,name,report in zip(decks,('drcDeck','feolDeck'),('drcMr','drcFeol')):
        if item.get('deck_sha256')!=r['provenance'][name]['sha256'] or item.get('report_sha256')!=r['artifacts'][report]['sha256']:
            raise ValueError('DRC artifact/deck binding mismatch')
    if summary.get('lvs',{}).get('deck_sha256')!=r['provenance']['lvsDeck']['sha256']:
        raise ValueError('LVS deck binding mismatch')
    profile=read_json(r['provenance']['profile'])
    for name,asset in (('pvDriver','driver'),('drcDeck','drc_deck'),('feolDeck','feol_deck'),('lvsDeck','lvs_deck')):
        if profile.get('assets',{}).get(asset,{}).get('sha256')!=r['provenance'][name]['sha256']:
            raise ValueError('PV mounted profile asset mismatch')
    argv=read_json(r['provenance']['pvArgv']);image=read_json(r['provenance']['imageInspection'])
    if not isinstance(argv,list) or 'sha256:'+image.get('id','') not in argv:raise ValueError('PV image binding mismatch')
    if r['provenance']['feolDeck']['imageId']!='sha256:'+image['id'] or r['provenance']['feolDeck']['path']!=profile['assets']['feol_deck']['path']:raise ValueError('image-internal FEOL binding mismatch')
    plan=read_json(r['provenance']['pvPlan'])
    for name,source in (('pairGds','pairGds'),('pairReference','pairReference')):
        if plan.get('refs',{}).get(name)!=r['artifacts'][source]:raise ValueError('PV plan source binding differs')
    if plan.get('refs',{}).get('profile')!=r['provenance']['profile'] or plan.get('refs',{}).get('lvsDeck')!=r['provenance']['lvsDeck']:
        raise ValueError('PV plan mounted profile/deck differs')
    mounts=[argv[i+1] for i,item in enumerate(argv[:-1]) if item=='-v']
    for name,destination in (('pvDriver','/opt/acg/sky130/pv_sky130.py'),('pvBackend','/src/proj/autocellgen-MR/scripts/pv/backends/sky130.py'),('profile','/profile.json'),('lvsDeck','/pdk/libs.tech/klayout/lvs/sky130.lvs')):
        if r['provenance'][name]['path']+':'+destination+':ro' not in mounts:raise ValueError('actual PV mount binding differs')
    inventory=read_json(r['provenance']['pdkInventory']);root=Path(inventory['root'])
    if str(root)+':/pdk:ro' not in mounts:raise ValueError('actual PDK mount binding differs')
    if not root.is_absolute() or root.resolve()!=root or not isinstance(inventory.get('entries'),list):raise ValueError('PDK closure root invalid')
    expected={item['relative']:item for item in inventory['entries']}
    actual={str(path.relative_to(root)):path for path in root.rglob('*')}
    if len(expected)!=len(inventory['entries']) or set(expected)!=set(actual):raise ValueError('PDK closure membership differs')
    for rel,item in expected.items():
        path=actual[rel]
        if path.is_symlink():raise ValueError('PDK closure symlink')
        if item['type']=='file':checked({'path':str(path),'sha256':item['sha256']})
        elif item['type']!='directory' or not path.is_dir():raise ValueError('PDK closure type differs')
    return r

def host_facts(request):
    """Recompute retained XML and source facts. No summary pass flag is authority."""
    from research_admission import checked
    from latch_row_pair import paired_reference
    from pv_sky130 import check_named_ports,value
    import xml.etree.ElementTree as ET
    a=request['artifacts']
    counts={}
    for name in ('drcMr','drcFeol'):
        root=ET.fromstring(checked(a[name],16*1024*1024).read_bytes())
        if root.tag!='report-database' or root.find('items') is None:raise ValueError('invalid DRC XML report')
        counts[name]=len(root.findall('./items/item'))
        if counts[name]:raise ValueError('actual DRC XML markers present')
    original=checked(a['sourceReference']).read_text()
    pair=checked(a['pairReference']).read_text()
    expected,_=paired_reference(original)
    if pair!=expected:raise ValueError('actual pair source differs from original 18-MOS cloning')
    native=checked(a['reference']).read_text();extracted=checked(a['extracted']).read_text()
    ports=check_named_ports(native,extracted,PAIR)
    if not ports['pass'] or len(ports['expected'])!=8:raise ValueError('actual extracted named ports differ')
    from collections import Counter
    from decimal import Decimal
    def devices(text,scale):
        cards=[line.split() for line in text.splitlines() if line.strip() and line.lstrip()[0].lower()=='m']
        result=[]
        for card in cards:
            params={k.lower():v for token in card[6:] if '=' in token for k,v in [token.split('=',1)]}
            result.append((card[5].casefold(),str(Decimal(str(value(params['w'])))*scale),str(Decimal(str(value(params['l'])))*scale)))
        return Counter(result)
    # Native extracted W/L use micrometres, reference W/L use metres.
    def normalized(counter):return Counter({(m,Decimal(w),Decimal(l)):n for (m,w,l),n in counter.items()})
    reference_devices=normalized(devices(native,Decimal(1)))
    extracted_devices=normalized(devices(extracted,Decimal('0.000001')))
    if sum(reference_devices.values())!=36 or reference_devices!=extracted_devices:
        raise ValueError('actual source/extracted MOS models or W/L differ')
    from pv_sky130 import reference as native_reference
    expected_native=native_reference(pair,PAIR,1).splitlines()
    actual_native=[line.strip() for line in native.splitlines() if line.strip() and not line.lstrip().startswith('*')]
    if actual_native[:-1]!=expected_native[:-1] or not actual_native[-1].lower().startswith('.ends'):
        raise ValueError('native reference is not exact original-source conversion')
    log=checked(a['lvsLog']).read_text()
    if 'Netlists match' not in log:raise ValueError('native LVS comparison did not complete')
    return {'drcXmlCounts':counts,'namedPorts':ports['expected'],'sourceMosCount':36,
            'sourceReferenceSha256':a['sourceReference']['sha256']}

def validate_witness(witness,request):
    from research_admission import exact
    exact(witness,('schemaVersion','requestKey','master','observed','facts','geometry','pinPairs','limitations'),'physical witness')
    if witness['schemaVersion']!='acg.latch-physical-witness.v1' or witness['requestKey']!=key_for(request) or witness['master']!=MASTER:
        raise ValueError('physical witness identity mismatch')
    if witness['facts']!=host_facts(request):raise ValueError('physical witness retained facts differ')
    o=witness['observed']
    if o!={'rowHeightDbu':2700,'widthDbu':54630,'dbuUm':'0.001','sourceOriginDbu':[1890,3400],
           'orientations':['R0','MX'],'pairOriginsDbu':[[0,0],[0,5400]],'nominalHeightTracks':9}:
        raise ValueError('unsupported observed latch geometry')
    g=witness['geometry']
    if type(g) is not dict or set(g)!= {'sourceRecordHash','normalizedRecordHash','pairRecordHash','mappedAreasDbu2','labelCoverage','pgInteraction','lvsDevicePairCount'}:
        raise ValueError('physical geometry transcript absent')
    for name in ('sourceRecordHash','normalizedRecordHash','pairRecordHash'):
        if type(g[name]) is not str or len(g[name])!=64:raise ValueError('geometry record digest absent')
    if set(g['mappedAreasDbu2'])!={'met1','met2','met3','via','via2'} or set(g['labelCoverage'])!={'D','GATE_N','Q','VDD','VSS'}:
        raise ValueError('physical geometry coverage incomplete')
    if type(g['lvsDevicePairCount']) is not int or g['lvsDevicePairCount']!=witness['facts']['sourceMosCount']:raise ValueError('actual LVSDB device match count differs from checked source')
    pg=g['pgInteraction']
    if type(pg) is not dict or set(pg)!={'vddOverlapAreaDbu2','vssOverlapAreaDbu2','distinctPortOverlapCount'} or type(pg['vddOverlapAreaDbu2']) is not int or pg['vddOverlapAreaDbu2']<=0 or pg['vssOverlapAreaDbu2']!=0 or pg['distinctPortOverlapCount']!=0:raise ValueError('PG interaction geometry absent')
    pairs=witness['pinPairs'];wanted={p.casefold() for p in witness['facts']['namedPorts']}
    if (type(pairs) is not list or len(pairs)!=8 or {str(p[0]).casefold() for p in pairs}!=wanted
        or any(len(p)!=3 or str(p[0]).casefold()!=str(p[1]).casefold() or p[2]!='Match' for p in pairs)):
        raise ValueError('actual LVSDB exact pin correspondence absent')
    return witness

def registered_unit(registry_ref,key):
    """The registry ref is pinned administrator context, never a candidate field."""
    from research_admission import read_json,checked,exact
    registry=read_json(registry_ref)
    exact(registry,('schemaVersion','records'),'platform physical registry')
    if registry['schemaVersion']!='acg.platform-physical-registry.v1' or type(registry['records']) is not list:
        raise ValueError('invalid platform physical registry')
    entries=[e for e in registry['records'] if e.get('key')==key]
    if len(entries)!=1:raise MissingPhysical('physical cache key not registered by platform')
    entry=exact(entries[0],('key','request','witness'),'registered physical record')
    request=load_request(entry['request'])
    if key_for(request)!=key:raise ValueError('registered physical request differs')
    witness=validate_witness(read_json(entry['witness']),request)
    checked(registry_ref);load_request(entry['request']);checked(entry['witness'])
    return request,witness

def selected_geometry(evidence,plan,branch,masters,registry_ref,scope=None):
    from research_admission import exact
    exact(evidence,('kind','packages'),'selected physical evidence')
    if evidence['kind'] not in ('registered-physical.v1','registered-latch-physical.v1') or type(evidence['packages']) is not list:
        raise ValueError('unsupported selected physical evidence')
    if registry_ref is None:raise MissingPhysical('platform physical registry not configured')
    if len(evidence['packages'])!=len(masters):raise MissingPhysical('physical coverage missing for selected masters')
    covered=set();proofs=[]
    for package in evidence['packages']:
        exact(package,('master','key'),'physical package')
        request,witness=registered_unit(registry_ref,package['key'])
        master=package['master']
        if master!=witness['master'] or master in covered:raise ValueError('wrong or duplicate physical master')
        if scope is not None:
            from research_admission import read_json
            vector=read_json(scope['vector'])['parameters']
            if vector['heightTracks']!=witness['observed']['nominalHeightTracks']:raise ValueError('selected architecture height differs from physical package')
            if not set(scope['placement']['orientations'])<=set(witness['observed']['orientations']):raise MissingPhysical('requested physical orientation not covered')
        covered.add(master);a=request['artifacts']
        # Combined GDS membership and assembled LEF extraction require a separate checker.
        if plan['common']['gds']!=a['normalizedGds'] or plan['branches'][branch]['lef']!=a['sourceLef']:
            raise MissingPhysical('selected common-GDS membership/LEF package not proven')
        proofs.append({'master':master,'key':package['key'],'observed':witness['observed'],'unprovenVectorFields':['accessCount','accessPhase','arrangement','nfetVth0Scale']})
    if covered!=set(masters):raise MissingPhysical('physical coverage missing for selected masters')
    return {'packages':proofs,'scope':'Exact registered latch R0/MX package only; no PDN, vth or PVT inference'}


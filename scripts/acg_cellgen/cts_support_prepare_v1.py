"""Internal CTS-only role preparation. This is never full-flow support admission."""
import json
from pathlib import Path
from support_role_materializer_v2 import resolve_v2,SAFE
from support_role_integration_v1 import bind_variables,selected_support_audit,recheck
from support_role_make_capture_v1 import reference
REQUIRED=frozenset(('tie_high','tie_low','abc_driver','resize_buffer','cts_buffer','cts_inverter'))

def derive(tech,lef,liberty):
    result=resolve_v2(tech,lef,liberty,REQUIRED)
    roles=result['roles']
    for providers in roles.values():
        for provider in providers:
            if any(v is not None and not SAFE.fullmatch(v) for v in
                   (provider['cell'],provider['pin'],provider['inputPin'])):
                raise ValueError('unsafe selected role identity')
    def first(role):return roles[role][0]
    bindings={
      'TIEHI_CELL_AND_PORT':' '.join(first('tie_high')[k] for k in ('cell','pin')),
      'TIELO_CELL_AND_PORT':' '.join(first('tie_low')[k] for k in ('cell','pin')),
      'ABC_DRIVER_CELL':first('abc_driver')['cell'],
      'MIN_BUF_CELL_AND_PORTS':' '.join(first('resize_buffer')[k] for k in ('cell','inputPin','pin')),
      'CTS_BUF_LIST':first('cts_buffer')['cell'],'CTS_ARGS':'',
      'TAPCELL_TCL':'','TAP_CELL_NAME':'','FILL_CELLS':''}
    for key in ('SKIP_ANTENNA_REPAIR','SKIP_ANTENNA_REPAIR_PRE_GRT','SKIP_ANTENNA_REPAIR_POST_DRT'):
        bindings[key]='1'
    result.update(schemaVersion='acg.cts-only-support.v1',stopAfter='cts',
        stagePolicy={'antenna':'disabled-by-frozen-flow'},makeBindings=bindings,
        eligibleForFlow=False,eligibleForPpa=False,diagnosticOnly=True)
    return result

def prepare(manifest,variables,destination):
    config=manifest['supportRoleIntegration'];refs={}
    for key in ('technologyLef','rolePolicy','flowPolicy'):
        raw=config[key];refs[key]=reference(raw['path'],raw['sha256'])
    for key,group,selected in (('lef','customLefFiles','selectedLefSha256'),
                                ('liberty','customLibertyFiles','selectedLibertySha256')):
        raw=manifest['closureAudit'][group]
        if len(raw)!=1 or raw[0]['sha256']!=manifest[selected]:
            raise ValueError('exact selected CTS-only closure required')
        refs[key]=reference(raw[0]['path'],raw[0]['sha256'])
    read=lambda key:Path(refs[key]['resolved']).read_text()
    policy=json.loads(read('rolePolicy'));stages=json.loads(read('flowPolicy'))
    if policy!={'schemaVersion':'acg.cts-only-role-policy.v1','requiredRoles':sorted(REQUIRED)}:
        raise ValueError('exact CTS-only policy required; cannot be used for full flow')
    if stages!={'schemaVersion':'acg.support-flow-policy.v1','cts':'required','antenna':'disabled-by-frozen-flow'}:
        raise ValueError('explicit CTS-only stage policy required')
    result=derive(read('technologyLef'),read('lef'),read('liberty'))
    helpers=config['helpers']
    names=('cts_support_prepare_v1.py','support_role_materializer_v2.py',
           'support_role_resolver.py','support_role_integration_v1.py','support_role_make_capture_v1.py')
    if len(helpers)!=len(names):raise ValueError('CTS-only source closure required')
    for name,raw in zip(names,helpers):
        ref=reference(raw['path'],raw['sha256'])
        if Path(ref['resolved'])!=Path(__file__).with_name(name).resolve():
            raise ValueError('CTS-only helper identity differs')
    result.update(inputs=refs,helperSources=helpers,planSha256=manifest['planSha256'],branch=manifest['branch'])
    bound=bind_variables(variables,result);selected_support_audit(manifest,result);recheck(result)
    Path(destination).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    return result,bound

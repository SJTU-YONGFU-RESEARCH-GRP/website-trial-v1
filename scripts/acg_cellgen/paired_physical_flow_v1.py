"""Common ORFS physical overlay preparation. Does not admit or execute a flow.

Only a private inventoried flow copy may be changed. Post-CTS native PDN remains
an explicit execution boundary: ordinary `make finish` cannot skip that boundary.
"""
import hashlib
import json
import re
from pathlib import Path

POLICY = {'schemaVersion':'acg.paired-physical-policy.v1',
          'rowPolicy':'retain-r0-with-alternate-gap-v1','legalizer':'diamond-physical-displacement-v1',
          'maxDisplacementMicrons':[516,272],'densityAddon':0.10,'densityExtra':0.01,
          'timingDriven':False,'routabilityDriven':False,'mirrorOptimization':False,
          'portBuffering':False,'cts':'required','pdnBoundary':'post-cts-before-route'}
SCRIPTS = ('floorplan.tcl','global_place.tcl','detail_place.tcl','cts.tcl','pdn.tcl')
DPL = 'detailed_placement -use_diamond_legalizer -max_displacement {516 272}'


def reference(path):
    path=Path(path);h=hashlib.sha256()
    with path.open('rb') as stream:
        for part in iter(lambda:stream.read(1024*1024),b''):h.update(part)
    return {'path':str(path.resolve()),'sha256':h.hexdigest()}


def checked(ref):
    if type(ref) is not dict or set(ref)!={'path','sha256'} or not Path(ref['path']).is_absolute():
        raise ValueError('exact absolute file reference required')
    if reference(ref['path'])['sha256']!=ref['sha256']:raise ValueError('physical input changed')
    return Path(ref['path'])


def selected_site(lef, expected):
    from support_role_resolver import lef_blocks,one,NAME
    macros=lef_blocks(lef,'MACRO')
    if not macros:raise ValueError('no selected macros')
    sites={one(rf'(?im)^\s*SITE\s+({NAME})\s*;',body,name+' site') for name,body in macros.items()}
    if sites!={expected} or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',expected):raise ValueError('selected main/support sites differ')
    return expected


def row_hook(site):
    # Same retained-row and occupation-density semantics as the tested Python
    # placement helper; this Tcl bridge is preparation, not native validation.
    return r"""proc acg_row_capacity {} {
  set block [ord::get_db_block]
  set spans {}
  set previous {}
  set row_area 0
  set height 0
  set site_width 0
  foreach row [$block getRows] {
    if {[$row getOrient] ne "R0"} {error "non-R0 row after filtering"}
    set site [$row getSite]
    if {$site eq "NULL" || [$site getName] ne "@SITE@"} {error "physical row site differs"}
    set box [$row getBBox]
    lappend spans [list [$box yMin] [$box yMax] [$box xMin] [$box xMax]]
    if {$height == 0} {set height [$site getHeight]; set site_width [$site getWidth]}
    if {[$site getHeight] != $height || [$site getWidth] != $site_width || $height <= 0 || $site_width <= 0} {error "mixed row geometry"}
  }
  if {![llength $spans]} {error "no retained R0 rows"}
  set bins {}
  foreach span [lsort -integer -index 0 $spans] {
    lassign $span lo hi left right
    if {$hi-$lo != $height || $right <= $left || ($right-$left)%$site_width} {error "invalid retained row"}
    if {[llength $previous] && $lo-[lindex $previous 1] < $height} {error "R0 rows lack alternate-row gap"}
    set previous $span
    lappend bins [expr {$right-$left}]
    incr row_area [expr {($right-$left)*$height}]
  }
  set widths {}
  set area 0
  foreach inst [$block getInsts] {
    set master [$inst getMaster]
    set site [$master getSite]
    if {$site eq "NULL" || [$site getName] ne "@SITE@" || [$master getHeight] != $height} {error "actual master site/height differs"}
    set w [$master getWidth]
    if {$w <= 0 || $w%$site_width} {error "master off site grid"}
    lappend widths $w
    incr area [expr {$w*$height}]
  }
  if {![llength $widths] || $area <= 0 || $area >= $row_area} {error "insufficient retained capacity"}
  # Identical longest-first, largest-remaining-bin constructive packing witness.
  foreach width [lsort -integer -decreasing $widths] {
    set bins [lsort -integer -decreasing $bins]
    set free [lindex $bins 0]
    if {$width > $free} {error "width fragmentation: no constructive row packing"}
    lset bins 0 [expr {$free-$width}]
  }
  return [expr {double($area)/$row_area}]
}
proc acg_physical_density {} {
  set occupation [acg_row_capacity]
  set lb [gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0]
  if {![string is double -strict $lb] || !($lb > 0 && $lb < 1)} {error "invalid native density lower bound"}
  set lower [expr {max($lb,$occupation)}]
  set density [expr {$lower+(1-$lower)*0.10+0.01}]
  if {!($density > 0 && $density < 1)} {error "density margin exceeds retained capacity"}
  return $density
}
set acg_block [ord::get_db_block]
set acg_removed 0
foreach acg_row [$acg_block getRows] {
  set acg_orient [$acg_row getOrient]
  if {$acg_orient ni {R0 MX}} {error "unsupported physical row orientation"}
  if {[$acg_row getSite] eq "NULL" || [[$acg_row getSite] getName] ne "@SITE@"} {error "physical row site differs"}
  if {$acg_orient eq "MX"} {odb::dbRow_destroy $acg_row; incr acg_removed}
}
acg_row_capacity
puts "ACG_PHYSICAL_R0_ROWS_REMOVED=$acg_removed"
""".replace('@SITE@',site)


def _replace(text, old, new, count):
    if text.count(old)!=count:raise ValueError('unsupported physical script preimage')
    return text.replace(old,new)


def overlay(scripts, hook):
    """Pure exact edits; no generic search/replace of unrelated native scripts."""
    out=dict(scripts)
    out['detail_place.tcl']=_replace(out['detail_place.tcl'],'  log_cmd optimize_mirroring\n','  # Common R0-only policy: no mirror optimization.\n',1)
    out['cts.tcl']=_replace(out['cts.tcl'],'log_cmd detailed_placement', 'log_cmd '+DPL,2)
    if any(c in str(hook) for c in '{}\\\\\n\r'):raise ValueError('unsafe generated hook path')
    out['global_place.tcl']=_replace(out['global_place.tcl'],'proc do_placement { global_placement_args } {',
        'source {'+str(hook)+'}\nproc do_placement { global_placement_args } {',1)
    out['global_place.tcl']=_replace(out['global_place.tcl'],'[place_density_with_lb_addon]','[acg_physical_density]',1)
    # Original floorplan PG generation must not run before actual placement/CTS.
    # Keep the stage's ordinary load/write semantics and hooks, not a fake PASS.
    out['pdn.tcl']=_replace(out['pdn.tcl'],'source $::env(PDN_TCL)\npdngen',
        'puts "ACG_PDN_DEFERRED_UNTIL_ACTUAL_POST_CTS_GEOMETRY"',1)
    return out


def prepare(manifest, flow, variables, workdir, support_report):
    """Emit a common physical policy and private overlays; never enables admission.

    Caller: after support.prepare, before Make resolution. The config is a COMMON
    plan field: policy/helper/script refs must be byte-identical across branches.
    Only PLACE_SITE is derived from the branch's exact selected LEF/support set.
    """
    config=manifest.get('physicalFlowIntegration')
    if config != manifest.get('commonPhysicalIntegration') or config is None:raise ValueError('physical policy differs from common pair binding')
    if (type(config) is not dict or set(config)!={'schemaVersion','policy','helper','scripts','pdn'}
        or config['schemaVersion']!='acg.paired-physical-input.v1'):
        raise ValueError('common physical flow integration is missing')
    validate_pdn(config['pdn'])
    policy=json.loads(checked(config['policy']).read_text())
    if json.dumps(policy,sort_keys=True)!=json.dumps(POLICY,sort_keys=True):raise ValueError('unsupported common physical policy')
    if checked(config['helper']).resolve()!=Path(__file__).resolve():raise ValueError('physical helper identity differs')
    if type(config['scripts']) is not dict or set(config['scripts'])!=set(SCRIPTS):raise ValueError('complete physical script preimages required')
    flow=Path(flow).resolve();workdir=Path(workdir).resolve()
    original={}
    for name in SCRIPTS:
        source=checked(config['scripts'][name])
        target=flow/'scripts'/name
        if target.samefile(source) or target.is_symlink():raise ValueError('physical overlays require a separate private flow copy')
        if reference(target)['sha256']!=config['scripts'][name]['sha256']:raise ValueError('private flow script differs')
        original[name]=target.read_text()
    lefrefs=manifest['closureAudit']['customLefFiles']
    if len(lefrefs)!=1 or lefrefs[0]['sha256']!=manifest['selectedLefSha256']:raise ValueError('exact selected LEF required')
    site=selected_site(checked(lefrefs[0]).read_text(),support_report['site'])
    openroad=manifest['frozenInputs']['OPENROAD_EXE']
    technology=manifest['supportRoleIntegration']['technologyLef']
    checked(openroad);checked(technology)
    bound={'PLACE_SITE':site,'GPL_TIMING_DRIVEN':'0','GPL_ROUTABILITY_DRIVEN':'0',
           'DONT_BUFFER_PORTS':'1','ENABLE_DPO':'0','BALANCE_ROWS':'0',
           'CELL_PAD_IN_SITES_GLOBAL_PLACEMENT':'0','CELL_PAD_IN_SITES_DETAIL_PLACEMENT':'0',
           'PLACE_DENSITY_LB_ADDON':'0.10','GLOBAL_PLACEMENT_ARGS':'','CLUSTER_FLOPS':'0','DETAIL_PLACEMENT_ARGS':'-use_diamond_legalizer -max_displacement {516 272}'}
    hook=workdir/'physical-r0-rows.tcl'
    if hook.exists():raise FileExistsError('fresh physical hook required')
    hook.parent.mkdir(parents=True,exist_ok=True)
    bound['POST_FLOORPLAN_TCL']=str(hook)
    # Supplied conflicting settings are errors, not silently discarded branch diffs.
    for key,value in bound.items():
        if key in variables and variables[key]!=value:raise ValueError('conflicting physical variable '+key)
    generated=overlay(original,hook)
    hook.write_text(row_hook(site))
    outputs=[reference(hook)]
    for name,text in generated.items():
        if text!=original[name]:
            target=flow/'scripts'/name;target.write_text(text);outputs.append(reference(target))
    report={'schemaVersion':'acg.paired-physical-bindings.v1','planSha256':manifest['planSha256'],
            'branch':manifest['branch'],'commonInput':config,'selectedLef':lefrefs[0],
            'makeBindings':bound,'outputs':outputs,'openroad':openroad,'technology':technology,'stageOrder':['synth','cts','post-cts-pdn','finish'],
            'pdnApplied':False,'eligibleForFlow':False,'eligibleForPpa':False,
            'remaining':'Execute actual post-CTS source-bound PDN stage and readback before finish; preparation is not native consumption.'}
    (workdir/'physical-bindings.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    return report,dict(variables,**bound)


def recheck(report):
    config=report['commonInput']
    validate_pdn(config['pdn'])
    for ref in [config['policy'],config['helper'],report['selectedLef'],report['openroad'],report['technology'],*config['scripts'].values(),*report['outputs']]:checked(ref)


def require_post_cts_pdn(report):
    """Execution seam remains closed until the actual PDN handoff is implemented.

    The current tested PDN stage is diagnostic and still being debugged on the
    full placed design. A serialized boolean is deliberately not authority.
    """
    recheck(report)
    raise ValueError('post-CTS native PDN execution/readback integration is not yet available; do not run finish')

# Explicit common PDN source closure. A policy or helper change invalidates both
# branches together; this contract never treats preparation as native success.
PDN_HELPERS = ('pdn_landing_planner_v1.py','pdn_landing_audit_v1.py','pdn_landing_pg_graph_v1.py',
    'pdn_landing_odb_v1.py','pdn_landing_readback_v2.py','pdn_landing_stage_policy_v2.py',
    'pdn_landing_stage_v4.py','pdn_landing_stage_runner_v4.py','pdn_landing_obstructions_v2.py','common_site_pdn.py',
    'pdn_landing_stage_prepare_v4.py')
PDN_POLICY = {'schemaVersion':'acg.paired-pdn-policy.v1','boundary':'post-cts-before-route',
    'maxCandidates':250000,'threads':1,'timeoutSeconds':1200,'cleanupSeconds':4,
    'resume':'exact-source-or-verified-candidate-odb-hash','finalAudit':'actual-final-inventory-and-pg-graph-v1'}

def validate_pdn(config):
    if type(config) is not dict or set(config)!={'schemaVersion','policy','helpers','supervisor'} or config['schemaVersion']!='acg.paired-pdn-input.v1':
        raise ValueError('common source-bound PDN integration required')
    if json.dumps(json.loads(checked(config['policy']).read_text()),sort_keys=True)!=json.dumps(PDN_POLICY,sort_keys=True):raise ValueError('unsupported common PDN policy')
    helpers=config['helpers']
    if type(helpers) is not list or len(helpers)!=len(PDN_HELPERS):raise ValueError('complete PDN helper closure required')
    for name,ref in zip(PDN_HELPERS,helpers):
        if checked(ref).resolve()!=Path(__file__).with_name(name).resolve():raise ValueError('PDN helper source differs')
    import pdn_landing_stage_prepare_v4 as stage_prepare
    if tuple(stage_prepare.MODULES)+(Path(stage_prepare.__file__).name,)!=PDN_HELPERS:raise ValueError('PDN preparation dependency list changed')
    if checked(config['supervisor']).resolve()!=stage_prepare.SUPERVISOR.resolve():raise ValueError('PDN supervisor identity differs')
    return config


def _write_new(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x') as stream:json.dump(value,stream,indent=2,sort_keys=True);stream.write('\n')
    return reference(path)


def _handoff_inputs(handoff):
    if type(handoff) is not dict or handoff.get('schemaVersion')!='acg.paired-pdn-handoff.v1':raise ValueError('PDN handoff required')
    recheck(handoff['physical'])
    config=validate_pdn(handoff['physical']['commonInput']['pdn'])
    req=json.loads(checked(handoff['request']).read_text())
    import pdn_landing_stage_v4 as stage
    stage.validate(req)
    if req['inputOdb']!=handoff['sourceSnapshot']['path'] or req['bindings'].get(req['inputOdb'])!=handoff['sourceSnapshot']['sha256']:
        raise ValueError('PDN source snapshot differs')
    checked(handoff['sourceSnapshot'])
    checked(handoff['sourceManifest'])
    if req['outputDir']!=handoff['outputDir']:raise ValueError('PDN output directory differs')
    helper_paths={Path(r['path']).name:r['path'] for r in config['helpers']}
    if req.get('stagePath')!=helper_paths['pdn_landing_stage_v4.py'] or req.get('runnerPath')!=helper_paths['pdn_landing_stage_runner_v4.py']:
        raise ValueError('PDN stage/runner source differs')
    expected={r['path']:r['sha256'] for r in config['helpers']+[config['supervisor']]}
    if any(req['bindings'].get(p)!=h for p,h in expected.items()):raise ValueError('PDN request helper closure differs')
    if req.get('timeoutSeconds')!=PDN_POLICY['timeoutSeconds'] or req.get('cleanupSeconds')!=PDN_POLICY['cleanupSeconds'] or req.get('maxCandidates')!=PDN_POLICY['maxCandidates']:
        raise ValueError('PDN request policy differs')
    for key,ref in (('openroadExecutable',handoff['openroad']),('technologyPath',handoff['technology'])):
        checked(ref)
        if req.get(key)!=ref['path'] or req['bindings'].get(ref['path'])!=ref['sha256']:raise ValueError('PDN tool/technology differs')
    return req


def prepare_handoff(physical_report, actual_cts_odb, source_manifest, openroad, technology, workdir):
    """No native call: preserve the real CTS source before any checkpoint swap.

    source_manifest is a freshly hash-bound actual CTS closure {bindings:{path:SHA}}.
    It is not an earlier diagnostic placement manifest. Caller supplies the
    actual 4_cts.odb ref only after CTS completes successfully.
    """
    import shutil
    recheck(physical_report)
    config=validate_pdn(physical_report['commonInput']['pdn'])
    for ref in (actual_cts_odb,source_manifest,openroad,technology):checked(ref)
    if Path(actual_cts_odb['path']).name!='4_cts.odb':raise ValueError('actual completed CTS checkpoint required')
    if openroad!=physical_report['openroad'] or technology!=physical_report['technology']:raise ValueError('PDN tool/technology differs from common physical inputs')
    manifest=json.loads(checked(source_manifest).read_text())
    bindings=manifest.get('bindings')
    if type(bindings) is not dict or not bindings:raise ValueError('actual CTS source closure required')
    for path,sha in bindings.items():checked({'path':path,'sha256':sha})
    for ref in (actual_cts_odb,openroad,technology):
        if bindings.get(ref['path'])!=ref['sha256']:raise ValueError('CTS/tool/technology absent from actual closure')
    workdir=Path(workdir).resolve();workdir.mkdir(parents=True,exist_ok=False)
    snapshot=workdir/'post-cts-source.odb'
    shutil.copyfile(actual_cts_odb['path'],snapshot)
    source=reference(snapshot)
    if source['sha256']!=actual_cts_odb['sha256']:raise ValueError('CTS source changed while copying')
    checked(actual_cts_odb)
    # Preserve source bytes: later atomic checkpoint replacement must not make
    # the source request depend on its now-replaced path.
    bindings=dict(bindings);bindings.pop(actual_cts_odb['path'])
    bindings[source['path']]=source['sha256']
    source_ref=_write_new(workdir/'source-manifest.json',{'bindings':bindings,'originOdb':actual_cts_odb,'originManifest':source_manifest})
    import pdn_landing_stage_prepare_v4 as stage_prepare
    request=workdir/'request.json';output=workdir/'native-output'
    stage_prepare.prepare(source['path'],technology['path'],source_ref['path'],openroad['path'],
                          str(output),str(request),PDN_POLICY['maxCandidates'],timeout_seconds=PDN_POLICY['timeoutSeconds'])
    handoff={'schemaVersion':'acg.paired-pdn-handoff.v1','physical':physical_report,'originOdb':actual_cts_odb,
             'sourceSnapshot':source,'sourceManifest':source_ref,'request':reference(request),
             'outputDir':str(output),'openroad':openroad,'technology':technology,
             'eligibleForFlow':False,'eligibleForPpa':False}
    _handoff_inputs(handoff)
    _write_new(workdir/'handoff.json',handoff)
    return handoff


def verified_handoff(handoff, execution):
    """Read retained source-bound outputs of the pinned stage, never a manual flag.

    execution is the existing runner's result.json reference. The invocation and
    native result must be adjacent outputs from that runner/stage, not client paths.
    No inference of DRC/LVS, admission or successful full-flow execution follows.
    """
    req=_handoff_inputs(handoff)
    run=json.loads(checked(execution).read_text())
    proc=run.get('process',{})
    if (run.get('schema')!='acg.placed-pdn-stage-execution.v1' or run.get('status')!='PASS'
        or run.get('eligibleForFlow') is not False or run.get('revalidationErrors')!=[]
        or proc.get('status')!='COMPLETED' or type(proc.get('exitCode')) is not int or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True):
        raise ValueError('native PDN execution did not complete and clean up')
    invocation_ref=reference(Path(execution['path']).parent/'invocation.json')
    invocation=json.loads(checked(invocation_ref).read_text())
    expected=[req['openroadExecutable'],'-exit','-threads','1','-python',req['stagePath']]
    if invocation.get('argv')!=expected or invocation.get('requestSha256')!=handoff['request']['sha256']:
        raise ValueError('native PDN invocation differs')
    env=invocation.get('threadEnvironment',{})
    if env.get('ACG_PDN_REQUEST')!=handoff['request']['path'] or env.get('ACG_PDN_REQUEST_SHA256')!=handoff['request']['sha256'] or any(env.get(k)!='1' for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS')):
        raise ValueError('native PDN request/thread environment differs')
    out=Path(req['outputDir'])
    result_ref=reference(out/'result.json');result=json.loads(checked(result_ref).read_text())
    candidate=reference(out/'candidate.odb');ledger_ref=reference(out/'ledger.json')
    ledger=json.loads(checked(ledger_ref).read_text())
    if (result.get('schema')!='acg.placed-pdn-stage-result.v1' or result.get('diagnosticOnly') is not True
        or result.get('eligibleForFlow') is not False or result.get('requestSha256')!=handoff['request']['sha256']
        or result.get('candidateOdbSha256')!=candidate['sha256']):
        raise ValueError('native PDN result/candidate differs')
    if (ledger.get('schema')!='acg.pdn-landing-ledger.v1' or ledger.get('geometryDigest')!=handoff['sourceSnapshot']['sha256']
        or ledger.get('technologyDigest')!=handoff['technology']['sha256'] or ledger.get('netsWithoutSelection')!=[]
        or type(ledger.get('selected')) is not list or not ledger['selected']
        or result.get('selectedCount')!=len(ledger['selected'])
        or {s.get('net') for s in ledger['selected']}!={'VDD','VSS'}):
        raise ValueError('native PDN ledger differs')
    if type(result.get('candidateCount')) is not int or not 0<result['candidateCount']<=PDN_POLICY['maxCandidates'] or type(result.get('selectedCount')) is not int or not 0<result['selectedCount']<=result['candidateCount']:
        raise ValueError('native PDN candidate/selection count invalid')
    proof=result.get('readback',{})
    if proof.get('schema')!='acg.pdn-landing-readback.v1' or proof.get('qualification')!='geometry_only' or proof.get('union',{}).get('exact') is not True or proof['union'].get('mismatches')!=[]:
        raise ValueError('native PDN geometry readback failed')
    _require_pg_graph(proof.get('pgGraph'))
    _handoff_inputs(handoff);checked(execution);checked(invocation_ref);checked(result_ref);checked(candidate);checked(ledger_ref)
    return {'schemaVersion':'acg.paired-pdn-verified-output.v1','request':handoff['request'],'execution':execution,
            'invocation':invocation_ref,'result':result_ref,'candidate':candidate,'ledger':ledger_ref,
            'eligibleForFlow':False,'eligibleForPpa':False}


def _require_pg_graph(graph):
    if type(graph) is not dict or set(graph)!={'VDD','VSS'}:raise ValueError('both actual PG graphs required')
    for item in graph.values():
        if (type(item) is not dict or type(item.get('seedCount')) is not int or item['seedCount']<=0
            or item.get('unconnectedSeedIndexes')!=[] or item.get('allSeedsReachMet5') is not True):
            raise ValueError('actual PG seed is not connected to met5')


def handoff_action(handoff, current_checkpoint, execution=None):
    """Exact hash-based continuation; never overwrite a changed checkpoint.

    Returns an instruction only. The runner must atomically replace the original
    CTS checkpoint with candidate after validation, then rehash the published
    bytes before launching route. The immutable source snapshot is kept.
    """
    _handoff_inputs(handoff);checked(current_checkpoint)
    if current_checkpoint['path']!=handoff['originOdb']['path']:raise ValueError('wrong CTS checkpoint path')
    if execution is None:
        if current_checkpoint['sha256']!=handoff['sourceSnapshot']['sha256']:raise ValueError('unverified changed CTS checkpoint')
        return {'action':'run-pdn','request':handoff['request']}
    verified=verified_handoff(handoff,execution)
    if current_checkpoint['sha256']==verified['candidate']['sha256']:
        return dict(verified,action='reuse-verified-candidate')
    if current_checkpoint['sha256']==handoff['sourceSnapshot']['sha256']:
        return dict(verified,action='publish-candidate')
    raise ValueError('checkpoint is neither exact source nor verified PG candidate')


def final_native_inventory(block, manifest, support_report):
    """Derive actual final masters and PG links, including inserted support cells.

    The same selected-library/support catalog audit determines allowed masters
    before flow and at this checkpoint; a diagnostic count is never an input.
    """
    from collections import Counter
    import support_role_integration_v1 as support
    from support_role_resolver import lef_blocks,lib_groups
    support.recheck(support_report)
    support.selected_support_audit(manifest,support_report)
    audit=manifest['closureAudit']
    lef=checked(audit['customLefFiles'][0]).read_text()
    lib=checked(audit['customLibertyFiles'][0]).read_text()
    allowed=set(lib_groups(lib,'cell'))|set(support_report['supportMasters'])
    if not allowed<=set(lef_blocks(lef,'MACRO')):raise ValueError('allowed final masters absent from selected LEF')
    instances=[];seen=set();counts=Counter()
    for inst in block.getInsts():
        name=inst.getName();master=inst.getMaster().getName()
        if name in seen or master not in allowed:raise ValueError('duplicate instance or unapproved final master')
        seen.add(name);counts[master]+=1
        if str(inst.getOrient())!='R0' or str(inst.getPlacementStatus()) not in ('PLACED','LOCKED','FIRM'):
            raise ValueError('final instance is unplaced or mirrored')
        pg=[];pins=set()
        for term in inst.getITerms():
            port=term.getMTerm();pin=port.getName();typ=str(port.getSigType())
            if pin in pins:raise ValueError('duplicate final terminal')
            pins.add(pin)
            if typ in ('POWER','GROUND'):
                net=term.getNet();expected='VDD' if typ=='POWER' else 'VSS'
                if net is None or net.getName()!=expected or str(net.getSigType())!=typ or not net.isSpecial():
                    raise ValueError('final PG terminal is not attached to its actual SpecialNet')
                pg.append((pin,expected,typ))
        if {p[1] for p in pg}!={'VDD','VSS'}:raise ValueError('final master lacks both PG terminal connections')
        instances.append({'instance':name,'master':master,'pg':sorted(pg)})
    if not instances:raise ValueError('empty final master inventory')
    return {'instances':sorted(instances,key=lambda i:i['instance']),'masterCounts':dict(sorted(counts.items())),
            'instanceCount':len(instances),'approvedMasters':sorted(allowed)}


def _collect_final(block, odb, *, signal_owners=False):
    """Keep the strict placed collector, explicitly add ALL regular wire shapes.

    dbWireShapeItr is ignored by this installed SWIG binding. This decoder path
    follows the retained real route exporter; unresolved/unknown geometry fails.
    No real database is mutated or filtered on disk.
    """
    from pdn_landing_odb_v1 import collect,rect
    class NetView:
        def __init__(self,value):self.value=value
        def __getattr__(self,name):return getattr(self.value,name)
        def getWire(self):return None
    class BlockView:
        def __getattr__(self,name):return getattr(block,name)
        def getNets(self):return [NetView(n) for n in block.getNets()]
    data=collect(BlockView(),{'VDD':'POWER','VSS':'GROUND'},odb)
    regular=[];net_count=0
    for net in block.getNets():
        wire=net.getWire()
        if wire is None:continue
        net_count+=1;start=len(regular)
        decoder=odb.dbWireDecoder();decoder.begin(wire);shape=odb.dbShape();previous=False
        while True:
            op=decoder.next()
            if op==odb.dbWireDecoder.END_DECODE:break
            if op in (odb.dbWireDecoder.PATH,odb.dbWireDecoder.JUNCTION,odb.dbWireDecoder.SHORT,odb.dbWireDecoder.VWIRE):
                previous=False;continue
            if op in (odb.dbWireDecoder.POINT,odb.dbWireDecoder.POINT_EXT):
                if not previous:previous=True;continue
            elif op in (odb.dbWireDecoder.ITERM,odb.dbWireDecoder.BTERM,odb.dbWireDecoder.RULE):
                continue
            elif op not in (odb.dbWireDecoder.TECH_VIA,odb.dbWireDecoder.VIA,odb.dbWireDecoder.RECT):
                raise ValueError('unsupported final wire opcode')
            wire.getShape(decoder.getJunctionId(),shape)
            owner=net.getName() if signal_owners or net.getName() in ('VDD','VSS') else None
            if shape.isVia():
                via=shape.getTechVia() or shape.getVia()
                if not via:raise ValueError('unresolved final routing via')
                xy=shape.getViaXY();boxes=list(via.getBoxes())
                if not boxes:raise ValueError('empty final routing via')
                for b in boxes:
                    layer,z=rect(b)
                    regular.append({'net':owner,'layer':layer,'box':[z[0]+xy[0],z[1]+xy[1],z[2]+xy[0],z[3]+xy[1]]})
                    if signal_owners: regular[-1]['viaGroup']=decoder.getJunctionId()
            else:
                layer,z=rect(shape);regular.append({'net':owner,'layer':layer,'box':list(z)})
        if len(regular)==start:raise ValueError('regular routing wire has no extracted physical geometry')
    data['regularWires']=regular;data['regularWireNetCount']=net_count
    return data


def _audit_final_block(block, odb, final_odb, manifest, support_report, handoff, execution):
    """Run inside a separately bounded native read-only caller after finish.

    The caller must load final_odb into block; this function does not launch or
    qualify anything. Actual final seeds/masters/routes are extracted afresh.
    It tolerates changed instance counts only if selected ownership, PG graph
    and conservative geometry checks succeed on the new actual database.
    """
    physical=handoff['physical']
    if manifest.get('planSha256')!=physical['planSha256'] or manifest.get('branch')!=physical['branch'] or manifest.get('closureAudit',{}).get('customLefFiles')!=[physical['selectedLef']]:
        raise ValueError('final selected branch differs from PDN handoff')
    verified=verified_handoff(handoff,execution);checked(final_odb)
    inventory=final_native_inventory(block,manifest,support_report)
    actual=_collect_final(block,odb)
    from pdn_landing_pg_graph_v1 import check
    from pdn_landing_stage_policy_v2 import screen_stripes
    from pdn_landing_stage_v4 import SPACING
    all_wires=actual['wires']+actual['regularWires']
    graph=check(all_wires+actual['seeds'],['VDD','VSS'],10000);_require_pg_graph(graph)
    pg=[s for s in all_wires if s.get('net') in ('VDD','VSS')]
    signal=[s for s in all_wires if s.get('net') not in ('VDD','VSS')]
    screen_stripes(pg,actual['obstacles']+signal,dict(SPACING,via4=800,met5=1600))
    checked(final_odb);verified_handoff(handoff,execution)
    return {'schemaVersion':'acg.paired-final-pg-audit.v1','finalOdb':final_odb,'nativeStageRequest':handoff['request'],
            'pgCandidate':verified['candidate'],'inventory':inventory,'pgGraph':graph,
            'regularWireNets':actual['regularWireNetCount'],'regularWireShapes':len(actual['regularWires']),
            'pgGenerationRepeated':False,'qualification':'geometry_only','eligibleForFlow':False,'eligibleForPpa':False}


def audit_final_native(final_odb, manifest, support_report, handoff, execution):
    """Fresh native read of the exact final file, not a caller-supplied snapshot."""
    checked(final_odb)
    from openroad import Tech,Design
    import odb
    tech=Tech();design=Design(tech);design.readDb(final_odb['path'])
    checked(final_odb)
    result=_audit_final_block(design.getBlock(),odb,final_odb,manifest,support_report,handoff,execution)
    checked(final_odb)
    return result

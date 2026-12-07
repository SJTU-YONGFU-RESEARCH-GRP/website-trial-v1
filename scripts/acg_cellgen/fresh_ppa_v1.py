"""Fresh-pair RCX/PDNSim measurement subphase; unregistered and unqualified.

Only exact current-run final-GDS predecessor inputs are accepted. Native execution
requires a separate scheduler lease and whole-controller external watchdog.
"""
import json, math, os, re, sys
from pathlib import Path
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import physical_continuation_closure_v1 as closure_helper
import fresh_final_gds_v1 as final
import fresh_fill_export_v1 as runner
import fresh_repaired_area_placement_v1 as placement
import fresh_cts_v1 as cts
import fresh_branch_mapping_v1 as mapping
import scoped_activity_reset_v2 as reset
import tap_scoped_activity_v1 as tap_activity
import tap_reservation_v2 as taps
import common_eda_units_v1 as units
from checked_tcl_eval_v1 import evaluate as tcl
from cts_checkpoint_v2 import quote

SCHEMA='acg.fresh-ppa.v1'
STAGE='ppa'
STATUS='AUTHENTICATED_FRESH_PPA_DIAGNOSTIC_PAIR'
BOUNDS=dict(serialCalls=2,nativeSecondsPerCall=[600,600],cleanupSecondsPerCall=4,wallSeconds=1400,threads=1,noRetry=True)
POLICY=dict(rcxCorner='X',rcxModelIndex=0,voltages={'VDD':1.8,'VSS':0.0},timingUnit='ns',powerUnit='W',areaUnit='um2',scope='scoped activity and selected-library modeled power; no signoff',signoff=False)
HERE=Path(__file__).resolve().parent
ROOT=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow')
RULES=ROOT/'platforms/sky130hd/rcx_patterns.rules'
SOURCES=(ROOT/'platforms/sky130hd/config.mk',ROOT/'scripts/final_outputs.tcl',RULES,HERE.parent/'dtco/scan_ibex.py')
ref,read,checked=proof.reference,proof.read,proof.checked


def closure():
    return [dict(path=p,sha256=h) for p,h in sorted(closure_helper.closure([Path(__file__),HERE/'fresh_final_gds_v1.py']).items())]


def support_template():
    # Embed this exact immutable manifest as physicalSupport.ppa before the common lock.
    return dict(schemaVersion='acg.fresh-ppa-support.v1',rules=ref(RULES),sourceRefs=[ref(p) for p in SOURCES],voltages=POLICY['voltages'])


def support(common):
    envelope=read(common['physicalSupport'])
    if envelope.get('schemaVersion')!='acg.fresh-physical-support.v1' or 'ppa' not in envelope:
        raise NotImplementedError('locked common physicalSupport.ppa is required')
    item=read(envelope['ppa'])
    expected=support_template()
    if item!=expected:raise ValueError('PPA extraction rules, source or supply policy differs')
    return envelope['ppa'],item


def derived(stage_input):
    intent=read(stage_input); run,recipe,root=flow.context(intent['run'])
    previous=flow.predecessor(intent['run'],STAGE)
    if previous is None or intent!=flow.identity(intent['run'],STAGE,previous) or checked(stage_input)!=flow.stage_path(root,STAGE)/'stage-input.json':raise ValueError('fresh PPA stage identity differs')
    prior=flow.verify_stage(intent['run'],'final-gds')
    if prior!=read(previous):raise ValueError('final GDS predecessor differs')
    request=read(prior['producerRequest']); pair=final.verify(request['stageInput'],prior['producerReceipt'])
    if pair.get('status')!=final.STATUS:raise ValueError('authenticated actual final GDS pair required')
    support_ref,_=support(recipe['common']); branches={}
    # The current activity report is generated from the authenticated CTS
    # producer, not from historic activity or an inferred default.
    cts_receipt=flow.verify_stage(intent['run'],'cts'); cts_request=read(cts_receipt['producerRequest'])
    cts_pair=cts.verify(cts_request['stageInput'],cts_receipt['producerReceipt'])
    for b in proof.BRANCHES:
        item=pair['branches'][b]; cr=cts_pair['branches'][b]
        if 'activityReport' not in cr:raise ValueError('current-run CTS activity report missing')
        branches[b]={k:item[k] for k in ('checkpoint','sdc','inventory','reservation','gds')}
        branches[b]['activityReport']=cr['activityReport']
        branches[b]['clockPolicy']=mapping.clock_policy(checked(pair['effective']['branches'][b]['manifest']['renderedSdc']).read_text())
    native=flow.stage_path(root,STAGE)/'native'
    return dict(schemaVersion=SCHEMA,stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],predecessor=previous,upstreamRequest=pair['request'],upstreamReceipt=pair['receipt'],ctsReceipt=cts_receipt['producerReceipt'],effective=pair['effective'],common=recipe['common'],support=support_ref,branches=branches,source=ref(__file__),sources=closure(),physicalSources=[ref(p) for p in SOURCES],policy=POLICY,bounds=BOUNDS,nativeRoot=str(native),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    q=derived(stage_input)
    if Path(output)!=Path(q['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive prepared path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,q);return ref(output)


def recheck(r,deep=True):
    q=read(r)
    if deep:
        if q!=derived(q['stageInput']):raise ValueError('fresh PPA input/source changed')
    else:
        if q.get('schemaVersion')!=SCHEMA or q.get('source')!=ref(__file__) or q.get('sources')!=closure() or q.get('physicalSources')!=[ref(p) for p in SOURCES] or q.get('bounds')!=BOUNDS or q.get('policy')!=POLICY or any(q.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')):raise ValueError('PPA policy/source changed')
        placement.direct_refs(q);support(q['common'])
    return q


def native_argv(q,r,b,out):
    return [q['effective']['openroad']['path'],'-no_init','-exit','-threads','1','-metrics',str(out.parent/(b+'-metrics.json')),'-python',q['source']['path'],'native',r['path'],r['sha256'],b,str(out)]


def restore_tcl(effective,branch,final_sdc):
    base=placement.base.render_restore(effective,branch)
    old='read_sdc '+quote(checked(effective['branches'][branch]['manifest']['renderedSdc']))
    if base.splitlines().count(old)!=1:raise ValueError('common restore SDC preimage differs')
    return base.replace(old,'read_sdc '+quote(checked(final_sdc)),1)


def measurement_tcl(out):
    return '\n'.join(['set_propagated_clock [all_clocks]','define_process_corner -ext_model_index 0 X',
        'extract_parasitics -ext_model_file '+quote(RULES),'write_spef '+quote(out/'final.spef'),
        'read_spef '+quote(out/'final.spef'),
        'puts ACG_PDN_VDD_BEGIN','set_pdnsim_net_voltage -net VDD -voltage 1.8',
        'analyze_power_grid -net VDD -error_file '+quote(out/'vdd-errors.rpt'),
        'puts ACG_PDN_VDD_END','puts ACG_PDN_VSS_BEGIN','set_pdnsim_net_voltage -net VSS -voltage 0.0',
        'analyze_power_grid -net VSS -error_file '+quote(out/'vss-errors.rpt'),
        'puts ACG_PDN_VSS_END','set_cmd_units -time ns -power W',
        'set acg_clks [all_clocks]',
        'if {[llength $acg_clks] != 1} {error "one clock required"}',
        'set acg_clk [lindex $acg_clks 0]',
        'set acg_sources {}; foreach pin [get_property $acg_clk sources] {lappend acg_sources [get_property $pin full_name]}',
        'puts [join [list ACG_PPA_CLOCK [binary encode hex [get_property $acg_clk full_name]] [binary encode hex [join [lsort $acg_sources] ";"]]] " "]',
        'set acg_period [get_property [lindex $acg_clks 0] period]',
        'set acg_slack [sta::time_sta_ui [sta::worst_slack_cmd "max"]]',
        'set acg_path [lindex [find_timing_paths -path_delay max -sort_by_slack] 0]',
        'if {$acg_path eq ""} {error "no constrained max path"}',
        'set acg_arrival [sta::time_sta_ui [[$acg_path path] arrival]]',
        'puts "ACG_PPA_TIMING $acg_period $acg_slack $acg_arrival"',
        'report_checks -path_delay max -format full_clock_expanded > '+quote(out/'critical-path.rpt'),
        'write_sdc '+quote(out/'restored.sdc'),
        'utl::push_metrics_stage "scan__{}"',
        'report_worst_negative_slack_metric','report_tns_metric','report_power_metric',
        'report_design_area_metrics','utl::pop_metrics_stage',
        'report_power > '+quote(out/'power.rpt'),units.units_tcl('ACG_COMMON_FINAL'),units.rc_tcl('ACG_COMMON_FINAL')])+'\n'


def reservation_for_activity(raw,database):
    # Render-only enrichment from the actual reopened DB; never rewrite ledger.
    if raw['plan'] is None:return dict(raw)
    entries=raw['plan']['insertions']
    names={e['master'] for e in entries}
    if not entries or len(names)!=1:raise ValueError('one actual tap master required')
    name=next(iter(names)); master=taps.native_master(database,name)
    if master.get('name')!=name or any(e['pg']!=master['pg'] for e in entries):
        raise ValueError('actual tap master differs from immutable ledger')
    return dict(raw,actualTapMaster=master)


def native(r,b,output):
    from openroad import Tech,Design
    q=recheck(r,deep=False);out=Path(output)
    if b not in proof.BRANCHES or out!=Path(q['nativeRoot'])/b:raise ValueError('PPA branch/output differs')
    out.mkdir(exist_ok=False);item=q['branches'][b];branch=q['effective']['branches'][b]
    tech=Tech();design=Design(tech);design.readDb(str(checked(item['checkpoint'])))
    tcl(design,'set_thread_count 1\nread_liberty '+quote(checked(branch['library'])),out/'load-evaluation.json')
    tcl(design,restore_tcl(q['effective'],b,item['sdc']),out/'restore-evaluation.json')
    before=placement.base.snapshot(design.getBlock());flow.write_new(out/'before.json',before)
    report=item['activityReport'];reservation=reservation_for_activity(read(item['reservation']),design.getBlock().getDb())
    hook=reset.optimize_hook(tap_activity.hook(report,reservation))
    (out/'activity.tcl').write_text(hook);tcl(design,hook,out/'activity-evaluation.json')
    script=measurement_tcl(out);(out/'measure.tcl').write_text(script);tcl(design,script,out/'measurement-evaluation.json')
    if placement.base.snapshot(design.getBlock())!=before:raise ValueError('PPA changed physical graph')
    for name in ('final.spef','power.rpt','critical-path.rpt','restored.sdc'):
        if not (out/name).is_file() or not (out/name).stat().st_size:raise ValueError('missing native '+name)
    recheck(r,deep=False)
    flow.write_new(out/'result.json',dict(schemaVersion=SCHEMA,status='PPA_NATIVE_DIAGNOSTIC',request=r,branch=b,input=item['checkpoint'],activityReport=report,artifacts={n:ref(out/n) for n in ('load-evaluation.json','restore-evaluation.json','before.json','activity.tcl','activity-evaluation.json','measure.tcl','measurement-evaluation.json','final.spef','power.rpt','critical-path.rpt','restored.sdc')},eligibleForFlow=False,eligibleForPpa=False))


def metrics(data,log,expected_clock=None):
    sys.path.insert(0,str(HERE.parent/'dtco'))
    from scan_ibex import validate_metrics
    values=validate_metrics(data,log)
    for net in ('VDD','VSS'):
        begin='ACG_PDN_'+net+'_BEGIN';end='ACG_PDN_'+net+'_END'
        if log.count(begin)!=1 or log.count(end)!=1 or log.index(begin)>=log.index(end):raise ValueError('PDNSim markers missing or reordered')
        segment=log.split(begin,1)[1].split(end,1)[0]
        found=re.findall(r'(?m)^Worstcase IR drop:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s+V\s*$',segment)
        if len(found)!=1:raise ValueError('one named-net IR observation required')
        x=float(found[0])
        if not math.isfinite(x) or x<0:raise ValueError('invalid named-net IR')
        values['irDrop'+net+'V']=x
    if log.index('ACG_PDN_VDD_END')>=log.index('ACG_PDN_VSS_BEGIN'):raise ValueError('named-net observations overlap or reordered')
    timing=re.findall(r'(?m)^ACG_PPA_TIMING\s+(\S+)\s+(\S+)\s+(\S+)\s*$',log)
    if len(timing)!=1:raise ValueError('one actual critical timing observation required')
    period,slack,arrival=map(float,timing[0])
    if not all(map(math.isfinite,(period,slack,arrival))) or period<=0 or period-slack<=0:raise ValueError('invalid actual clock/slack')
    clocks=re.findall(r'(?m)^ACG_PPA_CLOCK\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s*$',log)
    if len(clocks)!=1:raise ValueError('one actual clock inventory required')
    try:name,source=(bytes.fromhex(v).decode() for v in clocks[0])
    except (ValueError,UnicodeError):raise ValueError('invalid clock inventory') from None
    if expected_clock is not None and (name!=expected_clock['name'] or source!=expected_clock['source'] or not math.isclose(period,expected_clock['periodNs'],rel_tol=1e-6,abs_tol=0)):
        raise ValueError('actual clock differs from locked common SDC')
    values.update(clockName=name,clockSource=source,clockPeriodNs=period,worstSetupSlackNs=slack,criticalPathArrivalNs=arrival,
        effectiveTimingBudgetNs=period-slack,estimatedFmaxMHz=1000/(period-slack),
        timingScope='fixed-clock STA budget estimate; not silicon frequency or half-cycle qualification')
    return values


def validate_result(q,r,b):
    root=Path(q['nativeRoot']);out=root/b;x=read(ref(out/'result.json'))
    if x.get('schemaVersion')!=SCHEMA or x.get('status')!='PPA_NATIVE_DIAGNOSTIC' or x.get('request')!=r or x.get('branch')!=b or x.get('input')!=q['branches'][b]['checkpoint'] or x.get('activityReport')!=q['branches'][b]['activityReport'] or any(x.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')):raise ValueError('PPA native result identity differs')
    names=('load-evaluation.json','restore-evaluation.json','before.json','activity.tcl','activity-evaluation.json','measure.tcl','measurement-evaluation.json','final.spef','power.rpt','critical-path.rpt','restored.sdc')
    if x.get('artifacts')!={n:ref(out/n) for n in names} or (out/'measure.tcl').read_text()!=measurement_tcl(out):raise ValueError('PPA artifact identity differs')
    log=(root/(b+'.log')).read_text();unit_values=units.verify(log)
    activity=cts.activity_readback(log,x['activityReport']);tap_activity.verify(log,read(q['branches'][b]['reservation']))
    constraints=placement.floor.insertion.constraints_readback((out/'restored.sdc').read_text())
    values=metrics(read(ref(root/(b+'-metrics.json'))),log,q['branches'][b]['clockPolicy'])
    return dict(result=ref(out/'result.json'),metrics=values,constraints=constraints,units=unit_values,activity=activity,metricSource=ref(root/(b+'-metrics.json')),nativeLog=ref(root/(b+'.log')),scope=POLICY['scope'],eligibleForFlow=False,eligibleForPpa=False)


def lease_shape(r,out,cpu):
    return dict(schemaVersion='acg.scheduler.allocation.v1',task=SCHEMA,request=r,outputDir=str(out),cpu=cpu,threads=1,serialCalls=2,nativeSecondsPerCall=BOUNDS['nativeSecondsPerCall'],cleanupSecondsPerCall=4,outerWallSeconds=BOUNDS['wallSeconds'],noRetry=True,maxConcurrentNative=1,libraryAdmission=False)


def execute(r,l,out):return runner.execute_pair(sys.modules[__name__],r,l,out)
def verify(stage_input,receipt_ref):return runner.verify_pair(sys.modules[__name__],stage_input,receipt_ref)

if __name__=='__main__':
    action,path,sha,b,out=sys.argv[1:]
    if action!='native':raise ValueError('native request/hash branch/output required')
    native(dict(path=path,sha256=sha),b,out)

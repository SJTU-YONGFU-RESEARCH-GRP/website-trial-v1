"""Exact measured timing-only merge and model-only execution identity delta."""
import copy
import json
import re
from pathlib import Path
import common_prects_data_repair_v1 as base
from support_role_resolver import lib_groups, NAME
from measured_characterization_v1 import references
ref, checked = base.ref, base.checked
FF={'research_composed_dff_reset','research_composed_dff_set'}
COMB={'research_buf_2inv_v1','sky130_fd_sc_hd__nand2_1_w3_0_disp1','sky130_inverter_w1_0'}


def replace_groups(text, kind, bodies):
    token=re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|[{}]',re.M)
    positions={}
    for m in re.finditer(r'(?m)^\s*'+kind+r'\s*\(\s*"?('+NAME+r')"?\s*\)\s*\{',text):
        depth=1
        for mark in token.finditer(text,m.end()):
            if mark.group()=='{':depth+=1
            elif mark.group()=='}':depth-=1
            if depth==0:break
        else:raise ValueError('unterminated exact group')
        if m.group(1) in positions:raise ValueError('duplicate exact group')
        positions[m.group(1)]=(m.start(),mark.end())
    if not set(bodies)<=set(positions):raise ValueError('replacement source group absent')
    for name in sorted(bodies,key=lambda x:positions[x][0],reverse=True):
        a,b=positions[name];text=text[:a]+'\n'+kind+' ('+name+') {'+bodies[name]+'}'+text[b:]
    return text


def exact_groups(text,kind):
    result={}
    token=re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|[{}]',re.M)
    for m in re.finditer(r'(?m)^\s*'+kind+r'\s*\(\s*"?('+NAME+r')"?\s*\)\s*\{',text):
        depth=1
        for mark in token.finditer(text,m.end()):
            if mark.group()=='{':depth+=1
            elif mark.group()=='}':depth-=1
            if depth==0:break
        else:raise ValueError('unterminated source group')
        if m.group(1) in result:raise ValueError('duplicate source group')
        result[m.group(1)]=text[m.end():mark.start()]
    return result


def descriptors(ff_ref,comb_ref):
    ff=json.loads(checked(ff_ref).read_text());comb=json.loads(checked(comb_ref).read_text())
    for item in references([ff,comb]):checked(item)
    if (ff.get('status')!='STRUCTURAL_DRIVE_DIAGNOSTIC_ONLY' or ff.get('eligibleForFlow') is not False
        or ff['axes']['inputSlewPs']!=[12,100,250] or ff['axes']['outputLoadF']!=[3e-15,2e-14,1e-13]):
        raise ValueError('actual 3x3 timing-only FF descriptor required')
    if (set(comb.get('selectedCells',[]))!=COMB or comb['scope'].get('timingOnly') is not True
        or comb['scope'].get('libraryEligible') is not False or comb['scope'].get('pairTolerance')!=.05):
        raise ValueError('actual diagnostic combinational timing descriptor required')
    return ff,comb


def merge_text(original,ff,comb):
    selected=dict(exact_groups(checked(ff['model']).read_text(),'cell'))
    if set(selected)!=FF:raise ValueError('exact two FF cells required')
    cc=exact_groups(checked(comb['model']).read_text(),'cell')
    if set(cc)!=COMB:raise ValueError('exact three combinational cells required')
    selected.update(cc)
    result=replace_groups(original,'cell',selected)
    additions=''
    for kind in ('lu_table_template','power_lut_template'):
        existing=exact_groups(original,kind);new=dict(existing)
        for d in (ff,comb):
            for name,body in exact_groups(checked(d['model']).read_text(),kind).items():
                if name in new and new[name]!=body:raise ValueError('template collision')
                if name not in new:additions+='\n'+kind+' ('+name+') {'+body+'}\n';new[name]=body
    first=re.search(r'(?m)^\s*cell\s*\(',result)
    if first is None:raise ValueError('missing cells')
    return result[:first.start()]+additions+result[first.start():]


def validate_library(original_ref,ff_ref,comb_ref,library_ref):
    ff,comb=descriptors(ff_ref,comb_ref)
    if comb['originalLibrary']!=original_ref:raise ValueError('combinational original identity differs')
    original=checked(original_ref).read_text();actual=checked(library_ref).read_text()
    if actual!=merge_text(original,ff,comb):raise ValueError('merged source bytes differ')
    old,new=lib_groups(original,'cell'),lib_groups(actual,'cell')
    if set(old)!=set(new) or any(new[n]!=old[n] for n in set(old)-FF-COMB):
        raise ValueError('unrelated cell changed')
    # Exact header retained; all supplied source threshold conventions are explicit.
    for d in (ff,comb):
        text=checked(d['model']).read_text()
        for key,value in [('input_threshold_pct_rise',50),('input_threshold_pct_fall',50),
            ('output_threshold_pct_rise',50),('output_threshold_pct_fall',50),
            ('slew_lower_threshold_pct_rise',20),('slew_lower_threshold_pct_fall',20),
            ('slew_upper_threshold_pct_rise',80),('slew_upper_threshold_pct_fall',80)]:
            if re.findall(r'\b'+key+r'\s*:\s*([0-9.]+)',text)!=[str(value)]:
                raise ValueError('source threshold convention differs')
    return ff,comb


def prepare(old_request,ff_ref,comb_ref,output):
    import scoped_async_snapshot_v1 as snapshot
    import scoped_async_runtime_v1 as scoped
    from cts_checkpoint_v2 import native_inventory
    old=json.loads(checked(old_request).read_text());base.recheck_execution(old)
    ff,comb=descriptors(ff_ref,comb_ref);root=Path(output);root.mkdir(parents=True,exist_ok=False)
    lib=root/'research-timing.lib'
    lib.write_text(merge_text(checked(comb['originalLibrary']).read_text(),ff,comb))
    validate_library(comb['originalLibrary'],ff_ref,comb_ref,ref(lib))
    branch=copy.deepcopy(old['branches']['treatment']);branch['library']=ref(lib)
    manifest=copy.deepcopy(branch['manifest'])
    manifest['closureAudit']['customLibertyFiles']=[ref(lib)];manifest['selectedLibertySha256']=ref(lib)['sha256']
    # Prior execution policy is already authenticated by the frozen request.
    # Rebind its identical helpers once, retaining the original semantic digest.
    (root/'activity').mkdir()
    branch['manifest'],branch['snapshotRebind']=snapshot.execution_manifest(manifest,root/'activity')
    branch['scopedReport']=scoped.validate(branch['manifest'])
    branch['masterSpec']=native_inventory(lib.read_text(),[checked(x).read_text() for x in branch['lefs']],branch['allowedMasters'])
    binding=dict(schemaVersion='acg.repair-timing-only-model-binding.v1',originalRequest=old_request,
        originalLibrary=comb['originalLibrary'],ffDescriptor=ff_ref,combDescriptor=comb_ref,
        library=ref(lib),treatment=branch,source=ref(__file__),eligibleForPpa=False)
    path=root/'binding.json';path.write_text(json.dumps(binding,indent=2)+'\n')
    verify(ref(path));return ref(path)


def verify(binding_ref):
    binding=json.loads(checked(binding_ref).read_text())
    if (binding.get('schemaVersion')!='acg.repair-timing-only-model-binding.v1'
        or binding.get('source')!=ref(__file__) or binding.get('eligibleForPpa') is not False):
        raise ValueError('model-only binding source/scope differs')
    old=json.loads(checked(binding['originalRequest']).read_text());base.recheck_execution(old)
    ff,comb=validate_library(binding['originalLibrary'],binding['ffDescriptor'],binding['combDescriptor'],binding['library'])
    b=binding['treatment'];prior=old['branches']['treatment']
    changed={'library','manifest','snapshotRebind','scopedReport','masterSpec'}
    if set(b)!=set(prior) or any(b[k]!=prior[k] for k in set(prior)-changed) or b['library']!=binding['library']:
        raise ValueError('model-only delta changed geometry/roles/limits/source inputs')
    base.verify_manifest_binding(prior,b)
    import scoped_async_runtime_v1 as scoped
    from cts_checkpoint_v2 import native_inventory,validate_roles
    scoped.recheck(b['manifest'],b['scopedReport']);lib=checked(b['library']).read_text()
    validate_roles(lib,b['roles'])
    if b['masterSpec']!=native_inventory(lib,[checked(x).read_text() for x in b['lefs']],b['allowedMasters']):
        raise ValueError('derived master inventory differs')
    if b['scopedReport']['selectedLiberty']!=b['library']:raise ValueError('scoped linked identity differs')
    effective=copy.deepcopy(old);effective['branches']['treatment']=b
    effective['modelBinding']=dict(descriptor=binding['ffDescriptor'],library=binding['library'],
        combinationalDescriptor=binding['combDescriptor'],axes=ff['axes'],eligibleForPpa=False)
    return effective,binding['originalRequest']

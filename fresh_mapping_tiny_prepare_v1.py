"""Host-only tiny same-kernel preparation; no subprocess/EDA invocation."""
import json, re, sys
from pathlib import Path
sys.path.insert(0, '/home/duhaochen/website-trial-v1/scripts/acg_cellgen')
import fresh_branch_mapping_v1 as m
base=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-fresh-branch-mapping-tiny-v1')
base.mkdir(exist_ok=False)
def save(name,value):
    return m.write_new(base/name,value)
def text(name,value):
    p=base/name;p.write_text(value);return m.ref(p)
flowroot=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow')
researchbase=Path('/home/duhaochen/AI-Core-Workshop/evidence')
ff=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1')
lefs=[researchbase/'acg-lef-cut-visibility-real-goldens-v3/inv9/candidate.lef',
researchbase/'acg-lef-cut-visibility-real-goldens-v3/nand/candidate.lef',
researchbase/'acg-latch-composite-lef-v1/candidate.lef',
ff/'physical-abstract-preparation-v2/reset/candidate.lef',
ff/'physical-abstract-preparation-v2/set/candidate.lef',
researchbase/'acg-research-tie-readiness-v1/geometry/research_tiehi_inv_v1/candidate.lef',
researchbase/'acg-research-tie-readiness-v1/geometry/research_tielo_inv_v1/candidate.lef',
researchbase/'acg-research-buffer-2inv-v1/revision-2/merged/candidate.lef']
sites={};macros={}
for p in lefs:
    value=p.read_text()
    for kind,out in (('SITE',sites),('MACRO',macros)):
        for hit in re.finditer(r'(?m)^'+kind+r' ([A-Za-z0-9_]+)\s*\n[\s\S]*?^END \1\s*$',value):
            name=hit.group(1);body=hit.group()
            if name in out and out[name]!=body:raise ValueError('conflicting LEF group '+name)
            out[name]=body
assert len(macros)==8
merged=text('research-selected.lef','VERSION 5.8 ;\nBUSBITCHARS "[]" ;\nDIVIDERCHAR "/" ;\n'+'\n'.join(sites.values())+'\n'+'\n'.join(macros.values())+'\nEND LIBRARY\n')
save('lef-assembly.json',dict(schemaVersion='acg.fresh-lef-assembly.v1',
    sources=[m.ref(p) for p in lefs],output=merged,
    policy='exact unique SITE and MACRO groups; no geometry or pin changes'))
toolsroot=Path('/home/duhaochen/OpenROAD-flow-scripts/tools/install')
binaries=dict(make=Path('/usr/bin/make'),yosys=toolsroot/'yosys/bin/yosys',
    abc=toolsroot/'yosys/bin/yosys-abc',python=Path('/usr/bin/python3.9'),
    openroad=toolsroot/'OpenROAD/bin/openroad')
runtime=set()
for p in (toolsroot/'yosys/share/yosys').rglob('*'):
    if p.is_file():runtime.add(p.resolve())
for name in ('libffi.so.8','libz.so.1','libtcl8.6.so','libreadline.so.8',
    'libstdc++.so.6','libm.so.6','libgcc_s.so.1','libc.so.6',
    'ld-linux-x86-64.so.2','libtinfo.so.6'):
    runtime.add((Path('/lib64')/name).resolve())
for name in ('env','bash','tee','touch','date','dirname','realpath','mkdir','sed','awk','cat'):
    runtime.add((Path('/usr/bin')/name).resolve())
for p in Path('/usr/lib64/python3.9/site-packages/yaml').rglob('*'):
    if p.is_file() and p.suffix in ('.py','.so'):runtime.add(p.resolve())
tool=save('toolchain.json',dict(schemaVersion='acg.fresh-mapping-toolchain.v1',
    flowRoot=str(flowroot),flowInventory={str(p.relative_to(flowroot)):m.ref(p)['sha256']
        for p in sorted(flowroot.rglob('*')) if p.is_file()},
    **{k:m.ref(p.resolve()) for k,p in binaries.items()},
    runtimeRefs=[m.ref(p) for p in sorted(runtime)],
    abcLoadSource=m.ref(flowroot/'platforms/sky130hd/config.mk')))
rtl=text('tiny.v',m.TINY_RTL)
sdc=m.ref('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/revision-6/scoped.sdc')
activity=save('activity.json',dict(schemaVersion='acg.fresh-tiny-activity.v1',
    scope='not consumed in RTL mapping',inputActivity='unavailable',powerQualified=False))
case=save('case.json',dict(schemaVersion='acg.fresh-tiny-case.v1',
    scope='SDC period only consumed by mapping; case restoration is later',
    inactiveAsync=dict(rst_ni=1),timingQualified=False))
support=save('physical-support.json',dict(schemaVersion='acg.fresh-physical-support.v1',
    contactCatalog=m.ref('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v5/contact-catalog.json')))
common=dict(rtl=[rtl],top='fresh_mapping_tiny',sdc=sdc,
    rc=m.ref(flowroot/'platforms/sky130hd/setRC.tcl'),activity=activity,case=case,
    technologyLef=m.ref(flowroot/'platforms/sky130hd/lef/sky130_fd_sc_hd.tlef'),
    commonGds=m.ref(researchbase/'acg-common-gds-superset-v1/revision-4-selected-support/attempt-1/common.gds'),
    toolchain=tool,tracks=m.ref(flowroot/'platforms/sky130hd/make_tracks.tcl'),
    floorplanFixture=m.ref('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/tiny-revision-2/actual/receipt.json'),
    physicalSupport=support)
branches=dict(reference=dict(liberty=m.ref(flowroot/'platforms/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib'),
    lef=m.ref(flowroot/'platforms/sky130hd/lef/sky130_fd_sc_hd_merged.lef')),
    treatment=dict(liberty=m.ref('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v5/common-prects-data-repair-preparation-v1/actual-drive-model-v5/timing-model-v4/research-timing.lib'),lef=merged))
recipe=m.flow.create_recipe(common,branches,base/'recipe.json')
run=m.flow.create_run(recipe,base/'run')
stage=m.flow.stage_path(base/'run','rtl-map');stage.mkdir()
intent=m.write_new(stage/'stage-input.json',m.flow.identity(run,'rtl-map',None))
request=m.prepare(intent,stage/'prepared')
plan=save('plan.json',dict(schemaVersion='acg.fresh-mapping-tiny-plan.v1',
    request=request,run=run,recipe=recipe,source=m.ref(m.__file__),
    tests=m.ref(Path(m.__file__).with_name('test_fresh_branch_mapping_v1.py')),
    preparation=m.ref(__file__),bounds=m.TINY_BOUNDS,cpu=18,
    scope='tiny same locked synthesis kernel only; no Ibex, ODB, placement, admission',
    limitations=['Full SDC not applied; period extraction only.',
      'Historical source geometry catalogs are shared inputs, never mapped checkpoints.',
      'Existing contact catalog is incomplete for arbitrary selected HD masters.',
      'No formal equivalence, timing/power/PPA or whole-flow qualification.']))
print(json.dumps(dict(plan=plan,request=request,output=m.read(request)['nativeRoot']),indent=2))


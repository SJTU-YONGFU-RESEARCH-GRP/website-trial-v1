#!/usr/bin/env python3
"""Physical-only OpenROAD Python checkpoint. Explicit scheduling GO required.
No native process is launched by this module. Run a pinned OpenROAD -exit -python
with ACG_PHYSICAL_PREPARATION, ACG_PHYSICAL_PREPARATION_SHA256,
ACG_PHYSICAL_BRANCH and ACG_PHYSICAL_OUTPUT set by the reviewed allocation.
"""
import json
import math
import os
from pathlib import Path
from physical_bringup_prepare import checked, prepare, mapped_module


def stage_lefs(refs, output):
    """OpenDB names dbLibs from LEF basenames; immutable unique copies avoid loss."""
    folder=Path(output)/'staged-lefs';folder.mkdir(exist_ok=False)
    staged=[]
    for index,source in enumerate(refs):
        data=checked(source)
        path=folder/('branch_'+str(index)+'_'+source['sha256']+'.lef')
        with path.open('xb') as f:f.write(data)
        target={'path':str(path),'sha256':source['sha256']}
        if checked(target)!=data:raise ValueError('staged LEF bytes changed')
        staged.append({'source':source,'staged':target})
    (folder/'manifest.json').write_text(json.dumps(staged,indent=2)+'\n')
    return staged


def run():
    import odb
    from openroad import Tech, Design
    ref={'path':os.environ['ACG_PHYSICAL_PREPARATION'],'sha256':os.environ['ACG_PHYSICAL_PREPARATION_SHA256']}
    original=json.loads(checked(ref)); branch=os.environ['ACG_PHYSICAL_BRANCH']
    if branch not in ('reference','treatment') or not original['ready']:
        raise ValueError('physical package not ready')
    output=Path(os.environ['ACG_PHYSICAL_OUTPUT']);output.mkdir(parents=True,exist_ok=False)
    fresh=prepare(original['request'],output/'revalidated')
    if fresh != original: raise ValueError('preparation changed')
    request=fresh['request']; spec=fresh['branches'][branch]
    tech=Tech();tech.readLef(request['technologyLef']['path'])
    staged=stage_lefs(spec['lefFiles'],output)
    for lef in staged:tech.readLef(lef['staged']['path'])
    design=Design(tech)
    empty=output/'empty.v';empty.write_text('module '+request['top']+'(); endmodule\n')
    # LEF masters and explicit OpenDB connectivity; no invented Liberty or timing.
    design.evalTclString('read_verilog {'+str(empty)+'}')
    design.evalTclString('link_design '+request['top'])
    block=design.getBlock();db=tech.getDB();dbu=db.getTech().getDbUnitsPerMicron()
    module=mapped_module(checked(request['mapped']),request['top'])
    masters={m.getName():m for lib in db.getLibs() for m in lib.getMasters()}
    nets={}
    def net(bit):
        if not (type(bit) is int and bit >= 0) and bit not in ('0','1'):
            raise ValueError('X/Z/unsupported mapped connection')
        if bit not in nets:nets[bit]=odb.dbNet.create(block,'n_'+str(bit))
        return nets[bit]
    for pg,kind in (('VDD','POWER'),('VSS','GROUND')):
        n=odb.dbNet.create(block,pg);n.setSigType(kind);n.setSpecial();nets[pg]=n
    bitcount=0
    for pname,p in module['ports'].items():
        for i,bit in enumerate(p['bits']):
            index=p.get('offset',0)+(len(p['bits'])-1-i if p.get('upto',0) else i)
            name=pname if len(p['bits'])==1 else pname+'['+str(index)+']'
            term=odb.dbBTerm.create(net(bit),name)
            term.setIoType(p['direction'].upper());bitcount+=1
    area=0
    def connect(inst,pin,n):
        iterm=inst.findITerm(pin)
        if iterm is None:raise ValueError('native missing ITerm '+pin)
        iterm.connect(n)
    for i,c in enumerate(module['cells'].values()):
        entry=spec['mapping'][c['type']];master=masters[entry['master']]
        inst=odb.dbInst.create(block,master,'mapped_'+str(i))
        area+=master.getWidth()*master.getHeight()
        for src,bits in c['connections'].items():connect(inst,entry['pins'][src],net(bits[0]))
        for pin,rail in entry['pg'].items():connect(inst,pin,nets[rail])
    # Real declared tie masters; no literal-supply or HD fallback.
    for bit,role in (('0','tie_low'),('1','tie_high')):
        if bit not in nets:continue
        provider=spec['support'][role][0];master=masters[provider['master']]
        inst=odb.dbInst.create(block,master,'constant_'+bit)
        area+=master.getWidth()*master.getHeight()
        connect(inst,provider['pin'],nets[bit])
        for term in inst.getITerms():
            kind=str(term.getMTerm().getSigType())
            if kind in ('POWER','GROUND'):
                term.connect(nets['VDD' if kind=='POWER' else 'VSS'])
            elif term.getNet() is None:
                if str(term.getMTerm().getIoType()) != 'OUTPUT':raise ValueError('unconnected tie input')
                unused=odb.dbNet.create(block,'unused_tie_'+bit+'_'+term.getMTerm().getName())
                term.connect(unused)  # real unused complementary output, not a supply or load
    sites=[s for lib in db.getLibs() for s in lib.getSites() if s.getName()==spec['site']]
    if len(sites)!=1:raise ValueError('ambiguous/missing native site')
    sw,sh=sites[0].getWidth(),sites[0].getHeight()
    if min(sw,sh,area)<=0:raise ValueError('nonpositive native site/area')
    for entry in spec['mapping'].values():
        master=masters[entry['master']]
        if master.getWidth()%sw or master.getHeight()!=sh:
            raise ValueError('master/site grid mismatch')
    pol=request['policy'];target=area/(pol['utilizationPercent']/100)
    width=math.ceil(math.sqrt(target/pol['aspectRatio'])/sw)*sw
    height=math.ceil(target/width/sh)*sh
    margin=math.ceil(pol['marginUm']*dbu/sw)*sw
    coords=lambda a:' '.join(format(v/dbu,'.12g') for v in a)
    command='initialize_floorplan -die_area {'+coords([0,0,width+2*margin,height+2*margin])+'} -core_area {'+coords([margin,margin,width+margin,height+margin])+'} -site {'+spec['site']+'}'
    design.evalTclString(command)
    expected=len(module['cells'])+sum(b in nets for b in ('0','1'))
    if len(block.getInsts())!=expected:raise ValueError('instance count mismatch')
    if len(block.getBTerms())!=bitcount:
        raise ValueError('BTerm count mismatch')
    if any(t.getNet() is None for inst in block.getInsts() for t in inst.getITerms()):
        raise ValueError('unconnected ITerm')
    if not block.getRows() or any(r.getSite().getName()!=spec['site'] for r in block.getRows()):
        raise ValueError('native floorplan rows mismatch')
    design.writeDb(str(output/'floorplan.odb'));design.writeDef(str(output/'floorplan.def'))
    checked(ref)
    for entry in staged:checked(entry['source']);checked(entry['staged'])
    for r in (request['mapped'],request['technologyLef'],request['sdc'],*spec['lefFiles'],*([request['commonGds']] if request['commonGds'] else []),*request['gdsSources'][branch]):
        checked(r)
    report={'diagnosticOnly':True,'eligibleForPpa':False,'eligibleForFlow':False,
            'branch':branch,'instances':expected,'bterms':bitcount,'rows':len(block.getRows()),
            'site':spec['site'],'floorplanCommand':command,'libertyRead':False,
            'sdcApplied':False,'placed':False,'pdnApplied':False,'routeRun':False,
            'scope':'Mapped physical connectivity and floorplan only; no equivalence, timing, power, legality or PG continuity claim.'}
    (output/'checkpoint.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':run()

#!/usr/bin/env python3
"""M02-only 7T latch from immutable PV-checked INV/NAND cards. No autocell solve."""
import argparse, contextlib, fcntl, hashlib, importlib.util, json, os, re
import resource, signal, struct, subprocess, sys, time
from itertools import permutations, product
from pathlib import Path
HERE = Path(__file__).resolve().parent
CELL = "research_7t_latch_n_v1"
ROOT = Path("/home/duhaochen/dtco-m2-inputs")
NAND = ROOT/"7t-nand-planner-derivative-v1/singleton-plus3-ascii-recovery-v1/actual/DEFAULT.gds"
INV = Path("/home/duhaochen/AI-Core-Workshop/evidence/acg-stepped-well-7t-lef-v1/candidate.gds")
NAND_SP = ROOT/"7t-nand-planner-derivative-v1/singleton-plus3-recovered-pv-v1/input/nand.sp"
INV_SP = INV.with_name("cell.sp")
PINNED = {str(NAND):"eb18b7f06f482e17656fa661c405e442a1077d6e5c296e8e5dbcdd5da80752a2",
          str(INV):"74216061affcacdba48262bebe3c3b7032c3141c5f8b8beb4246d7d86ef97302",
          str(NAND_SP):"d5666ecb4ac15117a0c5460d3d26474ad3dbdce1a0828300a0f5ee2fb6c32ae3",
          str(INV_SP):"47a45e7287afe4a09734fba85f046086d8f8e5b82eced6f09c1235d0618d30e1"}
OR = Path("/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad")
PLATFORM = Path("/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd")
MAP = ROOT/"ff-composed-architecture-v1/physical-abstract-preparation-v2/layer-map.json"
NAND_PV = ROOT/"7t-nand-planner-derivative-v1/singleton-plus3-recovered-pv-v2/actual/pv_summary.json"
INV_PV = ROOT/"sky130-phase2/stepped-well-v1/offgrid-terminal-v2/independent-pv-v1/run/pv_summary.json"
GATES = [("inv","inv",{"A":"GATE_N","Y":"E","VDD":"VDD","VSS":"VSS"}),
 ("set","nand",{"A":"D","B":"E","Y":"SB","VDD":"VDD","VSS":"VSS"}),
 ("reset","nand",{"A":"SB","B":"E","Y":"RB","VDD":"VDD","VSS":"VSS"}),
 ("q","nand",{"A":"SB","B":"QB","Y":"Q","VDD":"VDD","VSS":"VSS"}),
 ("qb","nand",{"A":"RB","B":"Q","Y":"QB","VDD":"VDD","VSS":"VSS"})]
ACTIVE = set()

def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def put(p,v): Path(p).write_text(json.dumps(v,indent=2)+"\n")
def ref(p): return {"path":str(p),"sha256":sha(p)}
def mem(): return int(next(x.split()[1] for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemAvailable:")))*1024
def check_refs(refs):
    for p,h in refs.items():
        if sha(p)!=h: raise ValueError("input drift: "+str(p))

def integer_nm_grid(p):
    raw=Path(p).read_bytes(); pos=0; count=0
    while pos<len(raw):
        n,kind,dtype=struct.unpack(">HBB",raw[pos:pos+4])
        if n<4 or n%2 or pos+n>len(raw): raise ValueError("bad GDS record")
        if kind in (15,16,48,49):
            if dtype!=3 or (n-4)%4: raise ValueError("bad coordinate record")
            vals=struct.unpack(">"+"i"*((n-4)//4),raw[pos+4:pos+n])
            if any(v%4 for v in vals): raise ValueError("source has fractional-nm coordinates")
            count+=len(vals)
        pos+=n
    return count

def stop(signum=None,frame=None):
    for process in tuple(ACTIVE):
        with contextlib.suppress(ProcessLookupError): os.killpg(process.pid,signal.SIGKILL)
    if signum is not None: raise SystemExit(128+signum)

def run(work,name,argv,timeout,memory=8):
    if mem()<64*1024**3: raise RuntimeError("MemAvailable below 64GiB")
    def limits():
        resource.setrlimit(resource.RLIMIT_AS,(memory*1024**3,memory*1024**3))
        os.nice(19)
    started=time.monotonic(); log=work/(name+".log"); timed=False; exited=None
    with log.open("x") as f:
        process=subprocess.Popen(argv,cwd=work,stdout=f,stderr=subprocess.STDOUT,
            start_new_session=True,preexec_fn=limits,env={**os.environ,"OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1"})
        ACTIVE.add(process)
        pid=process.pid
        try:
            while process.poll() is None:
                if time.monotonic()-started>timeout or mem()<64*1024**3:
                    timed=True
                    with contextlib.suppress(ProcessLookupError): os.killpg(pid,signal.SIGKILL)
                    break
                time.sleep(.25)
            exited=process.wait(timeout=10)
        finally:
            with contextlib.suppress(ProcessLookupError): os.killpg(pid,signal.SIGKILL)
            ACTIVE.discard(process)
    status={"argv":argv,"pid":pid,"exitCode":exited,"timedOutOrMemoryGuard":timed,
      "elapsedSeconds":round(time.monotonic()-started,3),"log":ref(log),"processGroupAbsent":not Path("/proc/"+str(pid)).exists()}
    put(work/(name+".status.json"),status)
    if exited or timed: raise RuntimeError(name+" failed; see "+str(log))
    return status

def flat_spice(cell=CELL,inv_source=None,nand_source=None):
    lines=[".subckt "+cell+" D GATE_N Q VDD VSS","*.PININFO D:I GATE_N:I Q:O VDD:B VSS:B"]
    for name,kind,pins in GATES:
        source=((inv_source or INV_SP) if kind=="inv" else (nand_source or NAND_SP)).read_text().splitlines()
        for line in source:
            if not line.startswith("X"): continue
            t=line.split(); nodes=[pins.get(n,name+"_"+n) for n in t[1:5]]
            lines.append("X"+name+"_"+t[0][1:]+" "+" ".join(nodes+t[5:]))
    lines.append(".ends "+cell)
    return "\n".join(lines)+"\n"

CARDS = r"""
import pya,json,hashlib
from pathlib import Path
c=json.loads(r'''__CFG__'''); w=Path(c['work']); result={}
h=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
def region(t,ix):
 r=pya.Region()
 for s in t.shapes(ix).each():
  if not s.is_text():r.insert(s.box if s.is_box() else s.polygon)
 return r
for kind,p in c['parents'].items():
 d=w/kind;d.mkdir();l=pya.Layout();l.read(p['gds']);t=l.top_cell();assert l.dbu==.00025 and t.child_instances()==0
 ix=l.find_layer(81,12); boxes=[s.box for s in t.shapes(ix).each() if s.is_box()];assert len(boxes)==1
 b=boxes[0];assert b.left==b.bottom==0 and b.height()==8400
 shift=2640 if kind=='nand' else 0; original=l.dup();t.transform(pya.Trans(shift,0))
 out=d/'candidate.gds';l.write(str(out));read=pya.Layout();read.read(str(out));read.top_cell().transform(pya.Trans(-shift,0))
 for ix in original.layer_indexes():
  j=read.find_layer(original.get_info(ix));a=region(original.top_cell(),ix);z=region(read.top_cell(),j)
  assert (a-z).is_empty() and (z-a).is_empty()
  texts=lambda cell,idx:sorted((s.text.string,s.text.x,s.text.y) for s in cell.shapes(idx).each() if s.is_text())
  assert texts(original.top_cell(),ix)==texts(read.top_cell(),j)
 width=b.width()+shift; assert width%120==0
 manifest={'technology':'sky130','schema_version':1,'mode':'routed','topcell':t.name,'sourceGdsSha256':h(out),
 'terminals':[{'expected_net':n} for n in p['pins']],'scope':'Diagnostic GDS-bound abstraction; independent historical full LVS is connectivity authority.'}
 (d/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
 boundary={'schemaVersion':'acg.lef.composite-boundary.v1','sourceGdsSha256':h(out),'topcell':t.name,'dbuUm':'0.00025',
 'sourceOriginDbu':[0,0],'sizeDbu':[width,8400],'provenance':'Exact rigid card translation to contain real signal-via overhang; no device/contact/routing edits.'}
 (d/'boundary.json').write_text(json.dumps(boundary,indent=2)+'\n')
 req={'gds':str(out),'manifest':str(d/'manifest.json'),'netlist':p['netlist'],'subckt':p['subckt'],'layerMap':c['map'],
 'lef':str(d/(kind+'.lef')),'evidence':str(d/'lef-evidence.json'),'siteWidthNm':30,'siteHeightNm':2100,'rowCount':1,
 'pins':p['pins'],'compositeBoundary':str(d/'boundary.json')}
 (d/'request.json').write_text(json.dumps(req,indent=2)+'\n')
 result[kind]={'master':t.name,'widthNm':width//4,'heightNm':2100,'railStartNm':shift//4,'translationNm':[shift//4,0],
 'source':p['gds'],'sourceSha256':h(p['gds']),'gds':str(out),'gdsSha256':h(out),'lef':str(d/(kind+'.lef')),'allNonTextInverseLayerUnionsExact':True}
(w/'cards.json').write_text(json.dumps(result,indent=2)+'\n')
"""

def cards(work):
    work.mkdir(); check_refs(PINNED)
    for p in (NAND_PV,INV_PV):
        v=json.loads(p.read_text())
        if v.get("overall_status")!="PASS" or v.get("pass") is not True: raise ValueError("historical PV not PASS")
    refs=dict(PINNED)
    for p in (NAND_PV,INV_PV,MAP,HERE/"lef_writer.py",HERE/"dff_official_assembly.py",OR,PLATFORM/"lef/sky130_fd_sc_hd.tlef",PLATFORM/"make_tracks.tcl",Path(__file__)):
        refs[str(p)]=sha(p)
    coords={str(p):integer_nm_grid(p) for p in (NAND,INV)}
    m=json.loads(MAP.read_text());m["boundaryPolicy"]="external-composite-v1";put(work/"layer-map.json",m)
    parents={"inv":{"gds":str(INV),"netlist":str(INV_SP),"subckt":"sky130_inverter","pins":{"A":"INPUT","Y":"OUTPUT","VDD":"POWER","VSS":"GROUND"}},
      "nand":{"gds":str(NAND),"netlist":str(NAND_SP),"subckt":"sky130_fd_sc_hd__nand2_1_placement_replay","pins":{"A":"INPUT","B":"INPUT","Y":"OUTPUT","VDD":"POWER","VSS":"GROUND"}}}
    cfg={"work":str(work),"map":str(work/"layer-map.json"),"parents":parents}
    (work/"cards.py").write_text(CARDS.replace("__CFG__",json.dumps(cfg)))
    run(work,"cards",["/usr/bin/klayout","-b","-r",str(work/"cards.py")],30)
    for kind in ("inv","nand"):
        run(work,"lef-"+kind,["/usr/bin/klayout","-b","-r",str(HERE/"lef_writer.py"),"-rd","request="+str(work/kind/"request.json")],30)
    for p in work.rglob("*"):
        if p.is_file(): refs[str(p)]=sha(p)
    put(work/"inputs.json",{"schemaVersion":"acg.m02.7t-latch.inputs.v1","refs":refs,"integerNmCoordinateCount":coords,
      "scope":"M02 experimental 7T cards, exact translation and cut-aware LEF; historical primitive PV does not qualify composed latch."})
    check_refs(refs)

def row_cost(cards,order):
    """Estimate peak concurrent horizontal spans and length weighted by congestion."""
    terminals={}
    x=4600
    for name,kind,ports in order:
        card=cards[kind]
        for pin,centers in card["padCentersNm"].items():
            if ports[pin]=="Q" and pin=="Y":
                centers=centers[:1]
            terminals.setdefault(ports[pin],[]).append([x+cx for cx,_ in centers])
        x+=1380*((card["widthNm"]+1350+1379)//1380)
    events={}
    for groups in terminals.values():
        if len(groups)<2: continue
        a,b=min(((min(xs),max(xs)) for xs in product(*groups)),key=lambda pair:pair[1]-pair[0])
        events[a]=events.get(a,0)+1
        events[b]=events.get(b,0)-1
    peak=cost=active=previous=0
    for coord,delta in sorted(events.items()):
        cost+=active*active*(coord-previous)
        active+=delta
        peak=max(peak,active)
        previous=coord
    return peak,cost


def sampled_latch_row(cards):
    return min(permutations(GATES),key=lambda order:row_cost(cards,order))


def sampled_dff_row(cards,gates):
    """Improve the two mirrored seed orders by relocating one gate at a time."""
    def improve(order):
        score=row_cost(cards,order)
        while True:
            best,best_score=order,score
            for i,gate in enumerate(order):
                rest=order[:i]+order[i+1:]
                for j in range(len(order)):
                    if j==i: continue
                    candidate=rest[:j]+[gate]+rest[j:]
                    cost=row_cost(cards,candidate)
                    if cost<best_score:
                        best,best_score=candidate,cost
            if best_score==score: return order
            order,score=best,best_score
    return min((improve(gates),improve(gates[::-1])),key=lambda order:row_cost(cards,order))


def prepare(work, sampled=None):
    cell=sampled['master'] if sampled else CELL
    row_height=sampled['variables']['cell_height_tracks']*300 if sampled else 2100
    # Align the row with a legal met5 track while retaining the met1/met3 phase.
    row_y=4080 if sampled else 3400
    top_y=row_y+row_height
    count=sampled['mosCount'] if sampled else 18
    evidence=json.loads((work/"inputs.json").read_text());check_refs(evidence["refs"])
    cs=json.loads((work/"cards.json").read_text());instances=[];nets={};x=4600
    dff=sampled is not None and sampled.get('function') in ('DFF_RESET','DFF_SET')
    ports_external=sampled['ports'] if sampled else ["D","GATE_N","Q","VDD","VSS"]
    if dff:
        gates=sampled_dff_row(cs,[(g['name'],g['kind'],g['ports']) for g in sampled['instances']])
    else:
        gates=sampled_latch_row(cs) if sampled else GATES
    for name,kind,ports in gates:
        c=cs[kind];instances.append({"instance":name,"kind":kind,"master":c["master"],"widthNm":c["widthNm"],
            "railStartNm":c["railStartNm"],**({"railEndNm":c["railEndNm"]} if sampled else {}),"originNm":[x,row_y],"orientation":"R0","ports":ports})
        for pin,net in ports.items():
            direction="out" if pin=="Y" else "pg" if pin in ("VDD","VSS") else "in"
            nets.setdefault(net,[]).append({"instance":name,"pin":pin,"direction":direction})
        x+=(1380*((c["widthNm"]+1350+1379)//1380) if sampled else c["widthNm"]+1350)
    end=instances[-1]["originNm"][0]+instances[-1]["widthNm"];signals=sorted(set(nets)-{"VDD","VSS"})
    assert len(instances)==(21 if dff else 5) and len(signals)==(24 if dff else 7)
    assert set(ports_external)<=set(nets)
    for n,terms in nets.items():
        drivers=sum(t["direction"]=="out" for t in terms)
        if n in set(ports_external)-{"Q","VDD","VSS"}: assert drivers==0
        elif n not in ("VDD","VSS"): assert drivers==1
    plan={"schemaVersion":"acg.m02.interdigit-dff.plan.v1" if dff else "acg.m02.7t-latch.plan.v1","instances":instances,"nets":nets,"cell":cell,
      "signalNetCount":len(signals),"totalNetCount":len(nets),"mosCount":count,"rowHeightNm":row_height,
      "externalPorts":ports_external,"parentBoundsNm":[4600,row_y,end,top_y],
      "sourceInputsSha256":sha(work/"inputs.json"),"primitivePV":"historical independent open-PDK PASS",
      "status":"PREPARED; composed connectivity/PV/characterization not yet checked"}
    if sampled and row_height==2100:
        # Keep the M1 power strap clear of the parent metal ends 100 nm below the row top.
        plan["supplyStrapYNm"]={"VDD":top_y+120,"VSS":row_y}
    put(work/"plan.json",plan); (work/"reference.sp").write_bytes(Path(sampled["reference"]["path"]).read_bytes() if sampled else flat_spice().encode())
    qx=230+460*((end+1000-230+459)//460); queries={"D":2070,"GATE_N":2530,"Q":qx};die=end+6000
    pin_y={n:4830 for n in queries}
    if sampled:
        # Expose each signal directly above the already route-tested primitive contact.
        queries={}
        for net in (n for n in ports_external if n not in ("VDD","VSS")):
            port=next(t for t in nets[net] if (t["pin"]=="Y")==(net=="Q"))
            pin=port["pin"]
            inst=next(i for i in instances if i["instance"]==port["instance"])
            centers=cs[inst["kind"]]["padCentersNm"][pin]
            # Keep the first latch output contact available for the feedback wire.
            cx,cy=centers[-1] if not dff and net=="Q" else centers[0]
            queries[net]=inst["originNm"][0]+cx
            pin_y[net]=inst["originNm"][1]+cy
    lines=["VERSION 5.8 ;",'DIVIDERCHAR "/" ;','BUSBITCHARS "[]" ;',"DESIGN "+cell+" ;",
      "UNITS DISTANCE MICRONS 1000 ;",f"DIEAREA ( 0 0 ) ( {die} 20000 ) ;",
      f"ROW row0 acg_sky130_research_w30_h{row_height} 4600 {row_y} N DO {(end-4600)//30} BY 1 STEP 30 0 ;",f"COMPONENTS {len(instances)} ;"]
    for i in instances:lines.append(f"- {i['instance']} {i['master']} + PLACED ( {i['originNm'][0]} {row_y} ) N ;")
    lines+=["END COMPONENTS",f"PINS {len(queries)} ;"]
    for n,xp in queries.items():
        direction="OUTPUT" if n=="Q" else "INPUT"
        lines.append(f"- {n} + NET {n} + DIRECTION {direction} + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {xp} {pin_y[n]} ) N ;")
    lines+=["END PINS","SPECIALNETS 2 ;"]
    for net,y,use in (("VDD",top_y,"POWER"),("VSS",row_y,"GROUND")):
        lines.append(f"- {net} "+" ".join(f"( {i['instance']} {net} )" for i in instances)+f" + USE {use}")
        if sampled:
            # The two NAND devices forming each interdigit master have separate M1 VDD islands.
            y=plan.get("supplyStrapYNm",{}).get(net,y)
            first,last=instances[0],instances[-1]
            start=first['originNm'][0]+first['railStartNm']
            stop=last['originNm'][0]+last['railEndNm']
            lines.append(f"  + ROUTED met1 140 ( {start} {y} ) ( {stop} * ) ;")
            continue
        for k,(a,b) in enumerate(zip(instances,instances[1:])):
            x1=a["originNm"][0]+a.get("railEndNm",a["widthNm"]);x2=b["originNm"][0]+b["railStartNm"]
            lines.append(f"  {'+ ROUTED' if k==0 else 'NEW'} met1 140 ( {x1} {y} ) ( {x2} * )"+(" ;" if k==len(instances)-2 else ""))
    lines+=["END SPECIALNETS",f"NETS {len(signals)} ;"]
    for net in signals:
        terms=" ".join(f"( {t['instance']} {t['pin']} )" for t in nets[net])
        if net in queries:terms+=f" ( PIN {net} )"
        lines.append(f"- {net} {terms} ;")
    lines+=["END NETS","END DESIGN"]
    (work/"cell.def").write_text("\n".join(lines)+"\n")
    read=[f"read_lef {PLATFORM/'lef/sky130_fd_sc_hd.tlef'}",f"read_lef {work/'inv/inv.lef'}",f"read_lef {work/'nand/nand.lef'}",
      f"read_def {work/'cell.def'}",f"source {PLATFORM/'make_tracks.tcl'}","set_thread_count 1","set_routing_layers -signal met1-met5" if sampled else "set_routing_layers -signal met1-met4"]
    obs=[]
    # Artificial boundary obstructions have their own spacing halo. Use the
    # proven native DFF setbacks and verify the actual wire/via boxes separately.
    setbacks={"met1":200,"met2":0,"met3":250,"met4":0,"met5":1610} if sampled else dict.fromkeys(("met1","met2","met3","met4"),0)
    if dff:
        # Keep the lowest metal inside the cell when routing clock and feedback signals.
        setbacks["met1"]=0
    for layer,setback in setbacks.items():
        obs += [f"create_obstruction -layer {layer} -region {{0 0 {die/1000} {(row_y-setback)/1000}}}",
                f"create_obstruction -layer {layer} -region {{0 {(top_y+setback)/1000} {die/1000} 20}}"]
        if sampled:
            obs += [f"create_obstruction -layer {layer} -region {{0 {row_y/1000} 4.6 {top_y/1000}}}",
                    f"create_obstruction -layer {layer} -region {{{end/1000} {row_y/1000} {die/1000} {top_y/1000}}}"]
    tcl=read+obs+["pin_access -min_access_points 1","write_db "+str(work/"pin-access.odb"),
      f"global_route -allow_congestion -verbose -guide_file {work/'route.guide'}",
      f"detailed_route -no_pin_access -droute_end_iter 30 -output_drc {work/'route-drc.rpt'}",
      f"write_def {work/'routed.def'}",f"write_db {work/'routed.odb'}"]
    if sampled:
        tcl.append('if {![design_is_routed -verbose]} {error "Sampled latch has unrouted nets"}')
    tcl.append("exit")
    (work/"route.tcl").write_text("\n".join(tcl)+"\n")
    (work/"preflight.tcl").write_text("\n".join(read+["pin_access -min_access_points 1",f"write_db {work/'preflight.odb'}","exit"])+"\n")
    resources={str(p):sha(p) for p in (work/"cell.def",work/"plan.json",work/"reference.sp",work/"route.tcl",work/"preflight.tcl")}
    put(work/"prepared.json",{"schemaVersion":"acg.m02.7t-latch.preparation.v1","refs":resources,
        "sourceInputsSha256":sha(work/"inputs.json"),"externalPortGridNm":queries,"nativeAutocellStarted":False,
        "no9TInputs":row_height==2100,"independentPV":"NOT_CHECKED","derivedNetlistMosCount":count})
    check_refs(evidence["refs"])

def checked_work(work):
    v=json.loads((work/"inputs.json").read_text());check_refs(v["refs"])
    p=json.loads((work/"prepared.json").read_text());check_refs(p["refs"])
    if p["sourceInputsSha256"]!=sha(work/"inputs.json"):raise ValueError("source input receipt drift")

def merge_template(source):
    replacements=[("PINS 4 ;","PINS 3 ;"),
      ("{'CLK', 'D', CFG['control'], 'Q'}","{'D', 'GATE_N', 'Q'}"),
      ("6100","5500"),("'mosCount': 70","'mosCount': 18"),
      ("acg.fallback-dff.exact-union.v1","acg.m02.7t-latch.exact-union.v1")]
    for old,new in replacements:
        if old not in source:raise ValueError("upstream merge template changed: "+old)
        source=source.replace(old,new)
    return source

def merge(work):
    checked_work(work)
    spec=importlib.util.spec_from_file_location("existing_dff_assembly",HERE/"dff_official_assembly.py")
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    cfg={"plan":str(work/"plan.json"),"routed":str(work/"routed.def"),
      "inv_gds":str(work/"inv/candidate.gds"),"nand_gds":str(work/"nand/candidate.gds"),
      "inv_lef":str(work/"inv/inv.lef"),"nand_lef":str(work/"nand/nand.lef"),
      "tlef":str(PLATFORM/"lef/sky130_fd_sc_hd.tlef"),"topcell":CELL,
      "target":str(work/"candidate.gds"),"report":str(work/"merge-audit.json"),"control":"GATE_N","nwell_bridge":False}
    text=merge_template(module.MERGE_TEMPLATE).replace("__CONFIG__",json.dumps(cfg))
    (work/"merge.py").write_text(text)
    run(work,"merge",["/usr/bin/klayout","-b","-r",str(work/"merge.py")],60)
    checked_work(work)

def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("stage",choices=("cards","prepare","preflight","route","merge"))
    a.add_argument("--work",required=True);a.add_argument("--cpu",type=int,default=41)
    args=a.parse_args();work=Path(args.work).resolve()
    if args.cpu not in os.sched_getaffinity(0):raise ValueError("CPU outside allowed affinity")
    os.sched_setaffinity(0,{args.cpu})
    for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,stop)
    with open("/tmp/acg-m02-7t-cpu"+str(args.cpu)+".lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.stage=="cards":cards(work)
        elif args.stage=="prepare":prepare(work)
        else:
            checked_work(work)
            if args.stage=="merge":merge(work)
            else:
                tcl=work/("preflight.tcl" if args.stage=="preflight" else "route.tcl")
                run(work,args.stage,[str(OR),"-no_init","-exit",str(tcl)],60 if args.stage=="preflight" else 180,16)
            checked_work(work)
if __name__=="__main__":main()

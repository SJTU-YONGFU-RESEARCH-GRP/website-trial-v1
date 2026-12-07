"""Source-bound supply declarations for five extracted research masters.

Adds only Liberty PG metadata; it grants no electrical qualification.
"""
import hashlib,json,re
from pathlib import Path
import repair_resize_semantics_v1 as sem

MASTER='research_buf_2inv_v1'
MASTERS={MASTER:('A','Y'),'sky130_inverter_w1_0':('A','Y'),'sky130_fd_sc_hd__nand2_1_w3_0_disp1':('A','B','Y')}
FF={'research_composed_dff_reset':('CLK','D','RN','Q'),'research_composed_dff_set':('CLK','D','SN','Q')}

def checked(ref):
    p=Path(ref['path']); data=p.read_bytes()
    if hashlib.sha256(data).hexdigest()!=ref['sha256']: raise ValueError('source hash differs')
    return data.decode()

def circuit(text,master):
    lines=[]
    for raw in text.splitlines():
        t=raw.strip()
        if not t or t.startswith('*'): continue
        if t.startswith('+'):
            if not lines: raise ValueError('orphan continuation')
            lines[-1]+=' '+t[1:].strip()
        else: lines.append(t)
    ports=set(MASTERS[master])|{'VDD','VSS'}
    if len(lines)<4 or lines[0].split()[:2]!=['.SUBCKT',master] or set(lines[0].split()[2:])!=ports or len(lines[0].split()[2:])!=len(ports) or lines[-1].split()!=['.ENDS',master]: raise ValueError('extracted circuit interface differs')
    devices=[]
    for line in lines[1:-1]:
        f=line.split()
        if len(f)<7 or not f[0].upper().startswith('M'): raise ValueError('unsupported extracted device')
        devices.append(f[1:6])
    pf='sky130_fd_pr__pfet_01v8_hvt';nf='sky130_fd_pr__nfet_01v8'
    internal={n for d in devices for n in d[:4]}-ports
    if master==MASTER:
        if len(internal)!=1: raise ValueError('unexpected internal nodes')
        n=internal.pop();expected=[[n,'A','VDD','VDD',pf],['Y',n,'VDD','VDD',pf],['VSS','A',n,'VSS',nf],['VSS',n,'Y','VSS',nf]]
    elif master=='sky130_inverter_w1_0':
        if internal: raise ValueError('unexpected internal nodes')
        expected=[['VDD','A','Y','VDD',pf],['VSS','A','Y','VSS',nf]]
    else:
        if len(internal)!=1: raise ValueError('unexpected internal nodes')
        n=internal.pop();expected=[['Y','B','VDD','VDD',pf],['VDD','A','Y','VDD',pf],[n,'B','VSS','VSS',nf],['Y','A',n,'VSS',nf]]
    if sorted(devices)!=sorted(expected): raise ValueError('extracted supply or topology differs')

def derive(library,lef,extracted):
    if set(extracted)!=set(MASTERS)|set(FF): raise ValueError('all five extracted circuits required')
    macros=sem.lef_blocks(lef,'MACRO'); cells=sem.library_cells(library); result=library
    for master,names in MASTERS.items():
        circuit(extracted[master],master)
        pins=sem.lef_blocks(macros[master],'PIN')
        if set(pins)!=set(names)|{'VDD','VSS'}: raise ValueError('LEF pin inventory differs')
        for name in (*names,'VDD','VSS'):
            direction='INOUT' if name in ('VDD','VSS') else ('OUTPUT' if name=='Y' else 'INPUT')
            use={'VDD':'POWER','VSS':'GROUND'}.get(name,'SIGNAL'); body=pins[name]
            d=re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',body);u=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',body)
            if d!=[direction] or u!=[use]: raise ValueError('LEF direction or supply type differs')
        body=cells[master];tree=sem.validate_liberty_structure(body); signal=sem.parsed_groups(tree,'pin')
        if set(signal)!=set(names) or sem.parsed_groups(tree,'pg_pin'): raise ValueError('unexpected original Liberty pins')
        for name in names:
            attrs=signal[name]['attrs'];direction='output' if name=='Y' else 'input'
            if attrs.get('direction')!=direction or 'related_power_pin' in attrs or 'related_ground_pin' in attrs: raise ValueError('original pin semantics differ')
        expected={'research_buf_2inv_v1':'A','sky130_inverter_w1_0':'!A','sky130_fd_sc_hd__nand2_1_w3_0_disp1':'!(A & B)'}[master]
        if not sem.equal_expr(signal['Y']['attrs'].get('function',''),expected,set(names)-{'Y'}): raise ValueError('logic function differs')
        mask=re.sub(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*',lambda m:' '*len(m.group()),body)
        inserts=[]
        for name in names:
            matches=list(re.finditer(r'\bpin\s*\(\s*'+name+r'\s*\)\s*\{',mask))
            if len(matches)!=1: raise ValueError('ambiguous pin source span')
            inserts.append((matches[0].end(),'\n      related_power_pin : "VDD";\n      related_ground_pin : "VSS";'))
        new=body
        for pos,value in sorted(inserts,reverse=True): new=new[:pos]+value+new[pos:]
        new='\n    pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; }\n    pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }'+new
        if result.count(body)!=1: raise ValueError('ambiguous original cell span')
        result=result.replace(body,new,1)
    for master,names in FF.items():
        # The preserved native sequential model is never recharacterized here.
        # Require the extracted device bodies and the LEF to agree on both rails.
        lines=[]
        for raw in extracted[master].splitlines():
            t=raw.strip()
            if not t or t.startswith('*'): continue
            if t.startswith('+'):
                if not lines: raise ValueError('orphan continuation')
                lines[-1]+=' '+t[1:].strip()
            else: lines.append(t)
        ports=set(names)|{'VDD','VSS'}
        if len(lines)<4 or lines[0].split()[:2]!=['.SUBCKT',master] or len(lines[0].split()[2:])!=len(ports) or set(lines[0].split()[2:])!=ports or lines[-1].split()!=['.ENDS',master]: raise ValueError('sequential extracted ports differ')
        devices=[]
        for line in lines[1:-1]:
            f=line.split()
            if len(f)<7 or not f[0].upper().startswith('M'): raise ValueError('unsupported sequential extracted element')
            d,g,src,bulk,model=f[1:6]
            if model=='sky130_fd_pr__pfet_01v8_hvt' and bulk=='VDD' or model=='sky130_fd_pr__nfet_01v8' and bulk=='VSS': devices.append((d,g,src,bulk,model))
            else: raise ValueError('sequential extracted supply body differs')
        if not any('VDD' in (x[0],x[2]) for x in devices) or not any('VSS' in (x[0],x[2]) for x in devices): raise ValueError('sequential supply disconnected')
        pins=sem.lef_blocks(macros[master],'PIN')
        if set(pins)!=ports: raise ValueError('sequential LEF pin inventory differs')
        for name in (*names,'VDD','VSS'):
            d='INOUT' if name in ('VDD','VSS') else ('OUTPUT' if name=='Q' else 'INPUT');u={'VDD':'POWER','VSS':'GROUND'}.get(name,'SIGNAL')
            if re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',pins[name])!=[d] or re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',pins[name])!=[u]: raise ValueError('sequential LEF typed pins differ')
        body=cells[master]; mask=re.sub(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*',lambda m:' '*len(m.group()),body)
        if re.search(r'\bpg_pin\s*\(',mask) or 'related_power_pin' in mask or 'related_ground_pin' in mask: raise ValueError('unexpected existing sequential supply')
        inserts=[]
        for name in names:
            found=list(re.finditer(r'\bpin\s*\(\s*'+name+r'\s*\)\s*\{',mask))
            if len(found)!=1 or mask[:found[0].start()].count('{')!=mask[:found[0].start()].count('}'): raise ValueError('ambiguous sequential pin span')
            inserts.append((found[0].end(),'\n      related_power_pin : "VDD";\n      related_ground_pin : "VSS";'))
        new=body
        for pos,value in sorted(inserts,reverse=True): new=new[:pos]+value+new[pos:]
        new='\n    pg_pin (VDD) { pg_type : primary_power; voltage_name : "VDD"; }\n    pg_pin (VSS) { pg_type : primary_ground; voltage_name : "VSS"; }'+new
        if result.count(body)!=1: raise ValueError('ambiguous sequential cell span')
        result=result.replace(body,new,1)
    parsed=sem.library_cells(result)
    for master in MASTERS: sem.check_pair(master,master,parsed,macros)
    return result

def generate(library_ref,lef_ref,extracted_ref,output):
    out=Path(output)
    if not out.is_absolute() or out.exists(): raise ValueError('fresh absolute output required')
    result=derive(checked(library_ref),checked(lef_ref),{k:checked(v) for k,v in extracted_ref.items()})
    out.mkdir(mode=0o700)
    lib=out/'research-timing-supply.lib';lib.write_text(result)
    def ref(p): return {'path':str(p.resolve()),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    record={'schemaVersion':'acg.research-selected-supply-binding.v2','library':library_ref,'lef':lef_ref,'extracted':extracted_ref,'source':ref(Path(__file__)),'checker':ref(Path(sem.__file__)),'output':ref(lib),'scope':'supply metadata only; no added characterization or admission','eligibleForFlow':False,'eligibleForPpa':False}
    (out/'binding.json').write_text(json.dumps(record,indent=2)+'\n')
    return record

#!/usr/bin/env python3
"""Conservative, diagnostic Liberty/LEF replacement proof; no native authority."""
import re
from decimal import Decimal
from support_role_resolver import lef_blocks

# Only explicitly understood combinational cell roles are admitted. Sequential,
# clock-gating and unrecognized semantic attributes fail closed.
BOOL = re.compile(r"\s*([A-Za-z_$][A-Za-z0-9_.$\[\]]*|[01!~&*|+^()'])")
CELL_KEYS = ('is_isolation_cell','is_level_shifter','is_retention_cell','always_on','is_clock_gating_cell','clock_gating_integrated_cell','level_shifter_type','level_shifter_data_pin','level_shifter_enable_pin')
PIN_KEYS = ('direction','function','three_state','power_down_function','related_power_pin','related_ground_pin','clock','clock_gate_clock_pin','clock_gate_enable_pin','clock_gate_test_pin','is_isolation_cell_data_pin','is_isolation_cell_enable_pin','isolation_cell_data_pin','isolation_cell_enable_pin')
PG_KEYS = ('pg_type','voltage_name','physical_connection','related_bias_pin')

def library_cells(text):
    """Select unique direct library cells using comment-aware lexical tokens."""
    token=re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|/\*|[A-Za-z_$][A-Za-z0-9_.$\[\]]*|[^\s]',re.S)
    stack=[]; result={}; libraries=0; segment=[]
    for match in token.finditer(text):
        v=match.group()
        if v in ('"','/*'): raise ValueError('unterminated library quote or comment')
        if v.startswith('//') or v.startswith('/*'): continue
        if v=='{':
            if not segment or segment[-1]!=')': raise ValueError('unsupported group declaration')
            depth=0; opening=None
            for i in range(len(segment)-1,-1,-1):
                if segment[i]==')': depth+=1
                elif segment[i]=='(':
                    depth-=1
                    if depth==0: opening=i;break
            if opening is None or opening!=1 or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',segment[opening-1]):
                raise ValueError('unsupported group declaration')
            kind=segment[opening-1]; args=segment[opening+1:-1];name=None
            if kind in ('library','cell'):
                if len(args)!=1: raise ValueError('invalid library or cell name')
                name=args[0].strip('"')
                if not re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_.$\[\]]*',name): raise ValueError('invalid library or cell name')
            if kind=='library':
                if stack or libraries: raise ValueError('ambiguous library group')
                libraries+=1
            if kind=='cell' and (len(stack)!=1 or stack[0][0]!='library'): raise ValueError('cell is not a direct library child')
            stack.append((kind,name,match.end()));segment=[]
        elif v=='}':
            if segment: raise ValueError('unclosed library declaration')
            if not stack: raise ValueError('unbalanced library brace')
            kind,name,start=stack.pop()
            if kind=='cell':
                if name in result: raise ValueError('duplicate cell')
                result[name]=text[start:match.start()]
            segment=[]
        elif v==';':
            ident=lambda t: bool(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',t))
            is_attr=len(segment)>=3 and ident(segment[0]) and segment[1]==':'
            is_call=len(segment)>=3 and ident(segment[0]) and segment[1]=='(' and segment[-1]==')'
            if not is_attr and not is_call: raise ValueError('malformed library declaration')
            segment=[]
        else: segment.append(v)
    if stack or libraries!=1 or segment: raise ValueError('incomplete library')
    return result

def expr(value, allowed):
    # Parse fully, using exact syntax-tree equality. This deliberately rejects
    # equivalent expressions spelled differently rather than guessing semantics.
    pos=0; tokens=[]
    while pos<len(value):
        m=BOOL.match(value,pos)
        if not m: raise ValueError('unsupported Boolean syntax')
        tokens.append(m.group(1)); pos=m.end()
    if len(allowed)>16 or len(tokens)>512: raise ValueError('Boolean bound')
    index=0
    def primary():
        nonlocal index
        if index>=len(tokens): raise ValueError('truncated expression')
        t=tokens[index]; index+=1
        if t in ('!','~'): return ('not',primary())
        if t=='(':
            v=parse(0)
            if index>=len(tokens) or tokens[index]!=')': raise ValueError('unclosed expression')
            index+=1
        elif t in ('0','1'): v=('const',t)
        elif t in allowed: v=('pin',t)
        else: raise ValueError('unknown expression variable '+t)
        while index<len(tokens) and tokens[index]=="'":
            index+=1; v=('not',v)
        return v
    precedence={'|':1,'+':1,'^':2,'&':3,'*':3}
    def parse(minp):
        nonlocal index
        left=primary()
        while index<len(tokens) and tokens[index] in precedence and precedence[tokens[index]]>=minp:
            op=tokens[index]; index+=1; right=parse(precedence[op]+1)
            left=({'|':'or','+':'or','^':'xor','&':'and','*':'and'}[op],left,right)
        return left
    tree=parse(0)
    if index!=len(tokens): raise ValueError('trailing Boolean syntax')
    return tree

def truth(tree, assignment):
    op=tree[0]
    if op=='const': return tree[1]=='1'
    if op=='pin': return assignment[tree[1]]
    if op=='not': return not truth(tree[1],assignment)
    a,b=truth(tree[1],assignment),truth(tree[2],assignment)
    return {'and':a and b,'or':a or b,'xor':a!=b}[op]

def equal_expr(a,b,allowed):
    import itertools
    aa,bb=expr(a,allowed),expr(b,allowed)
    for bits in itertools.product((False,True),repeat=len(allowed)):
        values=dict(zip(sorted(allowed),bits))
        if truth(aa,values)!=truth(bb,values): return False
    return True

def selected(values, keys): return {k:values[k] for k in keys if k in values}

def conditional_signatures(node, group="timing", allowed=None):
    if isinstance(node,str): node=validate_liberty_structure(node,'pin' if group!='leakage_power' else 'cell')
    permitted={'related_pin','timing_type','timing_sense','when','sdf_cond'}
    numeric={'value'} if group=='leakage_power' else set()
    out=[]
    for kind,arg,child in node['groups']:
        if kind!=group: continue
        a=child['attrs']
        if set(a)-permitted-numeric: raise ValueError('unsupported conditional attribute')
        for key in ('when','sdf_cond'):
            if key in a and allowed is not None: expr(a[key],allowed)
        out.append(tuple((k,a[k]) for k in sorted(permitted) if k in a))
    return sorted(out)

def parsed_groups(node,kind):
    out={}
    for group,arg,child in node['groups']:
        if group!=kind: continue
        name=arg.strip().strip('"')
        if not re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_.$\[\]]*',name) or name in out:
            raise ValueError('invalid or duplicate '+kind+' name')
        out[name]=child
    return out

def validate_liberty_structure(body, scope='cell'):
    """Consume all declarations in semantic scopes; reject unrecognized syntax.

    Numerical table bodies are intentionally opaque: their timing/power values
    are not part of this logical equivalence proof.
    """
    import re
    allowed_groups={
        'cell':{'pin','pg_pin','leakage_power'},
        'pin':{'timing','internal_power'},
        'pg_pin':set(), 'leakage_power':set(),
        'timing':{'cell_fall','cell_rise','fall_transition','rise_transition'},
        'internal_power':{'fall_power','rise_power'},
    }
    semantic=set(allowed_groups)
    def table(text):
        text=re.sub(r'\\\s*\n','',text)
        call=re.compile(r'\s*(index_[123]|values)\s*\((.*?)\)\s*;',re.S)
        position=0;seen=set()
        while position<len(text):
            if not text[position:].strip(): break
            item=call.match(text,position)
            if not item or item.group(1) in seen: raise ValueError('unsupported table declaration')
            seen.add(item.group(1)); raw=item.group(2)
            strings=re.findall(r'"([^"]*)"',raw)
            if not strings or re.sub(r'"[^"]*"|[,\s]','',raw): raise ValueError('unsupported table values')
            for row in strings:
                for number in row.split(','):
                    if not re.fullmatch(r'\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*',number): raise ValueError('invalid table number')
            position=item.end()
        if 'values' not in seen:raise ValueError('missing table values')
    # Preserve quotes and their contents while removing comments.
    tokens=re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*')
    body=tokens.sub(lambda m:m.group() if m.group().startswith('"') else ' '*len(m.group()),body)
    n=len(body);i=0;node={'attrs':{},'groups':[]}
    def ws():
        nonlocal i
        while i<n and body[i].isspace(): i+=1
    def quoted():
        nonlocal i
        i+=1
        while i<n:
            if body[i]=='\\': i+=2; continue
            if body[i]=='"': i+=1; return
            i+=1
        raise ValueError('unterminated Liberty quote')
    while True:
        ws()
        if i==n:return node
        m=re.match(r'[A-Za-z_][A-Za-z0-9_]*',body[i:])
        if not m: raise ValueError('unparsed Liberty declaration in '+scope)
        name=m.group();i+=len(name);ws()
        if i>=n: raise ValueError('truncated Liberty declaration')
        if body[i]==':':
            i+=1;start=i
            while i<n and body[i]!=';':
                if body[i]=='"': quoted();continue
                if body[i] in '{}':raise ValueError('invalid Liberty attribute')
                i+=1
            if i==n or not body[start:i].strip():raise ValueError('incomplete Liberty attribute')
            value=body[start:i].strip().strip('\"').strip()
            if name in node['attrs']: raise ValueError('duplicate attribute '+name)
            node['attrs'][name]=value
            i+=1;continue
        if body[i]!='(':raise ValueError('unsupported Liberty construct '+name)
        i+=1;start=i
        while i<n and body[i]!=')':
            if body[i]=='"':quoted();continue
            if body[i] in '({};':raise ValueError('invalid Liberty group argument')
            i+=1
        if i==n:raise ValueError('unterminated Liberty group argument')
        arg=body[start:i].strip(); i+=1;ws()
        if name in ('timing','internal_power','leakage_power') and arg: raise ValueError('unsupported Liberty group arguments '+name)
        if i>=n or body[i]!='{':raise ValueError('unsupported Liberty call '+name)
        if name not in allowed_groups[scope]:raise ValueError('unsupported Liberty group '+name+' in '+scope)
        i+=1;start=i;depth=1
        while i<n and depth:
            if body[i]=='"':quoted();continue
            if body[i]=='{':depth+=1
            elif body[i]=='}':depth-=1
            i+=1
        if depth:raise ValueError('unterminated Liberty group '+name)
        if name in semantic: child=validate_liberty_structure(body[start:i-1],name)
        else: table(body[start:i-1]);child=None
        node['groups'].append((name,arg,child))

def check_pair(old,new,cells,macros):
    if old not in cells or new not in cells or old not in macros or new not in macros:
        raise ValueError('master not in selected Liberty and LEF')
    a,b=cells[old],cells[new]
    atree,btree=validate_liberty_structure(a),validate_liberty_structure(b)
    ca,cb=atree['attrs'],btree['attrs']
    cell_allowed=set(CELL_KEYS)|{'area','cell_footprint','cell_leakage_power','driver_waveform_fall','driver_waveform_rise'}
    if (set(ca)|set(cb))-cell_allowed: raise ValueError('unrecognized cell attribute')
    if selected(ca,CELL_KEYS)!=selected(cb,CELL_KEYS): raise ValueError('cell special-role semantics differ')
    for k in set(ca)|set(cb):
        if re.search(r'(isolation|retention|level_shifter|clock_gat|always_on|power_down)',k) and k not in CELL_KEYS:
            raise ValueError('unsupported cell semantic attribute '+k)
    ap,bp=parsed_groups(atree,'pin'),parsed_groups(btree,'pin')
    ag,bg=parsed_groups(atree,'pg_pin'),parsed_groups(btree,'pg_pin')
    if set(ap)!=set(bp) or set(ag)!=set(bg): raise ValueError('Liberty pin inventory differs')
    if set(ap)&set(ag): raise ValueError('ambiguous signal/PG pin')
    allowed=set(ap)|set(ag)
    if len(allowed)>16: raise ValueError('Boolean pin limit')
    if conditional_signatures(atree,'leakage_power',allowed) != conditional_signatures(btree,'leakage_power',allowed):
        raise ValueError('conditional leakage semantics differ')
    for name in sorted(ap):
        x,y=ap[name]['attrs'],bp[name]['attrs']
        pin_allowed=set(PIN_KEYS)|{'capacitance','fall_capacitance','rise_capacitance','max_capacitance','max_transition'}
        if (set(x)|set(y))-pin_allowed: raise ValueError('unrecognized pin attribute')
        for k in set(x)|set(y):
            if re.search(r'(function|three_state|isolation|retention|clock_gat|related_.*pin|power_down|enable|state)',k) and k not in PIN_KEYS:
                raise ValueError('unsupported pin semantic attribute '+k)
        for key in PIN_KEYS:
            v,w=x.get(key),y.get(key)
            if (v is None)!=(w is None): raise ValueError('pin attribute missing '+name+'/'+key)
            if v is not None:
                if key in ('function','three_state','power_down_function'):
                    if not equal_expr(v,w,allowed): raise ValueError('Boolean semantics differ '+name+'/'+key)
                elif v!=w: raise ValueError('pin semantics differ '+name+'/'+key)
        if x.get('direction') not in ('input','output','inout'): raise ValueError('missing pin direction')
        if conditional_signatures(ap[name],allowed=allowed) != conditional_signatures(bp[name],allowed=allowed):
            raise ValueError('conditional timing arc semantics differ '+name)
        if conditional_signatures(ap[name],'internal_power',allowed) != conditional_signatures(bp[name],'internal_power',allowed):
            raise ValueError('conditional internal-power semantics differ '+name)
    for name in sorted(ag):
        if (set(ag[name]['attrs'])|set(bg[name]['attrs']))-set(PG_KEYS): raise ValueError('unrecognized PG attribute')
        if selected(ag[name]['attrs'],PG_KEYS)!=selected(bg[name]['attrs'],PG_KEYS):
            raise ValueError('PG semantics differ '+name)
        if not ag[name]['attrs'].get('pg_type'): raise ValueError('missing pg_type')
    for master in (old,new):
        pins=lef_blocks(macros[master],'PIN')
        if set(pins)!=set(ap)|set(ag): raise ValueError('LEF/Liberty pin inventory differs')
        for pin,body in pins.items():
            d=re.findall(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',body)
            u=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',body)
            if len(d)!=1 or len(u)!=1: raise ValueError('LEF pin type missing/ambiguous')
            if pin in ap and d[0].lower()!=ap[pin]['attrs'].get('direction'): raise ValueError('LEF signal direction differs')
            if pin in ag:
                pg=ag[pin]['attrs'].get('pg_type','')
                pg_use={'primary_power':'POWER','primary_ground':'GROUND','nwell':'GROUND','pwell':'POWER'}
                if pg not in pg_use or u[0].upper()!=pg_use[pg]:
                    raise ValueError('unsupported Liberty PG type or LEF USE differs')
    return {'status':'PRELIMINARY_ONLY_NOT_AUTHORITY','old':old,'new':new}

def audit_replacements(before,after,cells,macros,buffer_master,buffer_output,allowed):
    """Check every original instance and reuse existing buffer-collapse topology.

    Caller must authenticate all supplied inputs and run its surrounding stage
    verification. Output is diagnostic and is not a new producer receipt.
    """
    import copy
    import common_prects_data_repair_v1 as base
    bi,ai=before['instances'],after['instances']
    if not bi or not set(bi)<=set(ai): raise ValueError('original instance missing')
    adjusted=copy.deepcopy(after)
    cache={}; ledger=[]
    def area(master):
        hits=re.findall(r'(?im)^\s*SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;',macros[master])
        if len(hits)!=1: raise ValueError('invalid LEF master size')
        w,h=map(Decimal,hits[0])
        if not w.is_finite() or not h.is_finite() or w<=0 or h<=0: raise ValueError('invalid LEF dimensions')
        return w*h
    for name,old in sorted(bi.items()):
        new=ai[name]
        if old.get('pg')!=new.get('pg'): raise ValueError('original typed PG connectivity changed '+name)
        if old.get('master')!=new.get('master'):
            if old.get('fixed') or new.get('fixed'): raise ValueError('fixed master changed '+name)
            pair=(old['master'],new['master'])
            if pair not in cache: cache[pair]=check_pair(*pair,cells,macros)
            if pair[1] not in allowed or pair[0] not in allowed: raise ValueError('replacement outside selected masters')
            old_area,new_area=area(pair[0]),area(pair[1])
            ledger.append({'instance':name,'oldMaster':pair[0],'newMaster':pair[1],
                'oldAreaUm2':str(old_area),'newAreaUm2':str(new_area),'areaDeltaUm2':str(new_area-old_area)})
            adjusted['instances'][name]['master']=pair[0]
    try:
        topology=base.audit_topology(before,adjusted,buffer_master,buffer_output,allowed)
    except ValueError as exc:
        topology={'status':'REJECTED','reason':str(exc)}
    return {'status':'PRELIMINARY_ONLY_NOT_AUTHORITY','replacementCount':len(ledger),
        'resizeAreaDeltaUm2':str(sum((Decimal(x['areaDeltaUm2']) for x in ledger),Decimal(0))),
        'pairCount':len(cache),'replacements':ledger,'topology':topology,'eligibleForPpa':False}

def prove_inserted_buffer(master,cells,macros):
    check_pair(master,master,cells,macros)
    c=cells[master]; tree=validate_liberty_structure(c); ca=tree['attrs']
    if any(ca.get(k,'false').lower() not in ('false','0') for k in CELL_KEYS):
        raise ValueError('inserted special-role cell')
    pins=parsed_groups(tree,'pin'); inputs=[]; outputs=[]
    for name,body in pins.items():
        a=body['attrs']
        if a.get('direction')=='input': inputs.append(name)
        elif a.get('direction')=='output': outputs.append(name)
        else: raise ValueError('inserted buffer direction')
        if any(k in a for k in ('three_state','clock_gate_clock_pin','clock_gate_enable_pin','clock_gate_test_pin','isolation_cell_data_pin','isolation_cell_enable_pin')):
            raise ValueError('inserted buffer special pin')
        if a.get('clock','false').lower() not in ('false','0'): raise ValueError('inserted clock pin')
    if len(inputs)!=1 or len(outputs)!=1: raise ValueError('inserted buffer must have one input/output')
    output=pins[outputs[0]]['attrs'].get('function')
    if output is None or not equal_expr(output,inputs[0],set(inputs)):
        raise ValueError('inserted cell not unconditional noninverting buffer')
    return inputs[0],outputs[0]

def audit_repair(before,after,cells,macros,allowed,rails):
    """Diagnostic graph/semantic audit; caller must bind and replay all sources."""
    if set(rails)!={'POWER','GROUND'} or any(not isinstance(v,str) or not v for v in rails.values()) or rails['POWER']==rails['GROUND']:
        raise ValueError('invalid authenticated rails')
    bi,ai=before['instances'],after['instances'];bt,at=before['terminals'],after['terminals']
    if not bi or not set(bi)<=set(ai) or not set(bt)<=set(at): raise ValueError('original inventory removed')
    def area(master):
        hits=re.findall(r'(?im)^\s*SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;',macros[master])
        if len(hits)!=1: raise ValueError('invalid LEF master size')
        w,h=map(Decimal,hits[0])
        if not w.is_finite() or not h.is_finite() or w<=0 or h<=0: raise ValueError('invalid LEF dimensions')
        return w*h
    pairs={}; ledger=[]
    for name,old in sorted(bi.items()):
        new=ai[name]
        if old['pg']!=new['pg']: raise ValueError('original typed PG connectivity changed')
        if old['fixed'] and new!=old: raise ValueError('fixed object changed')
        if old['master']!=new['master']:
            if new['fixed'] or old['master'] not in allowed or new['master'] not in allowed: raise ValueError('unselected/fixed replacement')
            pair=(old['master'],new['master'])
            if pair not in pairs: pairs[pair]=check_pair(*pair,cells,macros)
            x,y=area(pair[0]),area(pair[1]);ledger.append({'instance':name,'oldMaster':pair[0],'newMaster':pair[1],'oldAreaUm2':str(x),'newAreaUm2':str(y),'areaDeltaUm2':str(y-x)})
    extra=set(ai)-set(bi); terminals={}
    for key in set(at)-set(bt):
        if not key.startswith('I:') or '/' not in key: raise ValueError('unexpected added terminal')
        inst,pin=key[2:].rsplit('/',1);terminals.setdefault(inst,set()).add(pin)
    if set(terminals)!=extra: raise ValueError('inserted terminal inventory differs')
    parent={};edges=[]; inserted={};proven={}; pgcache={}; inserted_ledger=[]; unbound_pg=0
    def find(x):
        parent.setdefault(x,x); root=x
        while parent[root]!=root:root=parent[root]
        while parent[x]!=x: old=parent[x];parent[x]=root;x=old
        return root
    def join(a,b):
        x,y=find(a),find(b)
        if x==y: raise ValueError('inserted buffer cycle or redundant merge')
        parent[x]=y
    for name in sorted(extra):
        inst=ai[name];master=inst['master']
        if inst['fixed'] or master not in allowed: raise ValueError('unselected/fixed inserted master')
        if master not in proven:
            proven[master]=prove_inserted_buffer(master,cells,macros)
            pgcache[master]=parsed_groups(validate_liberty_structure(cells[master]),'pg_pin')
        pgpins=pgcache[master]; native_pg=inst.get('pg')
        if not isinstance(native_pg,dict) or set(native_pg)!=set(pgpins): raise ValueError('inserted typed PG pin inventory differs')
        physical_pins=lef_blocks(macros[master],'PIN')
        for pgname,entry in native_pg.items():
            uses=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',physical_pins[pgname])
            if len(uses)!=1 or entry.get('type')!=uses[0].upper() or entry.get('type') not in ('POWER','GROUND'):
                raise ValueError('inserted native PG type differs')
            net=entry.get('net')
            if net is None: unbound_pg+=1
            elif net!=rails[entry['type']]: raise ValueError('inserted PG net differs from authenticated rail')
        inserted_ledger.append({'instance':name,'master':master,'pg':native_pg})
        i,o=proven[master]
        if terminals[name]!={i,o}: raise ValueError('inserted signal pins differ')
        a,b=at['I:'+name+'/'+i],at['I:'+name+'/'+o]
        if a['direction']!='INPUT' or b['direction']!='OUTPUT' or a['net'] is None or b['net'] is None: raise ValueError('inserted buffer direction/floating')
        join(a['net'],b['net']);edges.append((a['net'],b['net']));inserted[master]=inserted.get(master,0)+1
    drivers={}
    for key,term in at.items():
        is_driver=term['direction']==('INPUT' if key.startswith('B:') else 'OUTPUT')
        if is_driver and term['net'] is not None:drivers.setdefault(term['net'],[]).append(key)
    for a,b in edges:
        if len(drivers.get(a,[]))!=1 or len(drivers.get(b,[]))!=1: raise ValueError('inserted net driver count')
    old_groups={};new_groups={}
    for key,old in bt.items():
        new=at[key]
        if {k:v for k,v in old.items() if k!='net'}!={k:v for k,v in new.items() if k!='net'}: raise ValueError('original terminal type differs')
        x=('floating',key) if old['net'] is None else ('net',old['net'])
        y=('floating',key) if new['net'] is None else ('net',find(new['net']))
        old_groups.setdefault(x,set()).add(key);new_groups.setdefault(y,set()).add(key)
    canonical=lambda groups: sorted(sorted(v) for v in groups.values())
    if canonical(old_groups)!=canonical(new_groups): raise ValueError('original endpoint partition differs')
    anchored={find(at[key]['net']) for key in bt if at[key]['net'] is not None}
    if any(find(a) not in anchored for a,_ in edges): raise ValueError('unanchored inserted buffer')
    return {'status':'PRELIMINARY_ONLY_NOT_AUTHORITY','resizeCount':len(ledger),'resizePairs':len(pairs),'replacements':ledger,
        'resizeAreaDeltaUm2':str(sum((Decimal(x['areaDeltaUm2']) for x in ledger),Decimal(0))),
        'insertedCount':len(extra),'insertedInstances':inserted_ledger,'insertedByMaster':{k:{'count':v,'masterAreaUm2':str(area(k)),'totalAreaUm2':str(area(k)*v)} for k,v in sorted(inserted.items())},
        'originalEndpointPartitionsPreserved':True,'unboundInsertedPgPins':unbound_pg,
        'insertedPgStatus':'UNBOUND_PENDING_PG_STAGE' if unbound_pg else 'BOUND_TO_EXPECTED_RAILS',
        'eligibleForFlow':False,'eligibleForPpa':False}

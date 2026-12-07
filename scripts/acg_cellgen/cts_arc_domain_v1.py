"""Additive raw-TSV analysis: actual arc input slew and same-cell output load."""
import math
def arc_coordinates(rows,arcs,domains,unknown_slew_nets):
    index={};by_instance={}
    for row in rows:
        key=(row['instance'],row['pin'])
        if key in index:raise ValueError('duplicate actual pin')
        index[key]=row
        by_instance.setdefault(row['instance'],[]).append(row)
    result=[]
    for instance,actual in sorted(by_instance.items()):
        masters={r['master'] for r in actual}
        if len(masters)!=1:raise ValueError('ambiguous actual master')
        master=next(iter(masters))
        for related,output in arcs.get(master,[]):
            item=dict(instance=instance,master=master,relatedPin=related,outputPin=output,status='UNAVAILABLE')
            a=index.get((instance,related));y=index.get((instance,output))
            if a is None or y is None or a['direction']!='INPUT' or y['direction']!='OUTPUT':
                item['reason']='actual arc endpoints unavailable';result.append(item);continue
            item.update(inputNet=a['net'],outputNet=y['net'])
            if a['net'] in unknown_slew_nets:
                item['reason']='input slew ancestry unavailable';result.append(item);continue
            try:slew=[float(a[k])*1e-9 for k in ('slewRise','slewFall')];load=float(y['totalCap'])
            except (ValueError,KeyError,TypeError):
                item['reason']='actual numeric observation unavailable';result.append(item);continue
            if any(not math.isfinite(x) or x<0 for x in slew+[load]):
                item['reason']='invalid actual observation';result.append(item);continue
            item.update(inputSlewSeconds=slew,outputLoadFarads=load,status='OBSERVED_STA_PROPOSAL')
            domain=domains.get(master+'/'+related+'/'+output,domains.get(master))
            if domain is None:
                item.update(status='UNAVAILABLE',reason='measured arc domain unavailable')
            else:
                slo,shi=domain['slewSeconds'];llo,lhi=domain['loadFarads']
                item['withinCharacterizedRectangle']=all(slo<=s<=shi for s in slew) and llo<=load<=lhi
            result.append(item)
    return dict(arcs=result,qualification=False,scope='STA proposals only; no electrical validation')


def timing_groups(body):
    """Retained Liberty timing() bodies, including quoted braces/comments."""
    import re
    token=re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|[{}]')
    for match in re.finditer(r'\btiming\s*\(\s*\)\s*\{',body):
        depth=1
        for part in token.finditer(body,match.end()):
            if part.group()=='{':depth+=1
            elif part.group()=='}':depth-=1
            if depth==0:break
        else:raise ValueError('unterminated timing group')
        yield body[match.end():part.start()]

def actual_arc_metadata(liberty,expected):
    """Authenticate explicit combinational arcs and actual table coordinates."""
    import re
    from support_role_resolver import lib_groups
    if not re.search(r'time_unit\s*:\s*"1ns"',liberty) or not re.search(
        r'capacitive_load_unit\s*\(\s*1(?:\.0*)?\s*,\s*"?pf"?\s*\)',liberty,re.I):
        raise ValueError('expected actual ns/pF units')
    cells=lib_groups(liberty,'cell');templates=lib_groups(liberty,'lu_table_template')
    arcs={};domains={}
    def axis(body,fallback,n):
        match=re.findall(r'\bindex_'+str(n)+r'\s*\(\s*"([^"]+)"\s*\)',body)
        if not match:match=re.findall(r'\bindex_'+str(n)+r'\s*\(\s*"([^"]+)"\s*\)',fallback)
        if len(match)!=1:raise ValueError('ambiguous actual table axis')
        values=[float(x.strip()) for x in match[0].split(',')]
        if not values or any(not math.isfinite(v) or v<=0 for v in values) or values!=sorted(set(values)):
            raise ValueError('invalid actual table axis')
        return min(values),max(values)
    for master,pairs in expected.items():
        pins=lib_groups(cells[master],'pin');arcs[master]=[]
        for related,output in pairs:
            if related not in pins or output not in pins:raise ValueError('declared arc pin absent')
            groups=[g for g in timing_groups(pins[output]) if re.findall(
                r'\brelated_pin\s*:\s*"([^"]+)"\s*;',g)==[related]]
            if not groups:raise ValueError('actual related-pin timing arc absent')
            slews=[];loads=[]
            for group in groups:
                for kind in ('cell_rise','cell_fall','rise_transition','fall_transition'):
                    tables=lib_groups(group,kind)
                    if len(tables)!=1:raise ValueError('actual four-table combinational arc required')
                    name,body=next(iter(tables.items()));template=templates[name]
                    if not re.search(r'variable_1\s*:\s*"?input_net_transition"?\s*;',template) or not re.search(
                        r'variable_2\s*:\s*"?total_output_net_capacitance"?\s*;',template):
                        raise ValueError('actual table variables unsupported')
                    slews.append(axis(body,template,1));loads.append(axis(body,template,2))
            slew=[max(a for a,b in slews)*1e-9,min(b for a,b in slews)*1e-9]
            load=[max(a for a,b in loads)*1e-12,min(b for a,b in loads)*1e-12]
            if slew[0]>slew[1] or load[0]>load[1]:raise ValueError('no shared actual arc rectangle')
            arcs[master].append([related,output])
            domains[master+'/'+related+'/'+output]=dict(slewSeconds=slew,loadFarads=load,
                basis='intersection-of-actual-four-table-axes',electricalQualification=False)
    return dict(arcs=arcs,domains=domains)

def primary_input_roots(def_text,constant_ports):
    import re
    section=re.search(r'(?ms)^PINS\s+\d+\s*;(.*?)^END PINS',def_text)
    if not section:raise ValueError('actual DEF PINS inventory absent')
    roots={};constant={}
    for item in section.group(1).split(';'):
        if not item.strip():continue
        name=re.findall(r'^\s*-\s+(\S+)',item)
        net=re.findall(r'\+\s+NET\s+(\S+)',item)
        direction=re.findall(r'\+\s+DIRECTION\s+(INPUT|OUTPUT|INOUT)\b',item)
        if len(name)!=1 or len(net)!=1 or len(direction)!=1:raise ValueError('ambiguous actual BTerm')
        if direction[0]=='INPUT':
            target=constant if name[0] in constant_ports else roots
            if name[0] in target:raise ValueError('duplicate actual input')
            target[name[0]]=net[0]
    if set(constant)!=set(constant_ports):raise ValueError('declared constant port absent')
    return dict(transitionRoots=roots,constantInputs=constant)

"""Actual post-CTS STA observation/domain report; no electrical qualification."""
import csv,json,math
from pathlib import Path
from collections import Counter
import repaired_cts_runner_v3 as runner
import cts_arc_domain_v1 as arc_module
import paired_cts_diagnostic_v1 as diagnostic_module
import support_role_resolver as resolver_module
from cts_arc_domain_v1 import actual_arc_metadata,arc_coordinates,primary_input_roots,timing_groups
from paired_cts_diagnostic_v1 import unknown_slew_nets
from support_role_resolver import lib_groups
from paired_physical_flow_v1 import checked,reference

def output_arcs(liberty,allowed,omitted):
    import re
    cells=lib_groups(liberty,'cell');result={}
    for master in allowed:
        for output,body in lib_groups(cells[master],'pin').items():
            if not re.search(r'direction\s*:\s*"?output"?\s*;',body):continue
            for group in timing_groups(body):
                related=re.findall(r'related_pin\s*:\s*"([^"]+)"\s*;',group)
                if len(related)==1 and master+'/'+related[0] not in omitted and all(lib_groups(group,k) for k in ('cell_rise','cell_fall','rise_transition','fall_transition')):
                    result.setdefault(master,set()).add((related[0],output))
    return {m:sorted(v) for m,v in result.items()}

def lexical_format(text):
    import re
    token=re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|[{};]')
    return token.sub(lambda m:m.group()+'\n' if m.group() in ('{','}',';') else m.group(),text)

def run(request_ref,receipt_ref,output):
    request,effective,lineages=runner.verify(request_ref,receipt_ref)
    sources=[reference(Path(m.__file__).resolve()) for m in (arc_module,diagnostic_module,resolver_module)] + [reference(Path(__file__).resolve())]
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    report=dict(schemaVersion='acg.repaired-postcts-domain.v3',status='ACTUAL_POSTCTS_STA_PROPOSALS_ONLY',
        request=request_ref,receipt=receipt_ref,sourceBindings=sources,branches={},qualification=False,eligibleForPpa=False,
        limitations=['STA observations and table-axis coverage do not establish electrical qualification.',
          'Unknown slew ancestry remains unknown; no unobserved value is replaced with zero.',
          'PG connectivity, substrate coverage, route and full-flow qualification remain unproved.'])
    for branch in ('reference','treatment'):
        actual=lineages[branch];b=effective['branches'][branch]
        liberty=lexical_format(checked(b['library']).read_text())
        scope=actual['scopedReport'];omitted={m+'/'+v['pin'] for m,v in scope['masters'].items()}
        expected=output_arcs(liberty,b['allowedMasters'],omitted)
        meta=actual_arc_metadata(liberty,expected)
        with checked(actual['observation']).open() as f:
            if f.readline().strip()!='# schema=acg.cts-domain-observation.v1 slew=ns net_capacitance=F geometry=DBU':raise ValueError('observer units differ')
            rows=list(csv.DictReader(f,delimiter='\t'))
        if len({(r['instance'],r['pin']) for r in rows})!=len(rows):raise ValueError('duplicate actual pin')
        roots=primary_input_roots(checked(actual['finalDef']).read_text(),{'rst_ni'})
        availability={m:dict(timingAvailable=m in expected) for m in b['allowedMasters']}
        unknown=unknown_slew_nets(rows,availability,omitted,set(roots['transitionRoots'].values()))
        coordinates=arc_coordinates(rows,meta['arcs'],meta['domains'],unknown)
        coordpath=out/(branch+'.coordinates.json');coordpath.write_text(json.dumps(coordinates,indent=2,allow_nan=False)+'\n')
        counts=Counter(a['status'] for a in coordinates['arcs'])
        counts['outsideCharacterizedRectangle']=sum(a.get('withinCharacterizedRectangle') is False for a in coordinates['arcs'])
        report['branches'][branch]=dict(checkpoint=actual['checkpoint'],library=b['library'],observation=actual['observation'],
            physicalDef=actual['finalDef'],observedPins=len(rows),unknownSlewNets=len(unknown),
            counts=dict(counts),coordinates=reference(coordpath),domains=meta['domains'])
    # Revalidate after consuming every actual file; no stale receipt promotion.
    runner.verify(request_ref,receipt_ref)
    for source in sources: checked(source)
    path=out/'report.json';path.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    return reference(path)

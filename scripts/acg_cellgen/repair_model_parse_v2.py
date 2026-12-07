"""Additive retained-log validation of actual CLK-Q arc rows; no native rerun."""
import re
import repair_model_parse_v1 as previous


def verify(text,library_ref):
    result=previous.verify(text,library_ref)
    for name,section in result['nativeCellReports'].items():
        match=re.search(r'(?m)^\s*Timing arcs\s*$',section)
        if match is None:raise ValueError('actual timing arc section unavailable')
        arcs=section[match.end():]
        lines=[line.strip() for line in arcs.splitlines() if line.strip()]
        starts=[i for i,line in enumerate(lines) if line=='CLK -> Q']
        if len(starts)!=1:raise ValueError('actual CLK-Q register arc row missing/ambiguous: '+name)
        index=starts[0]
        if lines[index+1:index+2]!=['Reg Clk to Q']:raise ValueError('actual register arc role differs')
        edges=set()
        for line in lines[index+2:]:
            edge=re.fullmatch(r'(rise|fall) -> (rise|fall)',line)
            if edge is None:break
            edges.add(edge.groups())
        if edges!={('rise','rise'),('rise','fall')}:
            raise ValueError('actual rising-clock Q edge arcs unavailable')
    result['actualClkQRegisterArcRowsVerified']=True
    return result

"""Fresh actual final inventory over every bound selected LEF and Liberty."""
from paired_split_pdn_handoff_v1 import checked

def final_native_inventory(block, manifest, support_report, authenticated_physical_masters):
    """Derive actual final masters and PG links, including inserted support cells.

    The same selected-library/support catalog audit determines allowed masters
    before flow and at this checkpoint; a diagnostic count is never an input.
    """
    from collections import Counter
    import support_role_integration_v1 as support
    from support_role_resolver import lef_blocks,lib_groups
    support.recheck(support_report)
    support.selected_support_audit(manifest,support_report)
    audit=manifest['closureAudit']
    lef='\n'.join(checked(ref).read_text() for ref in audit['customLefFiles'])
    lib='\n'.join(checked(ref).read_text() for ref in audit['customLibertyFiles'])
    if not isinstance(authenticated_physical_masters, list) or any(not isinstance(x,str) or not x for x in authenticated_physical_masters):raise ValueError('invalid authenticated physical-only masters')
    available=set(lib_groups(lib,'cell'))|set(support_report['supportMasters'])|set(authenticated_physical_masters)
    explicit=manifest.get('finalAllowedMasters')
    if not isinstance(explicit,list) or not explicit or any(not isinstance(x,str) or not x for x in explicit) or len(set(explicit))!=len(explicit):raise ValueError('missing explicit final master whitelist')
    allowed=set(explicit)
    if not allowed<=available:raise ValueError('final whitelist absent from selected library/support roles')
    if not allowed<=set(lef_blocks(lef,'MACRO')):raise ValueError('allowed final masters absent from selected LEF')
    instances=[];seen=set();counts=Counter()
    for inst in block.getInsts():
        name=inst.getName();master=inst.getMaster().getName()
        if name in seen or master not in allowed:raise ValueError('duplicate instance or unapproved final master')
        seen.add(name);counts[master]+=1
        if str(inst.getOrient())!='R0' or str(inst.getPlacementStatus()) not in ('PLACED','LOCKED','FIRM'):
            raise ValueError('final instance is unplaced or mirrored')
        pg=[];pins=set()
        for term in inst.getITerms():
            port=term.getMTerm();pin=port.getName();typ=str(port.getSigType())
            if pin in pins:raise ValueError('duplicate final terminal')
            pins.add(pin)
            if typ in ('POWER','GROUND'):
                net=term.getNet();expected='VDD' if typ=='POWER' else 'VSS'
                if net is None or net.getName()!=expected or str(net.getSigType())!=typ or not net.isSpecial():
                    raise ValueError('final PG terminal is not attached to its actual SpecialNet')
                pg.append((pin,expected,typ))
        if {p[1] for p in pg}!={'VDD','VSS'}:raise ValueError('final master lacks both PG terminal connections')
        instances.append({'instance':name,'master':master,'pg':sorted(pg)})
    if not instances:raise ValueError('empty final master inventory')
    return {'instances':sorted(instances,key=lambda i:i['instance']),'masterCounts':dict(sorted(counts.items())),
            'instanceCount':len(instances),'approvedMasters':sorted(allowed)}


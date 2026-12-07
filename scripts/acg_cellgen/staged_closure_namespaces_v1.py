"""Typed historical namespace edges for host verification fences; no native calls.

Only the existing pinned SKY130 PV profile may be an image-identity leaf.
Scientific PV result acceptance remains with the original producer verifier.
"""
from pathlib import Path
import support_physical as pv

PROFILE_SHA='981bf6515eee0888e88895ddd5f59b6e75c2280dd553d8d46522bd3883de0230'
REQUEST_SCHEMAS={
 'acg.selected-support.context-pv-request.v1',
 'acg.research-tie.pv-request.v1','acg.research-tie.pv-request.v2',
 'research.latch.six-signal-route.pv-request.v1',
}
PLAN_SCHEMAS={
 'acg.research-tie.standalone-pv-plan.v1',
 'acg.latch-row-pair.flatten.pv-plan.v1',
 'acg.latch-row-pair.flatten.readiness-review.v1',
 'acg.bounded-row-latch-cut-aware-independent-pv.v1',
}


def edges(document_ref,value,proof):
    """Return all host refs and explicitly authenticated image-profile leaves.

    The caller still fences the complete parent, profile and argv bytes. A
    random same-shaped object or path prefix never changes reference semantics.
    """
    refs=list(proof.references(value));profiles={}
    if not isinstance(value,dict):return refs,profiles
    schema=value.get('schemaVersion',value.get('schema'))
    if schema=='acg.official-flat-contact-census.v1':
        relative=value.get('request')
        if not isinstance(relative,dict) or set(relative)!={'path','sha256'} or relative['path']!='request.json':
            raise ValueError('exact census-relative request edge required')
        resolved=dict(relative,path=str(Path(document_ref['path']).parent/'request.json'))
        proof.checked(resolved)
        refs=[resolved if r is relative else r for r in refs]
    # Two historical latch documents declare a sibling predecessor using '..'.
    # Resolve only that named edge; require a symlink-free route and exact hash.
    predecessor_key={
        'research.latch.six-signal-route.execution.v1':'predecessorPreparation',
        'research.latch.six-signal-route.preparation.v1':'predecessor',
    }.get(schema)
    if predecessor_key and predecessor_key in value:
        original=value[predecessor_key]
        path=Path(original['path'])
        if not path.is_absolute():raise ValueError('absolute latch predecessor required')
        cursor=Path(path.anchor)
        for part in path.parts[1:]:
            cursor=cursor/part
            if cursor.is_symlink():raise ValueError('historical predecessor symlink forbidden')
        resolved=dict(original,path=str(path.resolve()))
        proof.checked(resolved)
        refs=[resolved if r is original else r for r in refs]
    if schema not in REQUEST_SCHEMAS|PLAN_SCHEMAS:return refs,profiles
    # These schemas explicitly carry profile input refs, as opposed to values
    # embedded in arbitrary reports. All other refs retain ordinary host meaning.
    profile_refs=[r for r in refs if Path(r['path']).name=='profile.json']
    if not profile_refs:return refs,profiles
    if schema in REQUEST_SCHEMAS and value.get('imageId')!=pv.IMAGE:
        raise ValueError('PV enclosing request image identity differs')
    argv_refs=[r for r in refs if Path(r['path']).name in ('argv.json','pv-argv.json')]
    for profile_ref in profile_refs:
        proof.checked(profile_ref)
        if profile_ref['sha256']!=PROFILE_SHA:
            raise ValueError('unsupported or changed pinned PV profile bytes')
        profile=proof.read(profile_ref)
        assets=profile.get('assets',{})
        if (profile.get('variant')!='A' or profile.get('pdk_root')!='/pdk'
            or assets.get('klayout',{}).get('sha256')!=pv.KLAYOUT
            or assets.get('drc_deck',{}).get('sha256')!=pv.DECKS['sky130A_mr']
            or assets.get('feol_deck',{}).get('sha256')!=pv.DECKS['sky130A_feol']):
            raise ValueError('pinned existing PV tool/deck policy differs')
        witnesses=[]
        for argv_ref in argv_refs:
            argv=proof.read(argv_ref)
            if not isinstance(argv,list) or not all(isinstance(x,str) for x in argv):
                raise ValueError('PV argv must be retained string array')
            mounts=[argv[i+1] for i,x in enumerate(argv[:-1]) if x=='-v']
            if profile_ref['path']+':/profile.json:ro' in mounts:
                if argv.count(pv.IMAGE)!=1:raise ValueError('PV argv image identity differs')
                witnesses.append(argv_ref)
        if len(witnesses)!=1:raise ValueError('one authenticated exact PV profile mount/image required')
        profiles[profile_ref['path']]=dict(profile=profile_ref,imageId=pv.IMAGE,argv=witnesses[0],assets=assets)
    return refs,profiles


def consumed_edges(value, proof, stage):
    """Exact first-six current producer read contracts, not archival replay.

    Return (expanded refs, byte-only evidence refs), or None for ordinary edges.
    Fresh initial placement reads catalog values and source geometry; it does
    not execute historical graph/handoff producers. Optional export/PPA are
    only hash-checked by these six stages. Later adapters require separate
    reviewed dependency contracts and are deliberately not covered here.
    """
    if stage not in ('rtl-map','initial-placement','repair','floorplan','placement','cts'):
        return None
    if not isinstance(value,dict):return None
    schema=value.get('schemaVersion')
    if schema=='acg.fresh-physical-support.v1':
        if not {'schemaVersion','contactCatalog'}<=set(value) or set(value)-{'schemaVersion','contactCatalog','export','ppa'}:
            raise ValueError('exact fresh physical support fields required')
        return [value['contactCatalog']], [value[k] for k in ('export','ppa') if k in value]
    if schema=='acg.master-local-body-contact-catalog.v1':
        # physical_spec() authenticates sourceGds/lef/frameEvidence for each
        # actual master. Fence every entry conservatively before mapping exists.
        # JSON frame evidence is bound bytes, not code execution authority.
        refs=[]
        for entry in value.get('masters',{}).values():
            for key in ('sourceGds','lef'):
                if key not in entry:raise ValueError('contact source geometry required')
                refs.append(entry[key])
            if entry.get('frameEvidence') is not None:refs.append(entry['frameEvidence'])
        # The catalog bytes seal its archival inputs list; current physical_spec
        # never reads those historical helper paths. Keep top-level evidence
        # manifests and every actually consumed master source independently bound.
        refs.extend(value[key] for key in ('previousCatalog','officialCensus') if key in value)
        return [],refs
    return None

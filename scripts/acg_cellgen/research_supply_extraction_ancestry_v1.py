"""Check selected physical source ancestry for a diagnostic extraction request."""
import hashlib, json
from pathlib import Path
import repair_resize_semantics_v1 as sem

def checked(ref):
    p=Path(ref['path'])
    if not p.is_absolute() or p.is_symlink() or not p.is_file(): raise ValueError('invalid source path')
    data=p.read_bytes()
    if hashlib.sha256(data).hexdigest()!=ref['sha256']: raise ValueError('source digest mismatch')
    return data

def validate(export_ref,selected_lef_ref,master,source_gds_ref):
    manifest=json.loads(checked(export_ref)); selected=checked(selected_lef_ref).decode()
    if manifest.get('schemaVersion')!='acg.fresh-physical-export.v1': raise ValueError('unexpected export schema')
    e=manifest['masters'][master]
    if e.get('top')!=master: raise ValueError('export top mismatch')
    selected_gds=checked(e['gds']); source_gds=checked(source_gds_ref)
    original_lef=checked(e['lef']).decode(); frame=json.loads(checked(e['frameEvidence']))
    selected_macros=sem.lef_blocks(selected,'MACRO'); original_macros=sem.lef_blocks(original_lef,'MACRO')
    if master not in selected_macros or master not in original_macros or selected_macros[master]!=original_macros[master]: raise ValueError('selected LEF macro differs')
    if source_gds!=selected_gds:
        if frame.get('schemaVersion')!='acg.gds.source-frame.evidence.v1' or frame.get('topcell')!=master or frame.get('inverseSignatureExact') is not True: raise ValueError('source frame proof missing')
        if frame.get('sourceGdsSha256')!=source_gds_ref['sha256'] or frame.get('normalizedGdsSha256')!=e['gds']['sha256']: raise ValueError('source frame hashes differ')
        if frame.get('inputs',{}).get('sourceGds',{}).get('sha256')!=source_gds_ref['sha256'] or frame.get('inputs',{}).get('lef')!=e['lef']: raise ValueError('frame source inputs differ')
        checked(frame['inputs']['sourceGds']); checked(frame['inputs']['lef'])
    else:
        if frame.get('schemaVersion')!='acg.source-zero-boundary-union-frame.v1' or frame.get('top')!=master or frame.get('gds')!=e['gds'] or frame.get('lef')!=e['lef']: raise ValueError('direct frame differs')
    return {'master':master,'sourceGds':source_gds_ref,'selectedGds':e['gds'],'selectedLef':selected_lef_ref,'sourceLef':e['lef'],'frameEvidence':e['frameEvidence'],'export':export_ref}

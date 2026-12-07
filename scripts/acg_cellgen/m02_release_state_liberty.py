"""Export web-selected Liberty views with repeated recovery or removal measurements."""
import argparse
import fcntl
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from char_bridge import attribute, groups
from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_state_liberty import sources
from m02_ibex_finish_from_floorplan import checked
from m02_publish_dff_release import sta_readback, read_sta_release
from m02_release_state_bracket import verify_kinds
from m02_selected_assertion_timing import read_release_table
from m02_selected_dff_state_campaign import publish
from support_role_resolver import lib_groups


def render(text, req, original, changes):
    read_release_table(req,text,dict(passSeconds=original))
    cell = lib_groups(text,'cell')[req['master']]
    pin = lib_groups(cell,'pin')[req['pins']['async']]
    revised = pin
    for kind,seconds in changes.items():
        arc, = [body for _,body in groups(pin,'timing') if attribute(body,'timing_type')==kind+'_rising']
        pattern = r'(rise_constraint\s*\(scalar\)\s*\{\s*values\s*\(\s*")([-+.\deE]+)(")'
        match, = re.finditer(pattern,arc)
        require(revised.count(arc)==1,'Ambiguous release arc')
        revised = revised.replace(arc,arc[:match.start(2)]+format(seconds*1e9,'.15g')+arc[match.end(2):])
    require(text.count(cell)==cell.count(pin)==1,'Ambiguous Liberty cell or control pin')
    result = text.replace(cell,cell.replace(pin,revised))
    read_release_table(req,result,dict(passSeconds=dict(original,**changes)))
    return result


def export(qualification, role, kinds, work, *, acquire=False):
    web = read(qualification)
    selection = load(web['releaseReadback'])
    master,row = next((m,r) for m,r in selection['cells'].items() if load(r['template'])['asyncControl']['kind']==role)
    req = load(row['template'])
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    cell, = [c for c in assembly['selection']['cells'] if c['masterName']==master]
    actual = load(cell['evidence']['characterization'])['request']
    require(load(actual)==req and actual['sha256']==row['template']['sha256'],'Wrong selected source')
    views = sources(dict(qualification=ref(qualification),request=actual,master=master))
    ordered = sorted(kinds)
    if acquire:
        verify_kinds(qualification,role,ordered,work,False)
    replay = verify_kinds(qualification,role,ordered,work,True)
    proofs = {kind:ref(path) for kind,path in replay.items()}
    values = {side:{} for side in views}
    for kind,binding in proofs.items():
        proof = load(binding)
        paths = proof['paths']
        for side in ('direct','independent'):
            values[side][kind] = paths[side]['value']
        intervals = [p['bracket'] for p in paths.values()]
        require(max(p['failCoordinateSeconds'] for p in intervals)<min(p['passCoordinateSeconds'] for p in intervals),
                'No shared state boundary between paths')
        values['selected'][kind] = max(p['passCoordinateSeconds'] for p in intervals)
    target = work/'views'/ref(qualification)['sha256']/master/'-'.join(sorted(kinds))
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.with_suffix('.lock').open('a') as lock, TemporaryDirectory(dir=target.parent) as tmp:
        fcntl.flock(lock,fcntl.LOCK_EX)
        stage = Path(tmp)/'views'
        stage.mkdir()
        result = dict(request=row['template'],qualification=ref(qualification),workflow=cell['workflowId'],
                      measurements=proofs,views={})
        for side,source in views.items():
            sub = stage/side
            sub.mkdir()
            expected = dict(row['seconds'],**values[side])
            lib = sub/'candidate.lib'
            lib.write_text(render(checked(source).read_text(),req,row['seconds'],values[side]))
            observed,log = sta_readback(req,lib,expected,sub)
            result['views'][side] = dict(source=source,liberty=dict(ref(lib),path=str(target/side/lib.name)),
                                        seconds=observed,log=dict(ref(log),path=str(target/side/log.name)))
        if target.exists():
            old = read(target/'manifest.json')
            for side,v in result['views'].items():
                saved = old['views'][side]
                checked(saved['liberty'])
                require(read_sta_release(checked(saved['log']),v['seconds'])==v['seconds'],'Archived STA differs')
                v['log'] = saved['log']
            require(result==old,'Prior release export differs from replay')
        else:
            publish(stage/'manifest.json',result)
            stage.rename(target)
    return target/'manifest.json'


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('role',choices=('reset','set'))
    parser.add_argument('work',type=Path)
    parser.add_argument('--kind',choices=('recovery','removal'),action='append')
    parser.add_argument('--acquire',action='store_true',help='Measure missing repetitions before replay and export')
    args = parser.parse_args()
    print(export(args.qualification.resolve(),args.role,set(args.kind or ('recovery','removal')),args.work.resolve(),acquire=args.acquire))

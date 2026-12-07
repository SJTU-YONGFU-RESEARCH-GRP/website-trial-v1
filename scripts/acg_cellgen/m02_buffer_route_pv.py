"""Run the established independent Sky130 checks on a routed M02 buffer."""
import argparse
from collections import Counter
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import mkdtemp
from xml.etree import ElementTree

from m02_interdigit_nand_route import checked, read, ref, save

RECIPE = Path(__file__).resolve().parents[2]/'evidence/acg-m02-architecture-doe-v1/interdigit-nand-placement-v1/h9-composed-source-v1/phase-one/command.json'
RECIPE_SHA = '5b413aada900d63deb149a06475d4f9b08cdd8006ef556a541fbd11059791195'


def pv_container(args):
    env = dict(os.environ, XDG_RUNTIME_DIR=str(Path(args[args.index('--runroot')+1]).parent))
    if env.get('M02_CAMPAIGN_SLICE') == 'm02campaign.slice':
        args = args.copy()
        i = args.index('--cgroups=disabled')
        args[i:i+1] = ['--cgroup-parent=m02campaign.slice','--timeout=320']
        env['DBUS_SESSION_BUS_ADDRESS'] = f'unix:path=/run/user/{os.getuid()}/bus'
    return args, env


def check_route(path):
    route = read(path)
    if route['returnCode'] != 0 or read(checked(route['nativeRoute']))['outcome'] != 'ROUTED':
        raise ValueError('Independent verification requires a completed native route')
    inputs = [checked(item) for item in route['inputs']]
    cmd = route['command']
    if inputs != [Path(cmd[i]) for i in (0,2,4,6,8)]:
        raise ValueError('Route command differs from its recorded inputs')
    original = read(inputs[-1])['cell_name']
    master = route['routedGds']['master']
    if original != 'research_buf_2inv_v1' or master != original+'_placement_replay':
        raise ValueError('Buffer source and layout master do not correspond')
    source = inputs[3]
    gds = checked(route['routedGds']['stream'])
    out = Path(mkdtemp(prefix='physical-',dir=path.parent))
    (out/'run').mkdir()
    shutil.copyfile(gds,out/'cell.gds')
    schematic,count = re.subn(r'(?im)^(\.(?:subckt|ends)\s+)'+re.escape(original)+r'\b',
                              lambda m:m[1]+master,source.read_text())
    if count != 2:
        raise ValueError('Expected one named buffer subcircuit and matching end')
    reference = out/'cell.sp'
    reference.write_text(schematic)
    recipe = checked(dict(path=str(RECIPE),sha256=RECIPE_SHA))
    args = [s.replace(str(recipe.parent),str(out)).replace('/inputs/nand.','/inputs/cell.')
            for s in read(recipe)]
    for key in ('--cell','--topcell'):
        args[args.index(key)+1] = master
    args[args.index('--rm'):args.index('--rm')] = ['--userns=keep-id','--user',f'{os.getuid()}:{os.getgid()}']
    args, env = pv_container(args)
    save(out/'command.json',args)
    with (out/'run.log').open('w') as stream:
        proc = subprocess.run(args,stdout=stream,stderr=subprocess.STDOUT,timeout=330,
                              env=env)
    return verify_result(path,out,master,gds,source,reference,proc.returncode)


def verify_result(path,out,master,gds,source,reference,returncode,*,ports=frozenset({"A","Y","VDD","VSS"})):
    summary = out/'run/pv_summary.json'
    data = read(summary)
    digest = ref(gds)['sha256']
    source_hash = ref(reference)['sha256']
    drc,lvs = data['drc'],data['lvs']
    if (data['topcell']!=master or data['layout_topcell']!=master or data['gds_hash']!='sha256:'+digest
            or data['source_netlist_hash']!='sha256:'+source_hash or lvs['reference_sha256']!=source_hash
            or drc['gds_sha256']!=digest or lvs['gds_sha256']!=digest or set(data['checks'])!={'drc','lvs'}):
        raise ValueError('Independent PV result does not match the native buffer and schematic')
    markers = Counter()
    decks = drc['decks']
    if sorted(d['id'] for d in decks)!=['sky130A_feol','sky130A_mr']:
        raise ValueError('Expected both Sky130 rule decks')
    for deck in decks:
        report = out/'run/sky130_drc'/(deck['id']+'.lyrdb')
        checked(dict(path=str(report),sha256=deck['report_sha256']))
        items = ElementTree.parse(report).findall('./items/item')
        if len(items)!=deck['marker_count']:
            raise ValueError('Marker count differs from rule report')
        markers.update(item.findtext('category').strip("'") for item in items)
    if sum(markers.values())!=drc['marker_count']:
        raise ValueError('Total marker count differs from the reports')
    named = lvs['named_ports']
    bindings = lvs['pin_bindings']
    matched = sorted((name,name,'Match') for name in ports)
    passed = (returncode==0 and data['pass'] is True and drc['pass'] is True and not markers
              and all(deck['status']=='PASS' and deck['marker_count']==0 for deck in decks)
              and lvs['pass'] is True and bindings['pass'] is True and not bindings['mismatches']
              and sorted(map(tuple,bindings['pairs']))==matched and named['pass'] is True
              and set(named['expected'])==ports and not any(named[k] for k in ('missing','extra','disconnected')))
    receipt = out/'physical.json'
    save(receipt,dict(route=ref(path),gds=ref(gds),source=ref(source),reference=ref(reference),
                      command=ref(out/'command.json'),summary=ref(summary),log=ref(out/'run.log'),
                      physicalPass=passed,returnCode=returncode,markersByRule=dict(markers),lvsPass=lvs['pass']))
    print(f'Cell physical verification: {receipt} physicalPass={passed} markers={dict(markers)}',flush=True)
    return 0 if passed else 3


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('route_execution',type=Path)
    raise SystemExit(check_route(parser.parse_args().route_execution.resolve()))

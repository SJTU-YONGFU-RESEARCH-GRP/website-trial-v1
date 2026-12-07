"""Screen guide-layer reservations for a sampled M02 placement before detailed routing."""
import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            sha.update(chunk)
    return sha.hexdigest()


def screen(source, reductions):
    source = source.resolve(strict=True)
    placement = json.loads((source/'placement.json').read_text())
    router, = [item for item in placement['recipe']['tools'] if Path(item['path']).name=='openroad']
    binary = Path(router['path'])
    if digest(binary) != router['sha256']:
        raise ValueError('OpenROAD differs from the placement recipe')
    db = source/'pin-access.odb'
    baseline = source/'route.guide'
    request = dict(databaseSha256=digest(db), baselineGuideSha256=digest(baseline), router=router)
    groups = defaultdict(list)
    trials = []
    with TemporaryDirectory(prefix='m02-guide-screen-') as folder:
        case = Path(folder)
        for layer, reduction in [('met3', Decimal(0)), *dict.fromkeys(reductions)]:
            guide = case/'route.guide'
            guide.unlink(missing_ok=True)
            tcl = case/'screen.tcl'
            tcl.write_text(f'read_db {{{db}}}\nset_thread_count 1\nset_routing_layers -signal met1-met5\n'
                           f'set_global_routing_layer_adjustment {layer} {reduction}\n'
                           f'global_route -allow_congestion -verbose -guide_file {{{guide}}}\nexit\n')
            run = subprocess.run([binary,'-no_init','-exit',tcl], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, timeout=30)
            if run.returncode:
                raise RuntimeError(run.stdout[-3000:])
            total, = re.findall(r'^Total\s+(\d+)\s+(\d+)\s+[\d.]+%\s+\d+ /\s*\d+ /\s*(\d+)',run.stdout,re.M)
            length, = re.findall(r'Total wirelength: (\d+) um',run.stdout)
            sha = digest(guide)
            if not trials and sha != request['baselineGuideSha256']:
                raise ValueError('Replay differs from the original native guide')
            groups[sha].append(len(trials))
            trials.append(dict(layer=layer,reduction=str(reduction),resource=int(total[0]),demand=int(total[1]),
                               overflow=int(total[2]),wirelengthUm=int(length),guideSha256=sha))
    return dict(inputs=request,trials=trials,identicalGuideGroups=list(groups.values()))


def reservation(arg):
    match = re.fullmatch(r'(met[1-5])=(0?\.\d+)', arg)
    if not match or not 0 < Decimal(match[2]) < 1:
        raise argparse.ArgumentTypeError('Use a layer and fractional reduction such as met3=0.15')
    return match[1],Decimal(match[2])


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('placement_dir',type=Path)
    cli.add_argument('reservations',type=reservation,nargs='+')
    args=cli.parse_args()
    print(json.dumps(screen(args.placement_dir,args.reservations),indent=2))

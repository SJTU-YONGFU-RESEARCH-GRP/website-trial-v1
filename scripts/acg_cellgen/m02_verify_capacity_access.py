"""Compare pin access before and after SKY130HD routing-capacity changes."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from m02_finish_replayed_pair import checked, read, ref, save


def verify(evidence, platform, output):
    source = read(evidence)
    binary, original, writer, tech, cells, design = map(checked, source['inputs'])
    driver = Path(__file__).with_suffix('.tcl').resolve()
    capacity = driver.with_name('m02_full_routing_capacity.tcl')
    if writer != original.with_name('m02_save_pin_access.tcl'):
        raise ValueError('Wrong pin-access writer')
    env = dict(os.environ, M02_TECH=str(tech), M02_CELLS=str(cells), M02_DEF=str(design),
               M02_FASTROUTE=str(platform), M02_CAPACITY=str(capacity), M02_RESTART_PROBE=str(original),
               MIN_ROUTING_LAYER='met1', MAX_ROUTING_LAYER='met5', MIN_CLK_ROUTING_LAYER='met3')
    output.mkdir(parents=True, exist_ok=True)
    runs = {}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, mode, policy in [('default', 'continuous', 'default'), ('full', 'continuous', 'full'),
                                   ('resumed', 'restored', 'full')]:
            folder = root/name
            folder.mkdir()
            database = root/('default' if mode=='restored' else name)/'access.odb'
            log = output/(name+'.log')
            with log.open('w') as stream:
                subprocess.run([binary, '-threads', '4', '-exit', driver], timeout=60, check=True,
                               env=dict(env,M02_OUT=str(folder), M02_PIN_ACCESS_OUTPUT=str(database),
                                        M02_MODE=mode, M02_POLICY=policy), stdout=stream, stderr=subprocess.STDOUT)
            if log.read_text().splitlines().count('M02_CAPACITY_APPLIED '+policy) != 1:
                raise ValueError('Missing capacity policy readback')
            if mode=='continuous' and database.stat().st_size==0:
                raise ValueError('Empty database')
            artifacts = {ext:ref(folder/(mode+'.'+ext))['sha256'] for ext in ('points','def','guide','drc')}
            if (folder/(mode+'.drc')).stat().st_size or not (folder/(mode+'.points')).stat().st_size:
                raise ValueError('Missing access points or nonzero DRC')
            runs[name] = dict(mode=mode, policy=policy, log=ref(log), artifacts=artifacts,
                              databaseSha256=ref(database)['sha256'],
                              preRouteSha256=ref(folder/'pre-route.odb')['sha256'])
    if runs['default']['preRouteSha256'] == runs['full']['preRouteSha256']:
        raise ValueError('Control did not distinguish the two capacity settings')
    if runs['resumed']['preRouteSha256'] != runs['full']['preRouteSha256']:
        raise ValueError('Restored database differs from fresh full-capacity state before routing')
    if runs['full']['artifacts'] != runs['resumed']['artifacts']:
        raise ValueError('Reusing default access differs from fresh full-capacity routing')
    if runs['default']['artifacts']['points'] != runs['full']['artifacts']['points']:
        raise ValueError('Capacity policy changed pin-access inventory')
    save(output/'comparison.json', dict(inputs=ref(evidence),platform=ref(platform),driver=ref(driver),
         capacity=ref(capacity), threads=4, runs=runs))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('evidence','platform','output'):
        parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    verify(args.evidence.resolve(), args.platform.resolve(), args.output.resolve())

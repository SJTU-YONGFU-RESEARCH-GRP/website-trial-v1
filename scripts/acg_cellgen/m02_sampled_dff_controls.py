"""Replay a sampled DFF with data feedthrough and reversed asynchronous polarity."""
import argparse
import fcntl
import math
import os
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from m02_buffer_placement import checked, load, read, ref, save
from m02_interdigit_dff_source import verify
from m02_7t_latch_measure_v1 import waveform


def acquire(campaign, point, function, *, positive=None):
    if positive is None:
        positive = verify(campaign, point, function)
    record = read(positive)
    schematic = load(record['inputs']['schematic'])
    pin = {'DFF_SET': 'SN', 'DFF_RESET': 'RN'}[function]
    simulator = checked(record['inputs']['simulator'])
    startup = checked(record['inputs']['startup'])
    template = checked(record['deck']).read_text()
    instance = ' '.join(['Xdut', *schematic['ports'], schematic['master']])
    if template.splitlines().count(instance) != 1 or pin not in schematic['ports']:
        raise ValueError('Unexpected sampled device or asynchronous pin')
    inverted = ['fault_control' if p == pin else p for p in schematic['ports']]
    cases = {
        'data-feedthrough': 'Efeed Q 0 D 0 1',
        'reversed-control': '\n'.join([f'Bfault fault_control 0 V=1.8-v({pin})',
                                        ' '.join(['Xdut', *inverted, schematic['master']])]),
    }
    folder = positive.parent/'negative-controls'
    folder.mkdir(exist_ok=True)
    saved = folder/'receipt.json'
    with (folder/'simulation.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        prior = read(saved) if saved.exists() else None
        result = dict(point=point, function=function, schematicFunction=ref(positive), cases={})
        for name, replacement in cases.items():
            deck = template.replace(instance+'\n', replacement+'\n')
            if prior:
                archived = prior['cases'][name]
                trace = checked(archived['trace'])
                source = checked(archived['deck'])
                if source.read_text() != deck:
                    raise ValueError('Stored fault stimulus differs')
                log = checked(archived['log'])
            else:
                work = Path(mkdtemp(prefix=name+'-', dir=folder))
                source = work/'test.cir'
                source.write_text(deck)
                (work/'spinit').write_bytes(startup.read_bytes())
                log = work/'simulation.log'
                with log.open('w') as stream:
                    subprocess.run([simulator, '-b', source.name], cwd=work, check=True, timeout=120,
                                   env=dict(os.environ, HOME=str(work), SPICE_SCRIPTS=str(work), OMP_NUM_THREADS='1'),
                                   stdout=stream, stderr=subprocess.STDOUT)
                trace = work/'trace.dat'
            with trace.open() as stream:
                if stream.readline().split() != ['time','v(Q)','v(D)','v(CLK)',f'v({pin})']:
                    raise ValueError('Wrong control trace columns')
            rows = waveform(trace)
            if rows[-1][0] < 74.99e-9 or any(not all(map(math.isfinite,row)) or
                    (i and row[0] <= rows[i-1][0]) for i,row in enumerate(rows)):
                raise ValueError('Incomplete control trace')
            failures = []
            for sample in record['samples']:
                ns = sample['timeNs']
                t,q,*inputs = min(rows,key=lambda row:abs(row[0]-ns*1e-9))
                if abs(t-ns*1e-9) > 20.1e-12 or any(abs(v-sample[k])>0.05 for v,k in
                                                       zip(inputs,('data','clock','control'))):
                    raise ValueError('Control trial applied different external signals')
                if (q < 1.26 if sample['expectedQ'] else q > 0.54):
                    failures.append(dict(timeNs=ns, expectedQ=sample['expectedQ'], observedQ=q))
            required = 18 if name == 'data-feedthrough' else 13
            if not any(r['timeNs']==required for r in failures):
                raise ValueError(f'{name} escaped its directed check at {required} ns')
            result['cases'][name] = dict(deck=ref(source),trace=ref(trace),log=ref(log),failures=failures)
        if prior and prior != result:
            raise ValueError('Stored DFF controls differ from waveform replay')
        if not prior:
            save(saved,result)
    return saved


def bind_post_layout(campaign, point, function, folder, *, positive=None):
    """Bind the approved extracted waveform and schematic controls to the same cell."""
    controls = acquire(campaign, point, function, positive=positive)
    source = load(read(controls)['schematicFunction'])
    schematic = load(source['inputs']['schematic'])
    measured = read(folder/'functional.json')
    extraction = load(measured['inputs']['extraction'])
    if (measured['inputs']['extraction'] != ref(folder/'extracted-dff.json') or
            extraction['point'] != point or extraction['master'] != schematic['master'] or
            extraction['model'] != schematic['model'] or extraction['modelManifest'] != schematic['modelManifest'] or
            load(extraction['physical'])['source']['sha256'] != schematic['reference']['sha256']):
        raise ValueError('DFF control schematic differs from post-layout measurement')
    expected = [(s['timeNs'], s['expectedQ']) for s in source['samples']]
    if len(expected) != 13 or [(s['timeNs'],s['expectedQ']) for s in measured['samples']] != expected:
        raise ValueError('Post-layout samples differ from directed control windows')
    result = dict(schemaVersion='acg.m02-dff-fallback-functional.v1', status='PASS', cell=extraction['master'],
                  positiveCasesPass=True, negativeControlsCaught=True, postLayout=ref(folder/'functional.json'),
                  schematicControls=ref(controls), functional=dict(positive=dict(samples=[
                      dict(s, **{'pass':True}) for s in measured['samples']])))
    path = folder/'producer-functional.json'
    if path.exists() and read(path) != result:
        raise ValueError('Stored producer evidence differs from DFF controls and post-layout waveform')
    save(path,result)
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('function',choices=('DFF_RESET','DFF_SET'))
    args = parser.parse_args()
    print(acquire(args.campaign.resolve(),args.point,args.function))

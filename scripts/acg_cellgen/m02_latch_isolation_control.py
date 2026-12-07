"""Replay a latch isolation challenge with the extracted physical gate permanently open."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from m02_7t_latch_assembly_v1 import check_refs
from m02_7t_latch_constraint import KITS, ROOT
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save


def classifier():
    kit, digest = KITS['pulse_G_high']
    manifest = ROOT/kit/'input-manifest.json'
    check_refs({manifest:digest})
    check_refs(read(manifest)['files'])
    sys.path.insert(0, str(manifest.parent))
    from high_protocol import classify
    return classify


def waveform_record(wave,plan,width):
    classify = classifier()
    with wave.open() as handle:
        if handle.readline().split()[:4] != ['time','v(sd_d)','v(sd_g)','v(sd_q)']:
            raise ValueError('Unexpected waveform columns')
        t,d,g,q = zip(*(list(map(float,line.split()[:4])) for line in handle if line.strip()))
    check = classify(t,d,g,q,vss=0,vdd=1.8,before=plan['plan']['beforeInterval'],
                     after=plan['plan']['afterInterval'],gap=plan['meta']['windowPolicy']['maximumSampleGapSeconds'],
                     requested_width=width)
    start,end = check['gateCrossings20_50_80'][2]
    return dict(verdict=check['status'],wave=ref(wave),opaqueEndSeconds=end,
        peakOpaqueV=max(v for time,v in zip(t,q) if start <= time <= end),
        firstOutput20Seconds=next(time for time,v in zip(t,q) if time>=start and v>=0.36))


def verify_control(binding):
    result = read(checked(binding))
    control_ref = result.get('transparentControl')
    if not control_ref:
        raise ValueError('Missing transparent-gate negative control')
    nominal = {k:v for k,v in result.items() if k!='transparentControl'}
    if not replay_control(nominal, control_ref):
        raise ValueError('Transparent control was inconclusive')
    return control_ref


def replay_control(nominal, control_ref):
    receipt = checked(control_ref)
    control = read(receipt)
    expected_files = ((control['source'], 'nominal-predicate.json'),
                      (control['controlDeck'], 'bench.cir'),
                      (control['measurements']['alwaysTransparent']['wave'], 'waveform.dat'))
    for binding, name in expected_files:
        if Path(binding['path']).resolve() != (receipt.parent/name).resolve():
            raise ValueError('Control artifact belongs to a different acquisition')
    if nominal != read(checked(control['source'])) or control['widthSeconds'] != nominal['widthSeconds']:
        raise ValueError('Isolation control used a different acquisition')
    trial = next(t for t in nominal['trials'] if t['path']=='direct')
    measurement = read(checked(trial['measurement']))
    if measurement['deck'] != control['originalDeck'] or measurement['deck'] != control['nominalDeck']:
        raise ValueError('Isolation control used a different nominal deck')
    deck = checked(measurement['deck']).read_text()
    target, = [line for line in deck.splitlines() if line.startswith('Xcell ')]
    if target.split().count('sd_g')!=1 or checked(control['controlDeck']).read_text()!=deck.replace(target,target.replace('sd_g','sd_vss')):
        raise ValueError('Fault stimulus differs from nominal circuit beyond the gate tie')
    plan = read(Path(measurement['deck']['path']).parent/'plan.json')
    for name in ('nominal','alwaysTransparent'):
        entry = control['measurements'][name]
        if name=='nominal' and entry['wave']!=measurement['waveform']:
            raise ValueError('Unbound nominal waveform')
        actual = waveform_record(checked(entry['wave']),plan,nominal['widthSeconds'])
        if actual != entry or (name == 'nominal' and actual['verdict'] != 'PASS'):
            raise ValueError('Saved waveform verdict differs from the nominal or control acquisition')
    distinguishes = control['measurements']['alwaysTransparent']['verdict'] == 'FAIL'
    if control['distinguishesTransparentFault'] is not distinguishes:
        raise ValueError('Transparent fault classification differs from its waveform')
    return distinguishes


def resume_control(source, predicate):
    nominal = read(predicate)
    primary = source/'transparent-control'
    for folder in (primary, *sorted(source.glob('control-continuation-*/transparent-control'))):
        if (folder/'result.json').is_file():
            binding = ref(folder/'result.json')
            return binding, replay_control(nominal, binding)
    folder = primary
    if primary.exists():
        folder = Path(tempfile.mkdtemp(prefix='control-continuation-',dir=source))/'transparent-control'
    control(source, folder, predicate=predicate)
    binding = ref(folder/'result.json')
    return binding, replay_control(nominal, binding)


def control(source, output, width=None, predicate=None):
    result = read(predicate or source/'result.json')
    trial = next(t for t in result['trials'] if t['path']=='direct')
    req = read(checked(result['request']))
    original = checked(trial['measurement']).parent
    simulator = checked(req['bindings']['simulator'])
    for item in [req['extractedNetlist'], *req['models']['files']]:
        checked(item)
    plan = read(original/'plan.json')
    measurement = read(checked(trial['measurement']))
    deck = checked(measurement['deck'])
    checked(measurement['waveform'])
    body = deck.read_text()
    target, = [line for line in body.splitlines() if line.startswith('Xcell ')]
    if target.split().count('sd_g') != 1 or target.split()[-1] != req['circuit']['subckt'] or 'VIN_G sd_g sd_vss PWL(0 0 ' not in body:
        raise ValueError('Unsupported direct fixture')
    output.mkdir(parents=True,exist_ok=False)
    nominal = original
    baseline = trial['coordinateSeconds']
    if width is None:
        width = baseline
    else:
        low,high = req['simulation']['constraintRangesSeconds']['pulse_G_high']
        if not low <= width <= high:
            raise ValueError('Requested challenge outside frozen range')
        gate, = [line for line in body.splitlines() if line.startswith('VIN_G ')]
        prefix, points = gate.split('PWL(')
        values = list(map(float,points.rstrip(')').split()))
        if values[1::2] != [0,0,1.8,1.8,0,0]:
            raise ValueError('Unexpected gate pulse')
        half = (width - baseline)/2
        for i in (2,4):
            values[i] -= half
        for i in (6,8):
            values[i] += half
        body = body.replace(gate,prefix+'PWL('+' '.join(format(x,'.17g') for x in values)+')')
        nominal = output/'nominal'
        nominal.mkdir()
    records = {}
    for name, folder in [('nominal',nominal),('alwaysTransparent',output)]:
        if folder != original:
            (folder/'spinit').write_bytes(checked(req['ngspiceStartup']).read_bytes())
            rendered = body if name=='nominal' else body.replace(target,target.replace('sd_g','sd_vss'))
            (folder/'bench.cir').write_text(rendered)
            with (folder/'ngspice.log').open('w') as log:
                subprocess.run([str(simulator),'-b',str(folder/'bench.cir')],cwd=folder,check=True,timeout=180,
                    env=dict(PATH=os.defpath, HOME=str(folder), SPICE_SCRIPTS=str(folder),OMP_NUM_THREADS='1',
                             OPENBLAS_NUM_THREADS='1', NGSPICE_MEAS_PRECISION='17'),stdout=log,stderr=subprocess.STDOUT)
        wave = folder/'waveform.dat'
        records[name] = waveform_record(wave,plan,width)
    if records['nominal']['verdict'] != 'PASS':
        raise ValueError('Nominal replay inconsistent')
    save(output/'nominal-predicate.json',result)
    save(output/'result.json',dict(source=ref(output/'nominal-predicate.json'), originalDeck=ref(deck),
        widthSeconds=width,nominalDeck=ref(nominal/'bench.cir'),controlDeck=ref(output/'bench.cir'),measurements=records,
        distinguishesTransparentFault=records['alwaysTransparent']['verdict']=='FAIL'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--width',type=float)
    args=parser.parse_args()
    control(args.source.resolve(),args.output.resolve(),args.width)

"""Evaluate the same nearest-track placement rule on both sampled Ibex CTS checkpoints."""
from pathlib import Path
import os
import re
import subprocess
import tempfile

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_finish_replayed_pair import check_placed_rails, routing_progress


def run_tcl(binary, script, database, log, **environment):
    with log.open('x') as stream:
        subprocess.run([binary, '-no_init', '-threads', '1', '-exit', script], check=True,
                       timeout=120, stdout=stream, stderr=subprocess.STDOUT,
                       env=dict(os.environ, M02_CTS=str(database), **environment))
    return log.read_text().splitlines()


def classes(binary, database, work, name):
    script = Path(__file__).with_name('m02_pin_access_classes.tcl')
    log = work/(name+'-classes.log')
    rows = {}
    for line in run_tcl(binary, script, database, log):
        if line.startswith('M02_PA_CLASS '):
            _, master, count, patterns, x, y, orientations = line.split()
            if master in rows:
                raise ValueError('Duplicate master in class readback')
            rows[master] = dict(instances=int(count),patterns=int(patterns),x=int(x),y=int(y),
                                orientations=int(orientations))
    if not rows:
        raise ValueError('No instance classes in saved database')
    return dict(byMaster=rows, total=sum(r['patterns'] for r in rows.values()),log=ref(log),script=ref(script))


def verify_supplies(directory, database, side, executable, instances):
    proof = check_placed_rails(directory, database, side, executable, os.environ)
    measurement = proof['measurement']
    if (measurement['checkedPins'] != 2 * instances or measurement['failures']
            or sum(measurement['verifiedByOrientation'].values()) != measurement['checkedPins']):
        raise ValueError('Aligned placement supply coverage differs from instance inventory')
    return ref(directory/'placed-rail-contacts.json')


def replay_pair_inputs(comparison, manifest):
    """Rebuild the aligned databases from the selected placement before accepting a final pair."""
    pair, snapshot = read(manifest), read(comparison)
    if (comparison.parent.parent != manifest.parent or manifest.name != 'paired-placement.json'
            or snapshot['placement'] != ref(manifest) or snapshot['point'] != pair['point']
            or snapshot['seed'] != pair['seed'] or set(snapshot['branches']) != {'official','research'}):
        raise ValueError('Alignment does not belong to the selected sampled pair')
    script = Path(__file__).resolve().with_name('m02_probe_track_alignment.tcl')
    verified = {}
    with tempfile.TemporaryDirectory(prefix='m02-replay-alignment-') as tmp:
        for side in ('official','research'):
            branch = snapshot['branches'][side]
            placed = checked(pair['branches'][side])
            stage = checked(branch['cts'])
            record = read(stage)
            if (placed.parent.parent != manifest.parent/side or placed.name != 'placed.json'
                    or stage != placed.with_name('cts.json') or record['placement'] != ref(placed)
                    or branch['database'] != record['output'] or branch['alignmentScript'] != ref(script)):
                raise ValueError('Alignment refers to another placement, clock tree, or rule')
            binary, = [Path(arg.split('=',1)[1]) for arg in record['command'] if arg.startswith('OPENROAD_EXE=')]
            aligned = checked(branch['alignedDatabase'])
            if ref(binary) != branch['executable'] or aligned != comparison.parent/side/'aligned.odb':
                raise ValueError('Alignment executable or output differs from the selected branch')
            output = Path(tmp)/(side+'.odb')
            run_tcl(binary,script,checked(record['output']),output.with_suffix('.log'),M02_PROBE_OUTPUT=str(output))
            digest = ref(output)['sha256']
            if digest != branch['alignedDatabase']['sha256']:
                raise ValueError('Rebuilt alignment differs from routed geometry')
            verified[side] = digest
    return verified


def measure(manifest, directory):
    pair = read(manifest)
    work = Path(tempfile.mkdtemp(prefix='paired-alignment-', dir=directory))
    report = dict(point=pair['point'],seed=pair['seed'],placement=ref(manifest),branches={})
    for side in ('official','research'):
        placed = checked(pair['branches'][side])
        if placed.name!='placed.json' or placed.parent.parent!=manifest.parent/side:
            raise ValueError('Placement belongs to another branch')
        cts = placed.parent/'cts.json'
        stage = read(cts)
        database = checked(stage['output'])
        if stage['placement']!=ref(placed) or database!=checked(read(placed)['database']).with_name('4_cts.odb'):
            raise ValueError('CTS database differs from paired placement')
        binary, = [arg.split('=',1)[1] for arg in stage['command'] if arg.startswith('OPENROAD_EXE=')]
        native = placed.parent/'grt-1.log'
        target = work/side
        target.mkdir()
        original = classes(binary, database, target, 'original')
        if native.is_file():
            progress = routing_progress(native)
            if 'uniqueInstances' in progress:
                if original['total']!=progress['uniqueInstances']:
                    raise ValueError('Original grouping differs from native router')
                original['nativeCount']=progress['uniqueInstances']
                original['nativePrefixSha256']=progress['prefixSha256']
                original['nativeBytesRead']=progress['bytesRead']
                original['nativeLog']=str(native)
        script = Path(__file__).with_name('m02_probe_track_alignment.tcl')
        output = target/'aligned.odb'
        log = target/'align.log'
        lines = run_tcl(binary,script,database,log,M02_PROBE_OUTPUT=str(output))
        match, = [m for line in lines if (m:=re.fullmatch(
            r'M02_ALIGNMENT instances=(\d+) total=(\d+) p95=(\d+) max=(\d+) dbuPerMicron=(\d+)',line))]
        count,total,p95,maximum,scale = map(int,match.groups())
        aligned = classes(binary,output,target,'aligned')
        def population(result):
            return {name:row['instances'] for name,row in result['byMaster'].items()}
        if population(original)!=population(aligned) or count!=sum(population(original).values()) or not scale:
            raise ValueError('Aligned database instance inventory differs')
        if ref(database)!=stage['output']:
            raise ValueError('Sampled input changed during alignment')
        report['branches'][side]=dict(cts=ref(cts),database=stage['output'],executable=ref(Path(binary)),
            alignmentScript=ref(script),alignmentLog=ref(log),alignedDatabase=ref(output),original=original,
            supplyContacts=verify_supplies(target,output,side,binary,count),
            aligned=aligned,instances=count,meanShiftUm=total/count/scale,p95ShiftUm=p95/scale,maxShiftUm=maximum/scale)
    if report['branches']['research']['executable']!=report['branches']['official']['executable']:
        raise ValueError('Paired alignment used different executables')
    receipt = work/'comparison.json'
    save(receipt,report)
    return ref(receipt)

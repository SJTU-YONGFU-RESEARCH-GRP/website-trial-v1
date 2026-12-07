"""Export and compare a latch's two measured paths at the recorded single operating point."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile

from m02_check_selected_latch import manifest_output
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_verify_latch_publication import check
from sequential_bridge_contract import expected_metrics
from sequential_latch_capacitance_v1 import difference
from sequential_latch_promotion_v1 import assemble
from sequential_liberty_v1 import serialize


def export(publication, out):
    request_path = publication/'request.json'
    published = check(publication/'workflow', publication/'producer')
    if published != read(publication/'published-check.json') or published['request'] != ref(request_path)['sha256']:
        raise ValueError('Stored latch publication differs')
    compare_paths(request_path, published['liberty'], out, {'publication':ref(publication/'published-check.json')})


def export_selected(context_file, out, expected_publication=None):
    from m02_archive_library_views import tokens
    from measured_characterization_v1 import check_library_context
    from support_role_resolver import lib_groups

    context = read(context_file)
    request_path = checked(context['request'])
    manifest = load(context['measuredManifest'])
    report = load(context['characterization'])
    selected = checked(context['selectedLiberty'])
    master = context['master']
    if (report['manifest']['sha256'] != context['measuredManifest']['sha256'] or
            report['request']['sha256'] != ref(request_path)['sha256'] or
            manifest['inputRequest']['sha256'] != ref(request_path)['sha256'] or
            manifest['cellName'] != master or
            load(context['plan'])['branches']['treatment']['liberty'] != context['selectedLiberty']):
        raise ValueError('Selected latch workflow evidence differs')
    if expected_publication:
        published = check(expected_publication/'workflow', expected_publication/'producer')
        if (published != read(expected_publication/'published-check.json') or
                published['request'] != ref(request_path)['sha256'] or
                published['liberty'] != manifest['outputs']['liberty']['sha256']):
            raise ValueError('Candidate uses a different latch publication')
    stored_liberty = manifest_output(context['measuredManifest'], 'liberty')
    if ref(stored_liberty)['sha256'] != manifest['outputs']['liberty']['sha256']:
        raise ValueError('Stored single-cell Liberty differs from manifest')
    source = stored_liberty.read_text()
    candidate = selected.read_text()
    check_library_context(candidate,source)
    if tokens(lib_groups(candidate,'cell')[master]) != tokens(lib_groups(source,'cell')[master]):
        raise ValueError('Selected latch differs from the measured library')
    origin = dict(selection=ref(context_file),selectedLiberty=context['selectedLiberty'],
                  workflow=context['workflow'],master=master)
    if expected_publication:
        origin['expectedPublication'] = ref(expected_publication/'published-check.json')
    compare_paths(request_path,manifest['outputs']['liberty']['sha256'],out,origin)


def compare_paths(request_path, expected_liberty_hash, out, origin):
    request = read(request_path)
    # Revalidate both paths before reading individual metrics from their evidence.
    replay = assemble(request)
    if hashlib.sha256(replay['liberty'].encode()).hexdigest() != expected_liberty_hash:
        raise ValueError('Measured replay differs from the stored cell')
    contract = request['contract']
    expected = expected_metrics(contract, 'full')
    cap = load(request['capacitanceResult'])
    charge = load(request['capacitanceRequest'])
    timing = load(load(request['timing'])['comparison'])
    paths = {name:{} for name in ('direct','independent')}
    differences = {}
    measured_pulse = 'measuredHighPulse' in request
    for key, meta in expected.items():
        kind, identity = meta['category'], meta['identity']
        for name, records in paths.items():
            if kind == 'timing':
                value = timing[identity]['fine'][name]
            elif kind == 'capacitance':
                value = max(row[name]['metric']['value'] for row in cap['provenance'][key])
            elif kind == 'eventEnergy':
                value = load(charge['pairedEvents'][key][name]['measurement'])['signedDiagnosticInternalEnergyJoules']
            elif kind == 'leakage':
                state = ''.join(pin+str(meta['state'][pin]) for pin in 'GDQ')
                value = load(request['leakage'][state][name])['metrics']['windows'][-1]['supplyPowerW']
            elif kind == 'constraint' and identity == 'pulse_G_high':
                # Explicitly scoped placeholder shared by the diagnostic Liberty views.
                value = (replay['provenance'][key]['passingSeconds'][name] if measured_pulse
                         else load(request['testedHighPulse'])['widthSeconds'])
            elif kind == 'constraint':
                result = load(request['constraints'][identity])
                value = (result['bracket']['passedSeconds'][name] if 'bracket' in result
                         else result[name+'Bracket']['passedSeconds'])
            else:
                raise ValueError('Unexpected metric: '+kind)
            records[key] = dict(value=value, unit=replay['records'][key]['unit'])
        if measured_pulse or identity != 'pulse_G_high':
            differences[key] = difference(*(records[key]['value'] for records in paths.values()))
    if len(differences) != (44 if measured_pulse else 43) or max(differences.values()) > .05:
        raise ValueError('Measured latch paths disagree or are incomplete')
    out.mkdir(parents=True, exist_ok=True)
    views = {}
    with tempfile.TemporaryDirectory(dir=out) as directory:
        tmp = Path(directory)
        for name, records in paths.items():
            energy = {k:v for k,v in records.items() if expected[k]['category']=='eventEnergy'}
            lib = tmp/(name+'.lib')
            title = ('/* Diagnostic only: measured high-pulse boundary. */' if measured_pulse else
                     '/* Diagnostic only: high pulse is a tested operating width. */')
            lib.write_text(title+'\n'+
                           serialize(contract, records, energy, cell_name=request['cellName'], area_um2=request['areaUm2'],
                                     energy_policy='diagnostic-v2-edge-partition-unverified',
                                     power_state_reference=charge.get('powerStateReference','internal-state')))
            script = tmp/'read.tcl'
            script.write_text('read_liberty {'+str(lib)+'}\nif {[llength [get_lib_cells */'+request['cellName']+']] != 1} {exit 1}\nexit 0\n')
            run = subprocess.run(['sta','-no_init','-exit',str(script)],capture_output=True,text=True,timeout=30)
            if run.returncode or 'Error:' in run.stdout+run.stderr:
                raise ValueError('OpenSTA rejected '+name+' Liberty: '+run.stdout+run.stderr)
        for name in paths:
            target = out/(name+'.lib')
            (tmp/target.name).replace(target)
            views[name] = ref(target)
    save(out/'comparison.json',dict(**origin,request=ref(request_path),
         views=views,pathRecords=paths,relativeDifferences=differences,unmeasuredLimits=[] if measured_pulse else ['pulse_G_high'],eligibleForFlow=False,
         **(dict(measuredHighPulse=request['measuredHighPulse']) if measured_pulse else {})))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path,help='Publication directory or selected-latch.json')
    parser.add_argument('--selected',action='store_true')
    parser.add_argument('--expected-publication',type=Path)
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    if args.selected:
        export_selected(args.source.resolve(), args.out.resolve(), args.expected_publication)
    elif args.expected_publication:
        parser.error('--expected-publication requires --selected')
    else:
        export(args.source.resolve(), args.out.resolve())

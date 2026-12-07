"""Publish waveform-verified leakage for the same DFF used by a selected timing release."""
import argparse
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import read, ref, save, load
from m02_ibex_finish_from_floorplan import checked
from m02_dff_quiet_leakage import bench, observed, quiet_states, state_id
from m02_verify_dff_quiet_leakage import integrated_power
from m02_dff_quiet_leakage_view import probe
from m02_read_selected_dff_leakage import selected_tables
from m02_selected_dff_quiet_views import render
from m02_dff_assertion_producer import produce as produce_assertion
from m02_dff_pulse_producer import produce as produce_pulse


def measurements(base, binding):
    proof = load(binding)
    progress = load(proof['progress'])
    inputs = load(progress['inputs'])
    source = load(inputs['request'])
    timing = {'extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence'}
    require(source == {k:v for k,v in base.items() if k not in timing}
            and inputs['physical'] == base['extractedNetlist'], 'Leakage source differs from selected timing cell')
    states = {state_id(s):s for s in quiet_states('rising_'+base['asyncControl']['kind']+'_dff',0)}
    require(len(states)==12 and states.keys()==proof['states'].keys()
            and proof['states']==progress['states'] and not progress['errors'] and not progress['pending'],
            'Incomplete leakage measurement')
    rows = {}
    for key, state in states.items():
        row = proof['states'][key]
        require(row['state']==state, 'Different state assignment')
        for side, field in [('direct','watts'), ('alternate','alternateWatts')]:
            capture = load(row[side])
            obs = capture['observation']
            deck = checked(obs['deck'])
            require(deck.read_text()==bench(source,state,side=='alternate')
                    and observed(source,state,deck.parent)==obs, 'Different quiet-state stimulus or waveform')
            watts = integrated_power(checked(obs['wave']),source['conditions']['vddV'])
            require(watts==row[field]==capture['integratedWatts'] and abs(obs['watts']-watts)<=.001*watts,
                    'Quiet-state power differs from integrated current')
        require(abs(row['watts']-row['alternateWatts'])<=.05*max(row['watts'],row['alternateWatts']),
                'Quiet-state preparations disagree')
        rows[key] = state,row['watts']
    return rows


def readback(request, lib, work):
    base = dict(request)
    binding = base.pop('selectedQuietEvidence')
    rows = measurements(base,binding)
    selected_tables(base,lib,{k:w for k,(_,w) in rows.items()})
    work.mkdir(exist_ok=True,parents=True)
    return probe(lib,base,rows,work)


def produce(request, output):
    base = read(request)
    binding = base.pop('selectedQuietEvidence')
    rows = measurements(base,binding)
    output.parent.mkdir(parents=True,exist_ok=True)
    require(not output.exists(),'Destination exists')
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        parent = work/'parent.json'
        stage = work/'stage'
        save(parent,base)
        upstream = produce_assertion if 'extractedAssertionEvidence' in base else produce_pulse
        with contextlib.redirect_stdout(io.StringIO()):
            upstream(parent,stage)
        lib = stage/'candidate.lib'
        lib.write_text(render(base,lib.read_text(),rows))
        selected_tables(base,lib,{k:w for k,(_,w) in rows.items()})
        values = probe(lib,base,rows,work)
        result = read(stage/'result.json')
        manifest = read(stage/'manifest.json')
        result['measurement']['selectedQuiet'] = dict(source=binding,openstaWatts=values)
        result['records'] += len(rows)-4
        manifest['recordCount'] = result['records']
        manifest['measurementSources']['selectedQuietEvidence'] = binding
        result['producer'] = manifest['producer'] = ref(Path(__file__).resolve())
        result['request'] = manifest['inputRequest'] = ref(request)
        result['liberty'] = dict(path=str(output/'candidate.lib'),sha256=sha(lib))
        save(stage/'result.json',result)
        manifest['outputs'] = dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),
                                                                        sha256=sha(stage/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())

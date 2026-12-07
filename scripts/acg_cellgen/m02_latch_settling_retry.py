"""Select the longer leakage protocol only for an observed, unsettled 7T latch."""
import json
from pathlib import Path
import subprocess
import sys

from m02_7t_dff_catalog import load, read, ref
from m02_7t_latch_leakage_crosscheck import STATES
from m02_ibex_finish_from_floorplan import checked
import m02_7t_latch_leakage as short_protocol
from m02_7t_latch_assembly_v1 import check_refs


def settling_rejection(folder):
    measurements = folder/'leakage/measurements'
    if (measurements/'leakage.json').is_file():
        return None
    if not (measurements/'inputs.json').is_file():
        return None
    extracted = read(folder/'extracted-latch.json')
    if extracted['variables']['cell_height_tracks'] != 7:
        return None
    inputs = read(measurements/'inputs.json')
    if (inputs['lock'] != ref(short_protocol.CHECKS/'lock.json')
            or load(inputs['extraction'])['source'] != ref(folder/'extracted-latch.json')
            or load(inputs['function'])['functional'] != ref(folder/'functional.json')
            or inputs['protocol'] != ref(Path(short_protocol.__file__).resolve())):
        raise ValueError('Original leakage acquisition differs from selected latch')
    for state in STATES:
        bits = dict(G=int(state[1]), D=int(state[3]), Q=int(state[5]))
        for step in (80,40):
            name = f'{state}-direct-{step}'
            for case_file in sorted(measurements.glob(name+'-attempt-*/case.json')):
                row = read(case_file)
                if row['status'] != 'INCONCLUSIVE_OR_FAIL':
                    continue
                kit = short_protocol.CHECKS
                check_refs({kit/'lock.json':'54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed'})
                check_refs(read(kit/'lock.json')['files'])
                deck = measurements/(name+'.cir')
                wrapper = measurements/'model.sp'
                expected = short_protocol.bench(wrapper, checked(extracted['netlist']), bits, step,
                                                ' '.join([*extracted['ports'],extracted['master']]))
                expected = expected.replace('.control','.save v(Q) v(GATE_N) v(D) v(VDD) v(VSS) i(VSUP) i(VRET)\n.control')
                request = dict(state=dict(id=state,**bits),path='direct',stepSeconds=step*1e-12,
                               deck=str(deck),sha256=ref(deck)['sha256'])
                if (row['case'] != request or read(measurements/(name+'.json')) != request
                        or deck.read_text() != expected or (case_file.parent/'original.cir').read_text() != expected
                        or wrapper.read_text() != '.lib "'+str(checked(extracted['model']))+'" tt\n'):
                    raise ValueError('Unsettled leakage trial belongs to another circuit')
                trace = case_file.parent/'trace.txt'
                replay = subprocess.check_output([sys.executable,'-c',
                    'import json,sys,acquire,checks; rows,_=acquire.read_trace(sys.argv[1]); '
                    'print(json.dumps(checks.analyze_trace(rows,json.loads(sys.argv[2]),float(sys.argv[3]))))',
                    str(trace),json.dumps(bits),str(step*1e-12)],cwd=kit,text=True)
                metrics = json.loads(replay)
                if metrics != row['metrics'] or metrics['quietCheck'] is not False:
                    raise ValueError('Original leakage rejection does not reproduce')
                windows = metrics['windows']
                for w in windows:
                    if (any((w[k][0]<1.44 if v else w[k][1]>.36) for k,v in bits.items())
                            or any(abs(x-v)>1e-9 for k,v in [('VDD',1.8),('VSS',0)] for x in w[k])):
                        return None
                a,b = [w['supplyPowerW'] for w in windows]
                if max(abs(a),abs(b)) and abs(a-b)/max(abs(a),abs(b))>.05:
                    return dict(case=ref(case_file),trace=ref(trace),inputs=ref(measurements/'inputs.json'),
                                state=state,powerWatts=[a,b])
    return None

def active_measurements(folder):
    root = folder/'leakage'
    decision = root/'settling-rejection.json'
    if not decision.is_file():
        return root/'measurements'
    rejected = settling_rejection(folder)
    if not rejected or read(decision) != rejected:
        raise ValueError('Longer leakage protocol lacks its original settling rejection')
    return root/'measurements-801ns'

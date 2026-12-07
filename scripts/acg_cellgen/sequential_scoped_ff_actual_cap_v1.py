"""Replay and map actual single-coordinate FF capacitances; not model admission."""
import importlib.util,json
from pathlib import Path
from sequential_scoped_ff_finite_energy_v1 import check,PS,PL
from sequential_scoped_ff_liberty_v3 import scoped_expected
BASE=Path('/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1/scoped-serializer-cap-replay-v1/replay-v2.json')
SHA='4846ca3ca9d42baa742081a7e7ec322ce61117400e20d04974bddb4bafaf8e19'
SOURCE=Path(__file__).with_name('sequential_scoped_ff_cap_replay_v1.py')
SOURCE_SHA='b19f1c894f739100619b969775e3e854b15e2e4871536de16440eea316731b28'
def cap_measurements(contract):
 check(BASE,SHA);check(SOURCE,SOURCE_SHA)
 s=importlib.util.spec_from_file_location('_actual_cap_replay',SOURCE);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
 replay=m.replay();frozen=json.loads(BASE.read_text())
 if json.loads(json.dumps(replay))!=frozen:raise ValueError('raw capacitance replay mismatch')
 if frozen['eligibleForFlow'] is not False or frozen['status']!='PAIRED_RAW_CAPACITANCE_REPLAY_DIAGNOSTIC':raise ValueError('wrong scope')
 variant={'rising_set_dff':'set','rising_reset_dff':'reset'}.get(contract['kind'])
 if variant is None or len(contract['conditions'])!=1 or any(contract['conditions'][0][k]!=v for k,v in {'corner':'tt','temperatureC':25,'vddV':1.8,'vssV':0}.items()):raise ValueError('wrong cell or PVT')
 rows=[r for r in frozen['records'] if r['variant']==variant]
 byevent={r['event']:r for r in rows}
 if len(rows)!=16 or len(byevent)!=16:raise ValueError('wrong event inventory')
 out={};capkeys={k:v for k,v in scoped_expected(contract,PS,PL).items() if v['category']=='capacitance'}
 for key,meta in capkeys.items():
  edge='rise' if meta['state'][meta['input']]==0 else 'fall'
  row=byevent.pop(meta['identity']+'_'+edge); d=row['direct'];wave=row['provenance']['directWaveform'];check(Path(wave['path']),wave['sha256'])
  ref={'path':str(BASE),'sha256':SHA}
  out[key]={'signedChargeC':d['signedChargeIntoCellC'],'measuredBeforeVoltageV':d['measuredInputPlateauVolts'][0], 'measuredAfterVoltageV':d['measuredInputPlateauVolts'][1], 'edge':edge,'currentConvention':'positive-into-cell','beforeWindowSeconds':row['plateauWindowsSeconds'][0], 'afterWindowSeconds':row['plateauWindowsSeconds'][1], 'rawReferences':{'waveform':wave,'chargeMeasurement':ref,'beforePlateau':wave,'afterPlateau':wave}}
 if byevent or len(out)!=16:raise ValueError('unmatched cap identities')
 check(BASE,SHA);check(SOURCE,SOURCE_SHA);return out

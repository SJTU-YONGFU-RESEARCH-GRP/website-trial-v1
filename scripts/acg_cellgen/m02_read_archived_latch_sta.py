"""Read archived latch endpoints with placement-estimated parasitics in OpenROAD."""
import argparse
from pathlib import Path
from tempfile import mkdtemp
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import subprocess
from m02_7t_dff_catalog import read,ref
from m02_ibex_finish_from_floorplan import checked,save
from m02_site_latch_inventory import DOMAIN_SHA
parser=argparse.ArgumentParser(description=__doc__)
for key in ('inventory','collector','openroad','set_rc','output'):
 parser.add_argument(key,type=Path)
args=parser.parse_args()
inventory=args.inventory.resolve()
source=checked(dict(path=str(args.collector.resolve()),sha256=DOMAIN_SHA))
spec=importlib.util.spec_from_file_location('domain',source);domain=importlib.util.module_from_spec(spec);spec.loader.exec_module(domain)
args.output.mkdir(parents=True,exist_ok=True)
output=Path(mkdtemp(prefix='archived-latch-sta-',dir=args.output.resolve()))
def scan(item):
 branch,row=item
 odb=checked(row['odb']);lib=checked(row['liberty']);sdc=odb.with_suffix('.sdc')
 rc=args.set_rc.resolve();exe=args.openroad.resolve()
 name,=row['instances'];pins={'D':'D','G':'GATE_N','Q':'Q'};ep=dict(instance=name,master=row['master'],pins=pins,nets={k:row['instances'][name][pin] for k,pin in pins.items()})
 d=output/branch;d.mkdir()
 script=d/'readback.tcl';log=d/'openroad.log'
 refs={k:ref(v) for k,v in dict(odb=odb,lib=lib,sdc=sdc,rc=rc,exe=exe,collector=source).items()}
 body=domain.collector_tcl(ep,d)
 script.write_text('\n'.join(f'{op} {domain.quote(v)}' for op,v in [('read_liberty',lib),('read_db',odb),('read_sdc',sdc),('source',rc)])+'\nestimate_parasitics -placement\n'+body)
 with log.open('w') as stream:
  cp=subprocess.run([exe,'-threads','1','-no_init','-exit',script],stdout=stream,stderr=subprocess.STDOUT,timeout=90)
 if cp.returncode: raise RuntimeError(log.read_text()[-1200:])
 raw,units,pulse=[d/n for n in ('latch-raw.tsv','latch-units.tsv','latch-pulses.rpt')]
 obs=domain.parse(raw.read_text(),units.read_text(),pulse.read_text() if pulse.exists() else '',ep)
 for bind in refs.values():checked(bind)
 result=dict(inputs=refs,script=ref(script),log=ref(log),raw=ref(raw),units=ref(units),pulse=ref(pulse) if pulse.exists() else None,observation=obs,nominalComparison=domain.nominal_coverage(obs))
 save(d/'observation.json',result)
 print(branch,obs['clock'],obs['qLoadFarads'],obs['slewSeconds'],obs['pulse']['status'],flush=True)
 return branch,ref(d/'observation.json')
with ThreadPoolExecutor(max_workers=2) as pool:
 records=dict(pool.map(scan,read(inventory)['branches'].items()))
save(output/'readback.json',dict(inventory=ref(inventory),scope='Archived CTS, placement-estimated parasitics, no activity trace or final routing.',branches=records))
print(output/'readback.json')

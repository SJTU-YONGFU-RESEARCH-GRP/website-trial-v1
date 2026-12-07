"""Verify both placed supply networks and repeat with an independent fault on each net."""
import argparse
import os
from pathlib import Path
import re
import subprocess

from m02_7t_dff_catalog import read, ref, save
from m02_ibex_finish_from_floorplan import checked


def audit(placement, executable, out):
    record=read(placement)
    repaired=record['reconnected']
    if not repaired['railContacts']['passed'] or repaired['railContacts']['checkedPins']!=2*record['instances']:
        raise ValueError('Expected full primary rail coverage on the selected placement')
    db=checked(repaired['checkpoint'])
    script=Path(__file__).with_name('m02_check_placed_power_grid.tcl').resolve()
    out.mkdir()
    runs={}
    for cut in ('','VDD','VSS'):
        case=out/(cut or 'nominal')
        case.mkdir()
        log=case/'openroad.log'
        with log.open('w') as handle:
            subprocess.run([executable,'-threads','1','-no_init','-exit',script],env=dict(os.environ,
                M02_GRID_OUTPUT=str(case),M02_GRID_DB=str(db),M02_GRID_FAULT_NET=cut),
                stdout=handle,stderr=subprocess.STDOUT,check=True,timeout=180)
        text=log.read_text()
        rows=re.findall(r'^M02_GRID_CONNECTED (VDD|VSS) ([01])$',text,re.M)
        if rows!=[(net,str(int(net!=cut))) for net in ('VDD','VSS')]:
            raise ValueError('Unexpected power-grid verdict')
        result=dict(connected={net:value=='1' for net,value in rows},log=ref(log))
        if cut:
            error=case/(cut+'.errors')
            if f'srcs: net:{cut}' not in error.read_text() or 'violation type: Unconnected shape' not in error.read_text():
                raise ValueError('Expected a disconnected shape on the selected supply net')
            count,=re.findall(r'^M02_GRID_REMOVED '+cut+r' ([1-9][0-9]*)$',text,re.M)
            result.update(removedVias=int(count),errorReport=ref(error))
        runs[cut or 'nominal']=result
    checked(repaired['checkpoint'])
    return save(out/'connectivity.json',dict(placement=ref(placement),checkpoint=repaired['checkpoint'],
        openroad=ref(executable),checker=ref(script),runs=runs,instances=record['instances']))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('placement','openroad','out'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(audit(args.placement.resolve(),args.openroad.resolve(),args.out.resolve()))

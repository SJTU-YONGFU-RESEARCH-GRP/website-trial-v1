"""Replay public DRC, device LVS and extracted supply checks for the research 9T antenna."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree
from m02_antenna_views import ref, write


def verify(work,pdk,feol):
    geometry=json.loads((work/'geometry.json').read_text())
    master=geometry['master']
    assert master in ('research_9t_antenna_v3','research_7t_antenna_v1')
    gds=work/'candidate.gds'
    if ref(gds)!=geometry['gds']:
        raise ValueError('Layout differs from geometry receipt')
    decks=[pdk/'libs.tech/klayout/drc/sky130A.lydrc',feol]
    lvs=pdk/'libs.tech/klayout/lvs/sky130.lylvs'
    tool=['klayout','-b']
    for deck in decks:
        report=work/(deck.name+'.xml')
        report.unlink(missing_ok=True)
        with (work/(deck.name+'.log')).open('w') as log:
            subprocess.run(tool+['-r',str(deck),'-rd','input='+str(gds),'-rd','report='+str(report)],
                           cwd=work,stdout=log,stderr=subprocess.STDOUT,timeout=60,check=True)
        items=ElementTree.parse(report).find('items')
        if items is None or len(items):
            raise ValueError('DRC rejected antenna geometry: '+str(report))
    def compare(name,anode,cathode):
        cdl=work/(name+'.cdl')
        cdl.write_text(f'* N+ diffusion junction in grounded substrate\n.SUBCKT {master} DIODE VSS\n'
                       f'D1 {anode} {cathode} sky130_fd_pr__diode_pw2nd_05v5 A=0.4347p P=2.64u\n.ENDS {master}\n')
        args=tool+['-r',str(lvs)]
        options=dict(input=gds,schematic=cdl,report=work/(name+'.lvsdb'),target_netlist=work/(name+'.sp'),
                     thr=1,top_lvl_pins='true',lvs_sub='VSS')
        for key,val in options.items():
            args.extend(['-rd',f'{key}={val}'])
        result=subprocess.run(args,cwd=work,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45,text=True)
        (work/(name+'.log')).write_text(result.stdout)
        return result
    good=compare('junction','VSS','DIODE')
    if good.returncode or 'Congratulations! Netlists match.' not in good.stdout:
        raise ValueError('Expected device failed LVS')
    # A graph comparer may permute top pins. Compare their extracted names and polarity separately.
    write(work)
    source=ref(work/'physical-views.json')
    if ref(gds)!=geometry['gds']:
        raise ValueError('Layout changed during verification')
    (work/'verification.json').write_text(json.dumps(dict(gds=geometry['gds'],views=source,
        drcDecks=[ref(d) for d in decks],lvs=[ref(lvs),ref(lvs.with_name('sky130.lvs'))],
        cpu=sorted(os.sched_getaffinity(0)),junction=ref(work/'junction.sp'),eligible=False),indent=2)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('work','pdk','feol'): p.add_argument(key,type=Path)
    a=p.parse_args()
    verify(a.work.resolve(),a.pdk.resolve(),a.feol.resolve())

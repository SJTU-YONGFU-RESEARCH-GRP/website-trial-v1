"""Continue a verified exported-library Ibex synthesis through native floorplanning and PDN."""
import argparse
from decimal import Decimal
import os
from pathlib import Path
import re
import subprocess

from m02_ibex_synthesis_from_export import FLOW, experiment_identity, verify_backend_views
from m02_7t_dff_catalog import read, ref, save


def audit_database(database,site,height,executable,out):
    audit = out/'check.tcl'
    audit.write_text('read_db {'+str(database)+'}\n'+'''set b [ord::get_db_block]
set rows [$b getRows]
if {![llength $rows]} {error "no floorplan rows"}
set expectedHeight [expr {round(ROW_HEIGHT * [$b getDbUnitsPerMicron])}]
foreach row $rows {
  if {[[$row getSite] getHeight] != $expectedHeight || [[$row getBBox] dy] != $expectedHeight} {error "unexpected physical row height on [$row getName]"}
  if {[[$row getSite] getName] ne "SITE_NAME"} {error "unexpected row site"}
}
foreach {name type} {VDD POWER VSS GROUND} {
  set n [$b findNet $name]
  if {$n eq "NULL" || [$n getSigType] ne $type || ![llength [$n getSWires]]} {error "missing PDN $name"}
  set count [llength [$n getITerms]]
  if {$count != [llength [$b getInsts]]} {error "$name connects $count instance pins"}
  foreach inst [$b getInsts] {
    set pin [$inst findITerm $name]
    if {$pin eq "NULL" || [[$pin getMTerm] getSigType] ne $type || [$pin getNet] ne $n} {
      error "incorrect $name on [$inst getName]"
    }
  }
  puts "M02_PDN $name $count"
}
puts "M02_ROWS [llength $rows]"
exit
'''.replace('SITE_NAME',site).replace('ROW_HEIGHT',str(Decimal(height))))
    check=subprocess.run([executable,'-no_init','-threads','1','-exit',str(audit)],capture_output=True,text=True,timeout=90)
    (out/'check.log').write_text(check.stdout+check.stderr)
    check.check_returncode()
    rows, = re.findall(r'^M02_ROWS (\d+)$',check.stdout,re.M)
    pins = dict(re.findall(r'^M02_PDN (\w+) (\d+)$',check.stdout,re.M))
    if set(pins) != {'VDD','VSS'}:
        raise ValueError('Incomplete floorplan supply audit')
    return int(rows),{k:int(v) for k,v in pins.items()}


def floorplan(synthesis, out):
    result = read(synthesis/'synthesis.json')
    inputs = read(synthesis/'inputs.json')
    netlist, = (synthesis/'work/results').glob('*/*/m02/1_2_yosys.v')
    expected = dict(inputs=synthesis/'inputs.json',streamInventory=synthesis/'stream-inventory.json',
                    log=synthesis/'synth.log',database=netlist.with_name('1_synth.odb'),netlist=netlist)
    for name,path in expected.items():
        if result[name] != ref(path):
            raise ValueError('Synthesis evidence differs from selected directory: '+name)
    if ref(Path(inputs['receipt']['path'])) != inputs['receipt']:
        raise ValueError('Synthesis library receipt changed')
    library = Path(inputs['receipt']['path']).parent
    masters, site, views = verify_backend_views(library, inputs, physical=True)
    if inputs['cells'] != masters or inputs['views'] != {k:ref(v) for k,v in views.items()}:
        raise ValueError('Synthesis input and exported library differ')
    stream = read(synthesis/'stream-inventory.json')
    if (stream['inputOdbSha256'] != result['database']['sha256'] or stream['issues']
            or stream['usedMasters'] != result['masterCounts'] or stream['sources'] != [ref(views['commonGds'])]):
        raise ValueError('Missing physical definitions for mapped cells')
    lef = views['lef'].read_text()
    block, = re.findall(r'^SITE\s+'+re.escape(site)+r'\s*$(.*?)^END\s+'+re.escape(site)+r'\s*$',lef,re.M|re.S)
    height, = re.findall(r'\bSIZE\s+[\d.]+\s+BY\s+([\d.]+)\s*;',block)
    baseline = FLOW/'platforms/sky130hd/pdn.tcl'
    # Preserve the reference grid. Each supply repeats every two standard-cell rows.
    pdn, matches = re.subn(r'(-layer \{met1\} -width \{0\.48\} -pitch )\{5\.44\}',lambda m:m[1]+'{'+str(2*Decimal(height))+'}',baseline.read_text())
    if matches != 1:
        raise ValueError('Reference follow-pin definition changed')
    out.mkdir()
    grid = out/'pdn.tcl'
    grid.write_text(pdn)
    database = Path(result['database']['path']).with_name('2_floorplan.odb')
    command = [*inputs['command'][:-1],'PDN_TCL='+str(grid),'TAPCELL_TCL=',str(database)]
    env = dict(os.environ,PATH=str(synthesis/'locked-bin')+os.pathsep+os.environ['PATH'])
    with (out/'floorplan.log').open('w') as log:
        subprocess.run(command,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
    executable, = [v.split('=',1)[1] for v in command if v.startswith('OPENROAD_EXE=')]
    rows,pins=audit_database(database,site,height,executable,out)
    if ref(Path(result['database']['path'])) != result['database']:
        raise ValueError('Floorplan audit incomplete or synthesis database changed')
    save(out/'floorplan.json',dict(**experiment_identity(read(library/'receipt.json')),site=site,rowHeightUm=height,rows=rows,
         connectedSupplyPins=pins,source=ref(synthesis/'synthesis.json'),
         constraints=ref(database.with_name('2_1_floorplan.sdc')),
         pdn=ref(grid),referencePdn=ref(baseline),database=ref(database),command=command))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('synthesis',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    floorplan(args.synthesis.resolve(),args.out.resolve())

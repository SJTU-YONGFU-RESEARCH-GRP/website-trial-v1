"""Compare two measured libraries on one archived, post-resize placement."""
import argparse
import os
import re
import subprocess
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from repair_resize_semantics_v1 import library_cells


def evaluate(source, candidate, audit_file, binary, rc_file, output):
    audit = read(audit_file)
    database = checked(audit['database'])
    sdc = database.with_name('2_floorplan.sdc')
    targets = set(checked(audit['pins']).read_text().splitlines())
    output.mkdir(exist_ok=True, parents=True)
    script = Path(__file__).with_name('m02_fixed_placement_loads.tcl')
    inputs = [read(checked(read(root/'sampled-ibex-inputs.json')['inputs'])) for root in (source, candidate)]
    if any(item['pointId'] != audit['point'] for item in inputs) or inputs[0]['conditions'] != inputs[1]['conditions']:
        raise ValueError('Placement comparison requires the same point and design conditions')
    old, new = [checked(i['bufferDomain']['output']) for i in inputs]
    master = read(source/'sampled-library.json')['masters']['BUF']
    baseline = old.read_text()
    revised = new.read_text()
    old_body = library_cells(baseline)[master]
    new_body = library_cells(revised)[master]
    if baseline.count(old_body) != 1:
        raise ValueError('Ambiguous baseline buffer')
    # Hold all other cell models fixed to isolate the effect of the revised buffer.
    isolated = baseline.replace(old_body, new_body)
    templates = []
    for name in ('scan_nldm_buf_grid','scan_power_buf_grid'):
        if '('+name+')' in new_body:
            decl, = re.findall(r'\b(?:lu_table_template|power_lut_template)\s*\('+name+r'\)\s*\{[^{}]*\}', revised)
            if name in baseline:
                raise ValueError('Unexpected existing template ' + name)
            templates.append(decl)
    first = re.search(r'(?m)^\s*cell\s*\(', isolated).start()
    isolated_file = output/'buffer-only.lib'
    isolated_file.write_text(isolated[:first]+'\n'+'\n'.join(templates)+'\n'+isolated[first:])
    arms = {}
    for tag, lib in [('baseline', old), ('buffer-only', isolated_file), ('candidate', new)]:
        log, report = output/(tag+'.log'), output/(tag+'.rpt')
        env = dict(os.environ, M02_LIBRARY=str(lib), M02_DATABASE=str(database),
                   M02_SDC=str(sdc), M02_RC=str(rc_file), M02_REPORT=str(report))
        with log.open('w') as stream:
            subprocess.run([binary,'-threads','2','-exit',script], env=env,
                           stdout=stream, stderr=subprocess.STDOUT, check=True)
        limit, slack = map(float,re.search(r'^placement_probe (\S+) (\S+)$',log.read_text(),re.M).groups())
        pins = [line.split()[0] for line in report.read_text().splitlines() if line.endswith('(VIOLATED)')]
        if tag=='baseline' and (set(pins)!=targets or len(pins)!=len(targets)):
            raise ValueError('Original violating pins were not reproduced')
        arms[tag] = dict(library=ref(lib), log=ref(log), report=ref(report),
                         violationCount=len(pins), limitPf=limit, worstSlackPf=slack)
    save(output/'comparison.json',dict(point=audit['point'],seed=audit['seed'],audit=ref(audit_file),
         database=ref(database),sdc=ref(sdc),rc=ref(rc_file),openroad=ref(binary),script=ref(script),arms=arms))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('source','candidate','audit','openroad','rc','output'):
        parser.add_argument(key,type=Path)
    args = parser.parse_args()
    evaluate(*(p.resolve() for p in vars(args).values()))

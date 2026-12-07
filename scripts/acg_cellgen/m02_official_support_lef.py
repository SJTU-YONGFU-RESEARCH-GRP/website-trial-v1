"""Bind the SKY130 HD support roles to a verified, geometry-preserving LEF view."""
import argparse
from pathlib import Path
import re

from m02_ibex_finish_from_floorplan import checked, save
from m02_7t_dff_catalog import read, ref
from support_role_materializer_v2 import materialize
from support_role_resolver import NAME, lef_blocks
from common_gds_assembly import parse


def build(request_path, config, clock_log, output):
    request = read(request_path)
    lef = checked(request['branches']['reference']['lef']).read_text()
    liberty = checked(request['branches']['reference']['liberty']).read_text()
    tech = checked(request['policies']['technologyLef']).read_text()
    policy = read(checked(request['policies']['rolePolicy']))
    if 'ACG_SUPPORT_ROLE' in lef:
        raise ValueError('Reference already declares support roles')
    variables = dict(re.findall(r'^export (\w+)\s*\??=\s*([^\n]+)',config.read_text(),re.M))
    roles = {}
    def add(master, declaration):
        roles.setdefault(master,[]).append(declaration)
    for var, role in [('TIEHI_CELL_AND_PORT','tie_high'),('TIELO_CELL_AND_PORT','tie_low')]:
        master, pin = variables[var].split()
        add(master,role+':'+pin)
    buf,_,pin = variables['MIN_BUF_CELL_AND_PORTS'].split()
    add(buf,'resize_buffer:'+pin)
    add(variables['ABC_DRIVER_CELL'],'abc_driver:X')
    for master in variables['FILL_CELLS'].split():
        add(master,'filler')
    add(variables['TAP_CELL_NAME'],'well_tap')
    clock, = re.findall(r'Root buffer is (\w+)\.',clock_log.read_text())
    add(clock,'cts_buffer:X')
    # The logic and class of the two explicitly selected SKY130 HD providers
    # are checked by the native role materializer with the selected Liberty.
    add('sky130_fd_sc_hd__clkinv_1','cts_inverter:Y')
    add('sky130_fd_sc_hd__diode_2','antenna:DIODE')
    gds = checked(request['commonGds'])
    _, structures, _, _ = parse(gds.read_bytes())
    if not roles.keys() <= structures.keys():
        raise ValueError('Support master missing from common GDS')
    if not roles.keys() <= lef_blocks(lef,'MACRO').keys():
        raise ValueError('Support master missing from selected LEF')
    def annotate(match):
        master = match[1]
        if master not in roles:
            return match[0]
        return match[0]+'\n  PROPERTY ACG_SUPPORT_ROLE "'+','.join(roles[master])+'" ;\n  PROPERTY ACG_RAILS "VPWR,VGND,met1" ;'
    derived = re.sub(r'(?m)^MACRO ('+NAME+r')[ \t]*$',annotate,lef)
    result, _ = materialize(tech,derived,liberty,policy)
    output.mkdir(parents=True,exist_ok=True)
    dest = output/'reference-support.lef'
    dest.write_text(derived)
    save(output/'readback.json',dict(request=ref(request_path),original=request['branches']['reference'],
         commonGds=request['commonGds'],platformConfig=ref(config),clockLog=ref(clock_log),derived=ref(dest),
         roles=result['roles'],site=result['site'],rails=result['rails'],qualified=False))
    print('Verified',len(roles),'masters and',len(result['roles']),'roles')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('request','config','clock_log','output'):
        parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    build(*(v.resolve() for v in (args.request,args.config,args.clock_log,args.output)))

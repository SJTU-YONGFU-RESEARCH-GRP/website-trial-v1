"""Check an alternate DFF_SET schematic built from the sampled DFF_RESET and INV."""
import argparse
from pathlib import Path
from tempfile import mkdtemp

from m02_interdigit_dff_source import checked, check_latch_function, load, read, ref, reset, save


def devices(binding, prefix, ports):
    for line in checked(binding).read_text().splitlines():
        fields = line.split()
        if fields and fields[0].startswith('X'):
            if len(fields) != 8:
                raise ValueError(f'Unexpected transistor record in {binding}')
            fields[0] = 'X' + prefix + fields[0][1:]
            fields[1:5] = [ports.get(net, prefix + net) for net in fields[1:5]]
            yield ' '.join(fields)


def verify(source):
    receipt = read(source)
    if receipt['function'] != 'DFF_RESET' or receipt['ports'] != ['D','CLK','RN','Q','VDD','VSS']:
        raise ValueError('Expected sampled DFF_RESET')
    sample = load(receipt['source'])
    inv = sample['parents']['inv']['netlist']
    rails = dict(VDD='VDD', VSS='VSS')
    body = [
        *devices(inv, 'pre_', dict(rails, A='D', Y='din_b')),
        *devices(receipt['reference'], 'core_', dict(rails, D='din_b', CLK='CLK', RN='SN', Q='q_b')),
        *devices(inv, 'post_', dict(rails, A='q_b', Y='Q')),
    ]
    if len(body) != 184 or len({s.split()[0].lower() for s in body}) != len(body):
        raise ValueError('Expected 184 unique sampled MOS devices')
    master = 'm02_dual_inversion_dff_set'
    ports = ['D','CLK','SN','Q','VDD','VSS']
    flat = [' '.join(['.subckt',master,*ports]), '*.PININFO D:I CLK:I SN:I Q:O VDD:B VSS:B',
            *body, '.ends ' + master]
    folder = Path(mkdtemp(prefix='dual-inversion-set-', dir=source.parent.parent))
    (folder/'cell.sp').write_text('\n'.join(flat)+'\n')
    (folder/'simulation.sp').write_text(reset.spice_render(flat))
    candidate = dict(point=receipt['point'], function='DFF_SET', master=master, ports=ports,
                     model=receipt['model'], modelManifest=receipt['modelManifest'],
                     resetSource=ref(source), inverter=inv, source=receipt['source'],
                     reference=ref(folder/'cell.sp'), netlist=ref(folder/'simulation.sp'), mosCount=len(body))
    save(folder/'schematic-dff.json', candidate)
    print(folder, flush=True)
    check_latch_function(folder, candidate, 'DFF_SET', schematic=True)
    return folder/'functional.json'


def route_contacts(campaign, functional, physical_file, abstract_file):
    """Route the sampled pins on the independently verified composed row."""
    from m02_sampled_sequential_access import access
    schematic = load(read(functional)['inputs']['schematic'])
    sample = load(schematic['source'])
    physical = read(physical_file)
    view = read(abstract_file)
    if (schematic['master'] != 'm02_dual_inversion_dff_set' or schematic['function'] != 'DFF_SET'
            or schematic['point'] != sample['point'] or sample['design'] != ref(campaign/'sampled-cell-identities.json')
            or physical['source'] != schematic['reference'] or not physical['physicalPass']
            or view['inputs'][0] != ref(physical_file) or view['cell'] != schematic['master']):
        raise ValueError('Composed row or physical evidence differs from the selected DFF')
    folder = physical_file.parent/'contact-access'
    folder.mkdir(exist_ok=True)
    base = folder/'request.json'
    req = dict(master=schematic['master'], netlist=physical['source'], gds=physical['gds'],
               lef=view['outputs']['cell.lef'], lefEvidence=view['outputs']['lef-evidence.json'],
               pins={pin:pin for pin in schematic['ports']}, sourceProvenance=dict(point=sample['point'],
               variables=sample['variables'], design=sample['design'], physical=ref(physical_file)))
    if base.exists() and read(base) != req:
        raise ValueError('Contact request belongs to another source')
    save(base,req)
    return access(campaign,base)

def contact_stage(campaign, point, entry, stage):
    """Resume the selected contact layout through the same DFF measurement stages."""
    from m02_sampled_sequential_pv import extract_and_check
    from m02_sampled_dff_request import prepare_request, measure_sample, assemble
    from m02_sampled_trigger_publication import record, record_prepared
    functional = checked(entry['schematicFunction'])
    schematic = load(read(functional)['inputs']['schematic'])
    sample = load(schematic['source'])
    access_file = checked(entry['access'])
    access = read(access_file)
    route = load(access['route'])
    view = load(route['source'])
    pv_file = checked(view['pv']).parent.parent/'physical.json'
    pv = read(pv_file)
    plan = load(view['plan'])
    grid = load(plan['grid'])
    request = load(grid['request'])
    layout_sample = sample
    layout_source = schematic['reference']
    if 'sharedLayout' in entry:
        owner = request['sourceProvenance']['point']
        original = campaign/(owner+'-dual-library')/'sampled-triggers'/'DFF_SET'/'composed-contact.json'
        if owner == point or checked(entry['sharedLayout']) != original:
            raise ValueError('Expected original contact layout registration')
        donor = read(original)
        if 'sharedLayout' in donor or donor['access'] != entry['access']:
            raise ValueError('Shared contact geometry must match its original registration')
        donor_pv = contact_stage(campaign,owner,donor,'gds')
        original_schematic = load(load(donor['schematicFunction'])['inputs']['schematic'])
        layout_sample = load(original_schematic['source'])
        layout_source = original_schematic['reference']
        def geometry_variables(row):
            return {k:v for k,v in row['variables'].items() if k != 'vth0Scale'}
        if (donor_pv != pv_file or checked(layout_source).read_bytes() != checked(schematic['reference']).read_bytes()
                or layout_sample['parents'] != sample['parents'] or layout_sample['parentRoutes'] != sample['parentRoutes']
                or geometry_variables(layout_sample) != geometry_variables(sample)):
            raise ValueError('Selected point requires different physical geometry')
    expected = {pin:sorted([x,y] for x,y,_ in group) for pin,group in plan['selected'].items()}
    count = sample['variables']['pin_access_count']
    if (set(expected) != {'D','CLK','SN','Q'} or any(len(points) != count for points in expected.values())
            or route['coveredCentersNm'] != expected or set(route['cases']) != {'window-'+str(i+1) for i in range(count)}):
        raise ValueError('Contact routes differ from the selected access windows')
    if (schematic['function'] != 'DFF_SET' or schematic['master'] != 'm02_dual_inversion_dff_set'
            or sample['point'] != point or schematic['point'] != point
            or sample['design'] != ref(campaign/'sampled-cell-identities.json')
            or request['sourceProvenance']['point'] != layout_sample['point'] or request['sourceProvenance']['design'] != sample['design']
            or request['sourceProvenance']['variables'] != layout_sample['variables']
            or pv['source'] != layout_source or pv['gds'] != view['gds'] or pv['summary'] != view['pv']
            or not pv['physicalPass'] or not pv['lvsPass']):
        raise ValueError('Contact layout differs from selected alternate source or process point')
    if stage == 'dff-pads':
        return access_file
    if stage == 'gds':
        return pv_file
    result = extract_and_check(campaign,point,'DFF_SET',pv_file,stage != 'extract',alternate_functional=functional)
    if stage in ('extract','function'):
        return result
    request_file = prepare_request(campaign,point,'DFF_SET',result,access_file)
    record_prepared(campaign,point,'DFF_SET',request_file)
    if stage == 'prepare':
        return request_file
    if stage in ('dff-timing','dff-leakage'):
        return measure_sample(request_file,stage.removeprefix('dff-'))
    if stage == 'dff-contact-char':
        for kind in ('timing','leakage'):
            measure_sample(request_file,kind)
    elif stage != 'dff-assemble':
        raise ValueError('Unknown composed DFF stage '+stage)
    return record(campaign,point,'DFF_SET',assemble(request_file))


def select_contacts(campaign, point, functional, access, *, shared_layout=None):
    import fcntl
    entry = dict(schematicFunction=ref(functional),access=ref(access))
    if shared_layout is not None:
        entry['sharedLayout'] = ref(shared_layout)
    contact_stage(campaign,point,entry,'dff-pads')
    folder = campaign/(point+'-dual-library')/'sampled-triggers'/'DFF_SET'
    folder.mkdir(parents=True,exist_ok=True)
    target = folder/'composed-contact.json'
    with (folder/'index.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if target.exists() and read(target) != entry:
            raise ValueError('Another composed contact layout is already selected')
        if not target.exists():
            save(target,entry)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reset_receipt', type=Path)
    verify(parser.parse_args().reset_receipt.resolve())

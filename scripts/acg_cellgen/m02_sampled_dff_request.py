"""Prepare a characterization request from the verified interdigit layout and sampled model."""
from decimal import Decimal
import fcntl

from dff_producer_request import build, verify
from m02_buffer_placement import checked, load, read, ref
from m02_dff_variant_request import prepare
from m02_sampled_sequential_abstract import abstract


def prepare_request(campaign, point, function, functional, access_receipt=None):
    folder = functional.parent
    extraction = load(read(functional)['inputs']['extraction'])
    physical_file = checked(extraction['physical'])
    physical = read(physical_file)
    design_file = campaign/'sampled-cell-identities.json'
    design = read(design_file)
    variables, = [r['variables'] for r in design['points'] if r['pointId'] == point]
    cell = extraction['master']
    if (extraction['point'] != point or extraction['design'] != ref(design_file) or
            extraction['variables'] != variables or variables['tx_arrangement'] != 'interdigit' or
            (cell != 'm02_interdigit_'+function.lower() and not
             (function == 'DFF_SET' and cell == 'm02_dual_inversion_dff_set' and access_receipt))):
        raise ValueError('DFF measurement inputs differ from the selected sample')
    entry, = [c for c in load(design['catalog'])['cells'] if
              (c['height'],c['function']) == (variables['cell_height_tracks'],function)]
    template = load(entry['config'])['charRuntime']['bridgeTemplate']
    request = load(template)
    if access_receipt:
        route = load(read(access_receipt)['route'])
        routed = load(route['source'])
        plan = load(routed['plan'])
        expected = {pin:sorted([x,y] for x,y,_ in group) for pin,group in plan['selected'].items()}
        if (route['coveredCentersNm'] != expected or routed['gds'] != physical['gds'] or
                routed['pv'] != physical['summary'] or set(route['cases']) !=
                {'window-'+str(i+1) for i in range(variables['pin_access_count'])}):
            raise ValueError('Routed contact fixture differs from characterized physical layout')
        outputs = {'cell.lef':routed['lef'],'lef-evidence.json':routed['lefEvidence']}
    else:
        outputs = read(abstract(physical_file))['outputs']
    controls = folder/'producer-functional.json'
    if (read(controls)['postLayout'] != ref(functional) or read(controls)['cell'] != cell or
            set(request['pins'].values()) != set(extraction['ports'])):
        raise ValueError('DFF pin map or functional evidence differs')
    for field in ('leakageEvidence','timingEvidence','crosscheckEvidence','pulseEvidence','asyncEvidence','officialNetlist'):
        request.pop(field,None)
    request.update(cellName=cell,master=cell,officialMaster=cell,netlist=physical['source'],gds=physical['gds'],
                   lef=outputs['cell.lef'],lefEvidence=outputs['lef-evidence.json'],pvSummary=physical['summary'],
                   extractionEvidence=extraction['extraction'],extractedNetlist=extraction['netlist'],
                   functionalEvidence=ref(controls),timingSource='measured-on-source',
                   sourceProvenance=dict(point=point,design=ref(design_file),variables=variables,template=template,
                                         postLayoutFunction=ref(functional),sampledFunctionalControls=ref(controls),physical=extraction['physical']))
    if access_receipt:
        request['sourceProvenance']['routedAccess'] = ref(access_receipt)
    out = folder/'characterization'
    out.mkdir(exist_ok=True)
    with (out/'prepare.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        base = out/'routed-source.json'
        if base.exists():
            if read(base) != request:
                raise ValueError('Archived measurement request differs from sampled DFF')
            verify(request)
        else:
            build(request,base)
        manifest = extraction['modelManifest']
        prepare(base,checked(manifest),manifest['sha256'],Decimal(str(variables['vth0Scale'])),out/'sample',resume=True)
        return out/'sample/request.base.json'


def measure_sample(base, kind):
    import dff_producer_request as measurement
    from m02_folded_dff_characterization import stage
    req = read(base)
    methods = {'timing': measurement.measure_timing, 'leakage': measurement.measure}
    method = methods[kind]
    def execute(target):
        method(req,target)
        return target/(kind+'-evidence.json')
    with (base.parent/(kind+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return checked(stage(base.parent,kind,ref(base),execute))


def assemble(base):
    from m02_folded_dff_characterization import finish_characterization, verify_output
    req = read(base)
    out = base.parent.parent
    source = ref(base)
    with (out/'assembly.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        outputs = {}
        for name in ('timing','leakage'):
            marker = base.parent/(name+'-stage.json')
            if not marker.is_file():
                raise ValueError('DFF assembly requires completed '+name+' measurement')
            record = read(marker)
            if record['request'] != source:
                raise ValueError(name+' stage differs from selected characterization request')
            verify_output(name,record['output'],replay_timing=True)
            outputs[name] = record['output']
        return finish_characterization(out,base,req['sourceProvenance']['point'],req['function'],**outputs)

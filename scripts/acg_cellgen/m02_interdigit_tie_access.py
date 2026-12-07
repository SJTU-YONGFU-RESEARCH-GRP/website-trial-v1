"""Build the routed abstract for a verified interdigit cell with a rail-strapped input."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import mkdtemp
from m02_buffer_placement import checked, load, read, ref, save


def build(path, campaign=None):
    proof = read(path)
    strap = read(path.parent/'strap-request.json')
    donor_path = checked(strap['physical'])
    donor = read(donor_path)
    plan = load(donor['plan'])
    inverter = strap.get('tiedInput') == 'B' and strap['pin'] == 'Y'
    if inverter and campaign is None:
        raise ValueError('Provide the sampled campaign for the NAND-derived inverter')
    request_path = (checked(donor['lefEvidence']).with_name('lef-request.json')
                    if inverter else donor_path.parent/'request.json')
    evidence = load(donor['lefEvidence'])
    request = read(request_path)
    master,pin = strap['target'],strap['pin']
    gds = checked(proof['gds'])
    pv = load(proof['summary'])
    if (not proof['physicalPass'] or not pv['pass'] or pin not in (('Y',) if inverter else ('HI','LO'))
            or strap['rail']!=('VDD' if inverter or pin=='HI' else 'VSS') or pv['layout_topcell']!=master
            or pv['gds_hash']!='sha256:'+proof['gds']['sha256'] or checked(proof['route'])!=donor_path
            or evidence['requestSha256']!=ref(request_path)['sha256']
            or evidence['manifestSha256']!=ref(Path(request['manifest']))['sha256']
            or evidence['layerMapSha256']!=ref(Path(request['layerMap']))['sha256']):
        raise ValueError('Layout and donor abstract provenance differ')
    root = Path(mkdtemp(dir=path.parent,prefix='windowed-'))
    manifest = read(Path(request['manifest']))
    if manifest['topcell']!=plan['master'] or manifest['schema_version']!=1:
        raise ValueError('Unexpected donor terminal model')
    manifest['topcell']=master
    if inverter or 'bufferPair' in plan:
        boundary_path = Path(request['compositeBoundary'])
        if (ref(boundary_path)['sha256'] != evidence['compositeBoundary']['sha256']
                or manifest['sourcePhysicalVerification'] != donor['pv']):
            raise ValueError('Unverified NAND boundary or source')
        boundary = read(boundary_path)
        boundary.update(sourceGdsSha256=proof['gds']['sha256'], topcell=master,
                        provenance=f"Verified {plan['master']} with input {strap.get('tiedInput','A')} connected to {strap['rail']}.")
        save(root/'boundary.json',boundary)
        request['compositeBoundary'] = str(root/'boundary.json')
        manifest['sourcePhysicalVerification'] = proof['summary']
    if inverter:
        manifest['terminals'] = [t for t in manifest['terminals'] if t['expected_net'] != 'B']
    else:
        for terminal in manifest['terminals']:
            net=terminal['expected_net']
            terminal['expected_net']={'A':strap['rail'],'Y':pin}.get(net,net)
    save(root/'manifest.json',manifest)
    windows = load(donor['windows'])
    if windows['gdsSha256']!=donor['gds']['sha256'] or set(windows['signals'])!=({'A','B','Y'} if inverter else {'A','Y'}):
        raise ValueError('Unexpected donor pin windows')
    pin_map = {'A':'A','Y':'Y'} if inverter else {pin:'Y'}
    windows.update(topcell=master,manifestSha256=ref(root/'manifest.json')['sha256'],
                   gdsSha256=proof['gds']['sha256'],signals={k:windows['signals'][v] for k,v in pin_map.items()})
    save(root/'windows.json',windows)
    request.update(subckt=master,gds=str(gds),netlist=str(checked(proof['reference'])),manifest=str(root/'manifest.json'),
                   pins={**({'A':'INPUT'} if inverter else {}),pin:'OUTPUT','VDD':'POWER','VSS':'GROUND'},pinWindows=str(root/'windows.json'),
                   evidence=str(root/'lef-evidence.json'),lef=str(root/'cell.lef'))
    save(root/'request.json',request)
    if inverter:
        design = campaign/'sampled-cell-identities.json'
        variables, = [r['variables'] for r in read(design)['points'] if r['pointId']==donor['point']]
        if (variables['cell_height_tracks']*300!=evidence['siteHeightNm']
                or variables['pin_access_count']!=plan['count'] or variables['tx_arrangement']!='interdigit'):
            raise ValueError('Sampled point differs from donor geometry')
        plan.update(point=donor['point'],design=ref(design),variables=variables,phase=variables['pin_offset_phase'])
    else:
        campaign=checked(plan['design']).parent
    writer=checked(dict(path=str(campaign/'m02-48-cell-access/windowed-lef-writer.py'),sha256=evidence['writerSha256']))
    subprocess.run(['klayout','-b','-r',writer,'-rd','request='+str(root/'request.json')],check=True)
    abstract=read(root/'lef-evidence.json')
    if (abstract['gdsSha256']!=proof['gds']['sha256'] or abstract['lefSha256']!=ref(root/'cell.lef')['sha256']
            or abstract['pinWindows']['counts']!={k:plan['count'] for k in pin_map}):
        raise ValueError('Pin window abstract differs from the verified cell')
    save(root/'plan.json',dict(point=plan['point'],variables=plan['variables'],design=plan['design'],master=master,
         count=plan['count'],phase=plan['phase'],selected={k:plan['selected'][v] for k,v in pin_map.items()},donor=donor['plan'],
         **{'inverter' if inverter else 'constant':ref(path)}))
    save(root/'physical.json',dict(point=plan['point'],plan=ref(root/'plan.json'),gds=proof['gds'],
         lef=ref(root/'cell.lef'),windows=ref(root/'windows.json'),lefEvidence=ref(root/'lef-evidence.json'),pv=proof['summary']))
    subprocess.run([sys.executable,Path(__file__).with_name('m02_7t_fold_inverter_route.py'),campaign,root],check=True)
    return root/'route.json'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('physical',type=Path)
    parser.add_argument('--campaign',type=Path)
    args=parser.parse_args()
    print(build(args.physical.resolve(),args.campaign.resolve() if args.campaign else None),flush=True)

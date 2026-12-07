"""Replay a NAND-derived inverter with the threshold and model of a measured donor point."""
import argparse
import fcntl
from pathlib import Path
import runpy
from m02_buffer_extracted_function import replay
from m02_buffer_placement import checked,load,read,ref
from m02_interdigit_composed_access import electrical_workspace,bind_composed_extraction


def evaluate(campaign,physical,point):
    design_file=campaign/'sampled-cell-identities.json'
    design=read(design_file)
    variables,=[r['variables'] for r in design['points'] if r['pointId']==point]
    proof=read(physical)
    donor_path=checked(proof['route'])
    donor=read(donor_path)
    workspace=electrical_workspace(donor_path.parent,variables,point)
    measured=read(workspace/'electrical'/point/'receipt.json')
    if (measured['variables']!=variables or measured['point']!=point or measured['design']!=ref(design_file)
            or load(measured['route'])['source']!=ref(donor_path) or variables['tx_arrangement']!='interdigit'
            or load(donor['lefEvidence'])['siteHeightNm']!=variables['cell_height_tracks']*300
            or proof['source']['sha256']!=load(donor['pv'])['lvs']['reference_sha256']):
        raise ValueError('Donor and sampled model differ')
    cell,=[c for c in load(design['catalog'])['cells'] if c['height']==variables['cell_height_tracks'] and c['function']=='INV']
    cfg=load(cell['config'])
    runtime=cfg['charRuntime']
    if workspace!=donor_path.parent:
        bind_composed_extraction(campaign,runtime)
    model_manifest=checked(measured['model'])
    manifest=read(model_manifest)
    if manifest['scale']!=str(variables['vth0Scale']) or manifest['sourceInventorySha256']!=cfg['assets']['modelInventory']['sha256']:
        raise ValueError('Donor model differs from sampled inverter assets')
    model=model_manifest.parent/checked(cfg['assets']['modelEntry']).name
    pex=load(runtime['pexTemplate'])
    master=load(proof['summary'])['layout_topcell']
    pex.update(gds=proof['gds'],cell=master,ports=['A','Y','VDD','VSS'],substrateNet='VSS')
    stage=runpy.run_path(str(campaign/'m02-30-dual-nand-v1/characterize.py'))['stage']
    out=physical.parent/'electrical'
    if workspace!=donor_path.parent and variables['pin_access_count']==2:
        out=physical.parent/'kpex-full-rc-v1/electrical'
    out.mkdir(exist_ok=True,parents=True)
    with (out/'pex.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        evidence=stage(out,'pex',pex,runtime['pexInterpreter'],runtime['pexDriver'],'extraction-evidence.json',180)
    if workspace!=donor_path.parent and read(evidence).get('capacitanceReduction')!={'mode':'retain-all','minimumFf':0.0}:
        raise ValueError('Expected full-RC extraction')
    return replay(physical,evidence,model,invert=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('campaign',type=Path)
    p.add_argument('physical',type=Path)
    p.add_argument('point')
    a=p.parse_args()
    raise SystemExit(0 if evaluate(a.campaign.resolve(),a.physical.resolve(),a.point) else 3)

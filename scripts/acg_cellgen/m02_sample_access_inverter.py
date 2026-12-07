"""Publish a sampled 9T access inverter, or verify a previously finished workflow."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import read, load, ref, save
from m02_archive_runtime_catalog import reuse_inventory
from m02_ibex_finish_from_floorplan import checked
from m02_platform_environment import platform_env

TOOLS=Path(__file__).resolve().parent

def verify(receipt, design, point, variables, catalog):
    run=read(receipt)
    stages=run['workflow']['stages']
    if (run['design']!=design or run['pointId']!=point or run['identity']['variables']!=variables
            or run['catalog']!=catalog or run['cell']!='sky130_inverter'
            or run['workflow']['status']!='awaiting-qualification'
            or [s['kind'] for s in stages]!=['generate','model-variant','lef','pv','char-bridge']):
        raise ValueError('Inverter selection or workflow differs')
    root=Path(run['storageRoot']).resolve(strict=True)
    roles={}
    for stage in stages:
        if stage['status']!='succeeded':
            raise ValueError('Incomplete inverter stage')
        for artifact in stage['artifacts']:
            path=(root/artifact['relativePath']).resolve(strict=True)
            if root not in path.parents or artifact['storedSha256']!=artifact['sha256']:
                raise ValueError('Invalid stored artifact')
            binding=dict(path=str(path),sha256=artifact['sha256'])
            checked(binding)
            roles.setdefault(artifact['role'],[]).append(binding)
    def one(role):
        item,=roles[role]
        return item
    model=load(one('modelVariant'))
    result=load(one('characterization'))
    conditions=json.loads(result['artifacts']['characterizationConditionsCanonicalJson'])
    hashes=sorted(item['sha256'] for item in roles['modelFile'])
    if (float(model['scale'])!=variables['vth0Scale'] or sorted(conditions['models'])!=hashes
            or sorted(item['sha256'] for item in model['files'])!=hashes
            or not result['accepted'] or result['code']!='PASS' or not load(one('pv'))['pass']):
        raise ValueError('Published measurements or model differ')
    for key in ('gds','extractionEvidence','extractedNetlist'):
        if result['artifacts'][key]['sha256']!=one(key)['sha256']:
            raise ValueError('Characterization source differs: '+key)
    kpi=result['kpi_snapshot']
    if len(kpi['directMetrics'])!=10 or kpi['directMetrics'].keys()!=kpi['libcharxMetrics'].keys():
        raise ValueError('Incomplete dual-path inverter measurements')
    return dict(workflow=ref(receipt),variables=variables,point=point,pairedMetrics=10,
                gds=one('gds'),lef=one('lef'),model=one('modelVariant'),result=one('characterization'),
                liberties=[one('directLiberty'),one('liberty')])

def recovery_publication(campaign, point):
    """Select the separately published inverter for an archived native generation timeout."""
    library=campaign/(point+'-dual-library')/'library-latch-archived-v1/library'
    release=campaign/(point+'-access-inverter-publication')/'solver-60s/publication.json'
    if not release.is_file() or not (library/'receipt.json').is_file():
        return None
    current=read(library/'receipt.json')
    preparation=current['preparation']
    if preparation['status']!='blocked':
        return None
    first=library/('blocked-'+preparation['id']+'.json')
    if not first.is_file():
        return None
    previous=read(first)
    masters={'inv','buf','nand2','dff_reset','dff_set','latch_n','tiehi','tielo'}
    for run in (previous,current):
        prep=run['preparation']
        if (run['pointId']!=point or run['admission']!=current['admission'] or prep['id']!=preparation['id']
                or prep['status']!='blocked' or len(prep['items'])!=8
                or {item['master'] for item in prep['items']}!=masters):
            return None
        failed=[item for item in prep['items'] if item['status']!='complete']
        if len(failed)!=1 or failed[0]['master']!='inv' or failed[0]['status']!='failed':
            return None
        stage=next((stage for stage in failed[0]['childStages'] if stage['kind']=='generate'),None)
        if (not stage or stage['jobStatus']!='failed' or stage['errorCode']!='TOOL_TIMEOUT'
                or not failed[0]['childWorkflowId']):
            return None
    # A terminal failed child cannot be retried under this admission. The builder
    # validates the replacement workflow before submitting a distinct recipe.
    return release


def publish(directory,point,*,extended_solver=False):
    design=ref(directory/'sampled-cell-identities.json')
    row,=[p for p in load(design)['points'] if p['pointId']==point]
    v=row['variables']
    geometry=(v['pin_access_count'],v['pin_offset_phase'])
    if v['cell_height_tracks']!=9 or v['tx_arrangement']!='fold' or geometry not in ((1,0),(1,1),(2,1)):
        raise ValueError('No matching native inverter access profile')
    catalog=read(directory/'m02-30-access-char-catalog/binding.json')['catalog']
    if extended_solver and geometry!=(2,1):
        raise ValueError('Extended native solver was verified for dual phase-one geometry only')
    base=directory/(point+'-access-inverter-publication')
    if extended_solver:
        base=base/'solver-60s'
    base.mkdir(exist_ok=True,parents=True)
    with (base/'stage.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        archived=directory/(point+'-access-char')/'receipt.json'
        if not extended_solver and archived.is_file() and read(archived)['workflow']['status']=='awaiting-qualification':
            receipt=archived
        else:
            cfg_catalog=load(catalog)
            entry,=cfg_catalog['entries']
            cfg=load(entry['config'])
            if extended_solver:
                profile=load(cfg['nativeProfile'])
                generation=load(profile['generation']['config'])
                if generation.get('routing_stage_base_timeout_ms')!=10000:
                    raise ValueError('Unexpected native solver baseline')
                generation['routing_stage_base_timeout_ms']=60000
                profile['generation']['config']=save(base/'generation-config.json',generation)
                cfg['nativeProfile']=save(base/'native-profile.json',profile)
            source=read(directory/'m02-48-cell-access/platform-latch-v1/publication.json')
            inv=load(source['entry']['config'])['charRuntime']['charInventory']
            cfg['charRuntime']['charInventory']=reuse_inventory(cfg['charRuntime'],Path(inv['path']).with_name('runtime-source.json'))
            entry['config']=save(base/'config.json',cfg)
            catalog=save(base/'catalog.json',cfg_catalog)
            attempt=1
            while (base/f'workflow-{attempt}').exists():
                receipt=base/f'workflow-{attempt}'/'receipt.json'
                if receipt.exists() and read(receipt)['workflow']['status']=='awaiting-qualification':
                    break
                attempt+=1
            else:
                target=base/f'workflow-{attempt}'
                env=dict(platform_env(),M02_KEEP_WORK='1',M02_CELL='sky130_inverter',M02_CELL_POINT=point,
                         M02_CELL_DESIGN=design['path'],M02_STANDALONE_CATALOG=catalog['path'],M02_CELL_WORKFLOW_OUT=str(target))
                subprocess.run(['node','--import','tsx',str(TOOLS/'run-real-cell-workflow.mjs')],cwd=TOOLS.parents[1],env=env,check=True)
                receipt=target/'receipt.json'
        record=verify(receipt,design,point,v,catalog)
        with TemporaryDirectory(dir=base) as tmp:
            scratch=Path(tmp)/'receipt.json'
            scratch.write_bytes(receipt.read_bytes())
            env=dict(os.environ,M02_ACCESS_RECEIPT=str(scratch),M02_ACCESS_LIBRARY_REFS=str(directory/'m02-48-access-char/library/catalog-refs.json'))
            binary=Path.home()/'OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad'
            subprocess.run([binary,'-exit','-threads','1','-python',TOOLS/'m02_access_lef_readback.py'],env=env,check=True)
            windows=read(scratch.parent/'lef-windows.json')
        for pin in ('A','Y'):
            if len({tuple(w['boxDbu']) for w in windows['windows'] if w['pin']==pin})!=geometry[0]:
                raise ValueError('Missing distinct inverter pin windows')
        record['windows']=windows['windows']
        record['design']=design
        dest=base/'publication.json'
        if dest.exists() and read(dest)!=record:
            raise ValueError('Published inverter changed')
        if not dest.exists():
            save(dest,record)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('--extended-solver',action='store_true',
                        help='Publish a separate dual-contact INV with a 60 s per-check solver budget')
    args=parser.parse_args()
    publish(args.campaign.resolve(),args.point,extended_solver=args.extended_solver)

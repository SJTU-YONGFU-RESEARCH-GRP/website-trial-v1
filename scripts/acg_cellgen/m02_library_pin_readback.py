"""Read the admitted native and retained signal windows together in one OpenROAD database.

Run OpenROAD with -python and set M02_LIBRARY_RECEIPT to the preparation receipt.
"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
from openroad import Tech

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_prepare_9t_access_catalog import reference, verified, read, save
from router_access_policy_v2 import master_geometry, rectangle_covered

def artifacts(database, workflow):
    query = """
const db=new(require('node:sqlite').DatabaseSync)(process.argv[1],{readOnly:true});
const rows=db.prepare('SELECT artifacts_json FROM acg_cellgen_stages WHERE workflow_id=? AND status=? ORDER BY ordinal').all(process.argv[2],'succeeded');
if(rows.length!==5) throw Error('Incomplete workflow');
console.log(JSON.stringify(rows.flatMap(r=>JSON.parse(r.artifacts_json))));
"""
    return json.loads(subprocess.check_output(['node','--disable-warning=ExperimentalWarning','-e',query,database,workflow]))

def product(root, rows, ending):
    row,=[r for r in rows if r['relativePath'].endswith(ending)]
    path=(root/row['relativePath']).resolve(strict=True)
    assert root in path.parents and path.stat().st_size==row['sizeBytes']
    ref=reference(path)
    assert ref['sha256']==row['sha256']
    return ref

def read_merged_geometry(technology, path):
    tech = Tech()
    tech.readLef(str(verified(technology)))
    tech.readLef(str(path))
    masters = [master for lib in tech.getDB().getLibs() for master in lib.getMasters()]
    return {m.getName(): geometry_with_site(m) for m in masters}


def geometry_with_site(master):
    geometry = master_geometry(master)
    site = master.getSite()
    geometry['site'] = [site.getName(), site.getWidth(), site.getHeight()]
    for pin in geometry['pins'].values():
        pin['ports'].sort()
    return geometry


def verify_merged_geometry(technology, path, expected):
    if read_merged_geometry(technology, path) != expected:
        raise ValueError('Exported LEF differs from published cell geometry or site')


def verify_sampled_site(sites, tracks, expected_name):
    # These Sky130 research cells use a 300 nm track and a 30 nm placement site.
    if tracks not in (7, 9):
        raise ValueError(f'Unsupported M02 row height: {tracks} tracks')
    expected = (expected_name, 30, tracks * 300)
    if sites != {expected}:
        raise ValueError(f'Published sites {sorted(sites)} differ from admitted {tracks}T site {expected}')
    return expected


def dual_windows(proofref, master, gds, lef, phase):
    source = read(read(proofref)['source'])
    centers = source['centersNm']
    # Reopen each routed test design and its deliberate open-circuit controls.
    verifier = Path(__file__).resolve().parents[2]/'server/modules/acgCellgen/dualRoutedAccess.ts'
    code = 'const {verifyDualRoutedAccess}=await import(process.argv[1]); await verifyDualRoutedAccess(...JSON.parse(process.argv[2]));'
    args = [proofref,master,gds['sha256'],lef['sha256'],list(centers),phase]
    subprocess.run(['node','--import','tsx','--input-type=module','-e',code,verifier.as_uri(),json.dumps(args)],
                   cwd=verifier.parents[3],check=True)
    return {pin:[[x-160,y-130,x+160,y+130] for x,y in points] for pin,points in centers.items()}


def routed_gds_reference(source, stored, master):
    """Reconcile GDS database units without changing routed pin coordinates."""
    verified(source)
    if source['sha256'] == stored['sha256']:
        return stored
    with TemporaryDirectory() as folder:
        report = Path(folder)/'geometry.json'
        subprocess.run(['klayout', '-b', '-r', str(Path(__file__).with_name('m02_compare_row_layouts.py')),
                        '-rd', 'source_gds='+source['path'], '-rd', 'published_gds='+stored['path'],
                        '-rd', 'master='+master, '-rd', 'output='+str(report)], check=True)
        audit = json.loads(report.read_bytes())
        if (audit['source'] != source or audit['published'] != stored or audit['translation'] != [0, 0]
                or not all(row['xorEmpty'] and row['labelsMatch'] for row in audit['layers'].values())):
            raise ValueError('Stored GDS differs from routed geometry or pin coordinates: '+master)
    return source


def check(receipt):
    r=read(reference(receipt))
    admission=read(r['admission'])
    assert admission['repeatId']==r['preparation']['id'] and admission['point']['pointId']==r['pointId']
    assert all(r[k]==admission[k] for k in ('catalog','recipe'))
    assert all(r[k]==admission['queue'][k] for k in ('databasePath','storageRoot'))
    catalog={e['id']:e for e in read(r['catalog'])['cells']}
    techref=read(read(r['recipe'])['prototype'])['execution']['common']['technologyLef']
    tech=Tech()
    tech.readLef(str(verified(techref)))
    root=Path(r['storageRoot']).resolve(strict=True)
    cells={}
    for item in r['preparation']['items']:
        assert item['status']=='complete' and item['childWorkflowStatus']=='awaiting-qualification'
        binding=item['binding']
        workflow=item['childWorkflowId']
        master=item['actualMaster']
        assert workflow==binding['workflowId'] and master==binding['masterName'] and master not in cells
        e=catalog[binding['catalogEntry']]
        cfg=read(e['config'])
        rows=artifacts(r['databasePath'],workflow)
        lef=product(root,rows,'.lef')
        gds=product(root,rows,'.gds')
        evidence=read(product(root,rows,'/lef/evidence.json'))
        assert evidence['topcell']==master and evidence['lefSha256']==lef['sha256'] and evidence['gdsSha256']==gds['sha256']
        if e.get('generationSource')=='retained-layout':
            proofref=cfg['provenance']
            proof=read(proofref)
            if r['variables']['pin_access_count']==2:
                routed_gds=routed_gds_reference(cfg['cell']['gds'],gds,master)
                windows=dual_windows(proofref,master,routed_gds,lef,r['variables']['pin_offset_phase'])
            else:
                assert proof['master']==master and proof['routerViolations']==0
                routed_gds_reference(proof['physical'],gds,master)
                assert proof['abstract']['sha256']==lef['sha256']
                assert set(proof['detectedOpenControls'])==set(proof['landings'])
                for key in ('database','layout'): verified(proof[key])
                windows={n:[v['windowNm']] for n,v in proof['landings'].items()}
        else:
            proofref=product(root,rows,'.access.json')
            proof=read(proofref)
            assert proof['top']==master and proof['count']==r['variables']['pin_access_count'] and proof['phase']==r['variables']['pin_offset_phase']
            windows={}
            for w in proof['windows']: windows.setdefault(w['net'],[]).append(w['m1LandingNm'])
        # OpenDB derives its library name from the filename. Platform outputs all use cell.lef.
        with TemporaryDirectory() as staging:
            named=Path(staging)/(master+'.lef')
            named.symlink_to(lef['path'])
            tech.readLef(str(named))
        cells[master]=dict(workflow=workflow,config=e['config'],gds=gds,lef=lef,proof=proofref,windows=windows)
    db=tech.getDB()
    assert db.getTech().getDbUnitsPerMicron()==1000
    masters=[m for lib in db.getLibs() for m in lib.getMasters()]
    assert len(masters)==len(cells)==8 and {m.getName() for m in masters}==set(cells)
    sites=set()
    for m in masters:
        cell=cells[m.getName()]
        geo=master_geometry(m)
        site=m.getSite()
        sites.add((site.getName(),site.getWidth(),site.getHeight()))
        assert geo['origin']==[0,0] and geo['height']==site.getHeight() and geo['width']%site.getWidth()==0
        pins=geo['pins']
        assert set(cell['windows'])=={n for n,pin in pins.items() if pin['signal'] not in ('POWER','GROUND')}
        metals={n:[b for port in v['ports'] for layer,b in port if layer=='met1'] for n,v in pins.items()}
        for pin,windows in cell['windows'].items():
            assert len({tuple(w) for w in windows})==len(windows)==r['variables']['pin_access_count']
            for box in windows:
                x,y=box[0]+160,box[1]+130
                assert box==[x-160,y-130,x+160,y+130] and (x-230)%460==0 and (y-170)%680==340*r['variables']['pin_offset_phase']
                assert rectangle_covered(box,metals[pin]),(m.getName(),pin,box)
                others=[b for n,bs in metals.items() if n!=pin for b in bs]+[b for l,b in geo['obs'] if l=='met1']
                assert all(b[2]<=box[0] or b[0]>=box[2] or b[3]<=box[1] or b[1]>=box[3] for b in others)
    site = verify_sampled_site(sites, r['variables']['cell_height_tracks'], r['settings']['assembly']['expectedSite'])
    if r['preparation']['status'] == 'constructed':
        merged = r['preparation']['assembly']['lef']
        verified(merged)
        export = reference(receipt.parent / 'export' / 'merged.lef')
        if export['sha256'] != merged['sha256']:
            raise ValueError('Exported LEF differs from constructed library')
        verify_merged_geometry(techref, verified(export), {m.getName(): geometry_with_site(m) for m in masters})
        save(receipt.with_name('merged-pin-readback.json'), dict(
            point=r['pointId'], receipt=reference(receipt), technology=techref, export=export,
            cells={name: dict(lef=cell['lef'], windows=cell['windows']) for name,cell in cells.items()}))
    return dict(point=r['pointId'],variables=r['variables'],preparation=r['preparation']['id'],technology=techref,
                site=site,cells=cells,scope='Published library LEFs in one OpenDB database, local R0 M1 windows.')

if __name__ == '__main__':
    receipt=Path(os.environ['M02_LIBRARY_RECEIPT']).resolve(strict=True)
    result=check(receipt)
    save(receipt.with_name('published-pin-readback.json'),result)
    print(result['site'],len(result['cells']),sum(len(v['windows']) for v in result['cells'].values()))

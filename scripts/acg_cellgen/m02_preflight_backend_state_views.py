"""Verify staged DFFs in the selected eight-cell library before platform dispatch."""
import argparse
import subprocess
from shutil import copyfile
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_clock_width_view import probe
from m02_ibex_dff_power import derive
from m02_ibex_finish_from_floorplan import checked
from m02_release_state_binding import resolve
from m02_publish_dff_release import sta_readback
from m02_selected_dff_state_campaign import publish
from m02_clock_state_binding import effective_widths
from m02_web_candidate_from_release import parent_characterization
from support_role_resolver import lib_groups


def parse_staged_product(product, manifest, workspace):
    request = checked(manifest['inputRequest'])
    producer = checked(manifest['producer'])
    inputs = workspace/'input'
    inputs.mkdir(parents=True)
    copyfile(request,inputs/'dff-request.json')
    outputs = workspace/'output/acg-char-bridge'
    outputs.mkdir(parents=True)
    (outputs/'paired').mkdir()
    for name in ('candidate.lib','manifest.json','result.json','paired/direct.lib',
                 'paired/independent.lib','paired/comparison.json'):
        copyfile(product/name,outputs/name)
    # The production parser writes declared-result.json next to its inputs.
    # Keep that write in the temporary workspace, outside the staged product.
    code = """
        import {readFileSync} from 'node:fs';
        import {parseSequentialCharOutput} from './server/modules/acgCellgen/sequentialChar.ts';
        const [workspace,requestSha256,producerPath,producerSha256] = process.argv.slice(1);
        const request = JSON.parse(readFileSync(workspace+'/input/dff-request.json','utf8'));
        await parseSequentialCharOutput(workspace,{...request,requestSha256,producerPath,producerSha256});
    """
    subprocess.run(['node','--import','tsx','--input-type=module','-e',code,str(workspace),
                    manifest['inputRequest']['sha256'],str(producer),manifest['producer']['sha256']],
                   cwd=Path(__file__).resolve().parents[2],check=True)
    return ref(outputs/'declared-result.json')


def verify(qualification, products, output):
    web = read(qualification)
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    cells = assembly['selection']['cells']
    base = load(web['plan'])['branches']['treatment']['liberty']
    archive = load(web['releaseReadback'])
    require(len(cells)==8 and archive['liberty']==base,'Wrong selected library')
    merged = checked(base).read_text()
    rows = {}
    with TemporaryDirectory() as temp:
        tmp = Path(temp)
        for product in products:
            manifest = load(ref(product/'manifest.json'))
            req = load(manifest['inputRequest'])
            parent,state = resolve(req)
            role = req['asyncControl']['kind']
            master = req['master']
            cell, = [c for c in cells if c['masterName']==master]
            if not state:
                from m02_clock_state_binding import parent_request
                parent = parent_request(req)
            require(role not in rows and load(archive['cells'][master]['template'])==parent,
                    'Staged DFF belongs to another web selection')
            result = load(manifest['outputs']['result'])
            measurement = result['measurement']
            require(result['request']==manifest['inputRequest'] and result['liberty']==ref(product/'candidate.lib')
                    and result['master']==master and result['accepted'],'Invalid staged DFF')
            cell['pairedEventPower'] = True
            cell['liberty'] = result['liberty']
            for key,file in [('directLiberty','paired/direct.lib'),('independentLiberty','paired/independent.lib'),
                             ('charManifest','manifest.json'),('pathComparison','paired/comparison.json')]:
                cell['evidence'][key] = ref(product/file)
            cell['evidence']['characterization'] = parse_staged_product(product,manifest,tmp/(role+'-workflow'))
            original = lib_groups(merged,'cell')[master]
            require(merged.count(original)==1,'Ambiguous selected cell')
            merged = merged.replace(original,lib_groups(checked(cell['liberty']).read_text(),'cell')[master])
            seconds = dict(measurement['extractedRelease']['passSeconds'])
            if state:
                resolve(req,measurement)
                seconds.update(state['passSeconds'])
            rows[role] = dict(request=manifest['inputRequest'],product=ref(product/'manifest.json'),master=master,
                              clockPs=effective_widths(parent_characterization(req),measurement),releaseSeconds=seconds)
        require(set(rows)=={'reset','set'},'Both DFFs are required')
        source,lib = tmp/'merged.lib',tmp/'backend.lib'
        source.write_text(merged)
        selected = derive(cells,source,lib,create=True)
        require(derive(cells,source,lib,create=False)==selected,'Backend replay differs')
        for role,row in rows.items():
            req = load(row['request'])
            folder = tmp/role
            folder.mkdir()
            row['openstaReleaseSeconds'],_ = sta_readback(req,lib,row['releaseSeconds'],folder)
            row['openstaClockPs'] = {level:probe(req,lib,level,ps,folder) for level,ps in row['clockPs'].items()}
            row['events'] = selected['cells'][row['master']]['events']
        receipt = dict(scope='Pre-dispatch backend construction with staged DFF replacements',qualification=ref(qualification),
                       base=base,backendSha256=ref(lib)['sha256'],cells=rows)
        publish(output,receipt)
    return ref(output)


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('qualification',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('products',nargs=2,type=Path)
    args = p.parse_args()
    print(verify(args.qualification.resolve(),[path.resolve() for path in args.products],args.output.resolve()))

"""Replay selected DFF geometry against the RC extraction source in the assembled GDS."""
import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save


def verify(web):
    selected = read(web)
    release = read(checked(selected['releaseReadback']))
    plan = read(checked(selected['plan']))
    require(release['liberty'] == plan['branches']['treatment']['liberty'], 'Different selected Liberty')
    assembly_ref = read(checked(selected['library']))['preparation']['assembly']['manifest']
    assembly = read(checked(assembly_ref))
    common = assembly['outputs']['commonGds']
    published = checked(common)
    cells = {}
    for cell in assembly['selection']['cells']:
        master = cell['masterName']
        if master not in release['cells']:
            continue
        template = release['cells'][master]['template']
        request = read(checked(template))
        evidence = cell['evidence']
        report = read(checked(evidence['characterization']))
        require(request['master'] == master and report['request']['sha256'] == template['sha256'],
                'Different selected DFF request')
        checked(report['request'])
        extraction = read(checked(evidence['extractionEvidence']))
        netlist = evidence['extractedNetlist']
        checked(netlist)
        require(extraction['schemaVersion'] == 'acg.extracted-spice.v1' and extraction['status'] == 'PASS'
                and extraction['extractionScope'] == 'parasitic-rc' and extraction['parasiticsIncluded'] is True
                and set(extraction['ports']) == set(request['pins'].values())
                and evidence['extractionEvidence']['sha256'] == request['extractionEvidence']['sha256']
                and netlist['sha256'] == extraction['extractedNetlistSha256'] == request['extractedNetlist']['sha256'],
                'Different DFF RC extraction')
        source = request['gds']
        if source['sha256'] != extraction['gdsSha256']:
            source = read(checked(evidence['extractionGeometry']))['source']
        require(source['sha256'] == extraction['gdsSha256'], 'Missing extracted layout')
        with TemporaryDirectory() as scratch:
            audit = Path(scratch)/'geometry.json'
            subprocess.run(['klayout','-b','-r',str(Path(__file__).with_name('m02_compare_row_layouts.py')),
                            '-rd','source_gds='+str(checked(source)), '-rd','published_gds='+str(published),
                            '-rd','published_master='+master, '-rd','output='+str(audit)],check=True)
            geometry = read(audit)
        require(geometry['source'] == source and geometry['published'] == common, 'Different geometry inputs')
        cells[master] = dict(function=request['function'],workflowId=cell['workflowId'],template=template,
                             extraction=evidence['extractionEvidence'],netlist=netlist,geometry=geometry)
    require(len(cells) == 2 and {c['function'] for c in cells.values()} == {'DFF_SET','DFF_RESET'},
            'Expected both selected DFFs')
    return dict(candidate=selected['candidate'],qualification=ref(web),assembly=assembly_ref,
                selectedLiberty=release['liberty'],commonGds=common,cells=cells)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    save(args.output,verify(args.qualification.resolve()))

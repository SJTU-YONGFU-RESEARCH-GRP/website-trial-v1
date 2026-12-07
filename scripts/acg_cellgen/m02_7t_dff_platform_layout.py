"""Replay the platform retained-layout and LEF stages on a measured 7T DFF."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from dff_producer_request import ref, verify
import m02_7t_latch_assembly_v1 as audit


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('char_base',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    base=json.loads(args.char_base.read_text())
    verify(base)
    out=args.out.resolve()
    out.mkdir()
    master=base['master']
    abstract=Path(base['lef']['path']).parent
    lef=json.loads((abstract/'request.json').read_text())
    annotated=Path(lef['netlist'])
    if ref(annotated)['sha256']!=json.loads(Path(base['lefEvidence']['path']).read_text())['netlistSha256']:
        raise ValueError('pin annotation differs from measured LEF input')
    lines=annotated.read_bytes().splitlines(keepends=True)
    stripped=[line for line in lines if not line.startswith(b'*.PININFO ')]
    if len(lines)!=len(stripped)+1 or b''.join(stripped)!=Path(base['netlist']['path']).read_bytes():
        raise ValueError('LEF pin annotation changes the measured schematic')
    cell=dict(master=master,subckt=master,netlist=ref(annotated),gds=base['gds'],lef=base['lef'],
              lefEvidence=base['lefEvidence'],pv=base['pvSummary'],pex=base['extractedNetlist'],
              extractionEvidence=base['extractionEvidence'])
    request=dict(schemaVersion='acg.retained-layout-generation.v1',request=base['sourceProvenance']['physical'],cell=cell)
    audit.put(out/'request.json',request)
    source=Path('/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/tools/publish-normalized-layout.py')
    original=source.read_text()
    note=' (task-42 normalized cell GDS: outline layer 235/4 removed, source translated by -composite origin)'
    if original.count(note)!=1: raise ValueError('unexpected retained publisher')
    producer=out/'publish-layout.py'
    producer.write_text(original.replace(note,''))
    log=subprocess.run([sys.executable,str(producer),'--input',str(out/'request.json'),'--output',str(out/'generated')],
                       capture_output=True,text=True,check=True,timeout=45)
    generated=json.loads(log.stdout)
    verify(generated)
    if generated['gds']['sha256']!=base['gds']['sha256']: raise ValueError('published GDS differs')
    lef.update(gds=generated['gds']['path'],manifest=generated['manifest']['path'],lef=str(out/'cell.lef'),
               evidence=str(out/'lef-evidence.json'))
    audit.put(out/'lef-request.json',lef)
    audit.run(out,'lef',['/usr/bin/klayout','-b','-r',str(audit.HERE/'lef_writer.py'),'-rd','request='+str(out/'lef-request.json')],45)
    if ref(out/'cell.lef')['sha256']!=base['lef']['sha256']: raise ValueError('regenerated LEF differs')
    audit.put(out/'receipt.json',dict(status='PASS',publisher=ref(producer),publisherSource=ref(source),
              request=ref(out/'request.json'),sourceSchematic=base['netlist'],annotatedSchematic=ref(annotated),
              generation=generated,lef=ref(out/'cell.lef'),evidence=ref(out/'lef-evidence.json')))


if __name__=='__main__':
    main()

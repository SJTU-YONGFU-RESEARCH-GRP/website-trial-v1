"""Materialize a routed quarter-nanometre GDS already verified against its LEF and schematic."""
import argparse
import hashlib
import json
import re
from pathlib import Path

def content(ref):
    data = Path(ref['path']).read_bytes()
    if hashlib.sha256(data).hexdigest() != ref['sha256']:
        raise ValueError('Changed source: ' + ref['path'])
    return data

def materialize(request, output):
    if request['schemaVersion'] != 'acg.retained-layout-generation.v1':
        raise ValueError('Unknown layout request')
    cell = request['cell']
    top = cell['master']
    sources = {key: content(cell[key]) for key in ('netlist','gds','lef','lefEvidence','pv','pex','extractionEvidence')}
    lef, pv, extraction = [json.loads(sources[k]) for k in ('lefEvidence','pv','extractionEvidence')]
    manifest = json.loads(content(request['routedManifest']))
    if not (re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',top)
            and manifest['topcell']==lef['topcell']==top and manifest['mode']=='routed'
            and lef['subckt']==cell['subckt'] and lef['dbuUm']=='0.00025'
            and lef['manifestSha256']==request['routedManifest']['sha256']
            and lef['netlistSha256']==cell['netlist']['sha256']
            and lef['lefSha256']==cell['lef']['sha256']
            and lef['gdsSha256']==extraction['gdsSha256']==cell['gds']['sha256']
            and re.search(r'^\s*\.subckt\s+'+re.escape(cell['subckt'])+r'\s',sources['netlist'].decode(),re.I|re.M)
            and sources['gds'][:4]==bytes.fromhex('00060002')
            and pv['pass'] is True and pv['gds_hash']=='sha256:'+cell['gds']['sha256']
            and pv['source_netlist_hash']=='sha256:'+cell['netlist']['sha256']
            and extraction['status']=='PASS' and extraction['extractionScope']=='parasitic-rc'
            and extraction['extractedNetlistSha256']==cell['pex']['sha256']):
        raise ValueError('Layout evidence differs from declared geometry or circuit')
    manifest.update(gdsSha256=cell['gds']['sha256'],provenance=dict(nativeGeneration=False,
                    producerSchema='acg.retained-layout.v1',sources=cell))
    verification=dict(schemaVersion='acg.retained-layout-verification.v1',master=top,subckt=cell['subckt'],
                      hard_gate_pass=True,nativeGeneration=False,
                      audits=dict(gdsHeaderValid=True,netlistDeclaresSubckt=True,pvPass=True,
                                 lefEvidenceSubcktMatches=True,extractionScopeParasiticRcPass=True),
                      limitations=['Published the exact previously measured layout.'])
    output.mkdir()
    (output/'route').mkdir()
    (output/'gds').mkdir()
    (output/'gds'/f'{top}.gds').write_bytes(sources['gds'])
    for suffix,obj in [('lvs1_manifest',manifest),('verification',verification)]:
        (output/'route'/f'{top}.{suffix}.json').write_text(json.dumps(obj,indent=2)+'\n')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    materialize(json.loads(args.input.read_bytes()),args.output)

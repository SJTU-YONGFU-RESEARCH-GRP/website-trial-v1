"""Bind a platform NFET variant to the richer extracted-DFF model closure."""
import argparse
import json
from decimal import Decimal
from pathlib import Path

import model_variant as writer
from dff_producer_request import build, ref, require, sha, verify


def prepare(base, manifest, expected_digest, coordinate, out, *, resume=False):
    require(sha(manifest) == expected_digest, 'platform manifest hash mismatch')
    variant = json.loads(manifest.read_bytes())
    scale = Decimal(str(variant['scale']))
    require(scale.is_finite() and scale == coordinate and Decimal('.95') <= scale <= Decimal('1.05') and scale != 1, 'wrong variant scale')
    require(variant['schemaVersion']=='acg.sky130.nfet-vth0-variant.v1' and variant['writerSha256']==sha(writer.__file__), 'unexpected writer')
    records = variant['files']
    require(writer.sha(json.dumps(records,sort_keys=True,separators=(',',':')).encode())==variant['closureSha256'], 'closure digest mismatch')
    for record in records:
        path = manifest.parent / writer.safe_name(record['path'])
        require(sha(path)==record['sha256'], 'archived variant file differs')
    target, = [r for r in records if r['path']==writer.TARGET]
    require(all(r['sha256']==r['sourceSha256'] for r in records if r!=target), 'unexpected model change')
    published = (manifest.parent/writer.TARGET).read_bytes().splitlines(keepends=True)
    sources = json.loads(base.read_bytes())
    verify(sources)
    require(sources['timingSource']=='measured-on-source' and not sources.get('timingEvidence') and not sources.get('leakageEvidence'), 'need unmeasured source request')
    source, = [r for r in sources['models'] if Path(r['path']).name==Path(writer.TARGET).name]
    altered, patches = writer.rewrite_models(Path(source['path']).read_bytes(),scale)
    require(len(patches)==len(variant['patches'])==variant['binCount']==180, 'wrong bin count')
    for local, remote in zip(patches, variant['patches']):
        require(all(local[k]==remote[k] for k in local if k!='line'), 'variant/model threshold disagreement')
        require(writer.sha(published[remote['line']-1])==local['outputLineSha256'], 'exported model differs from patch')
    entry = sources['modelEntry']
    wrapper = Path(entry['path']).read_text()
    includes = [writer.INCLUDE.fullmatch(line).group(1) for line in wrapper.splitlines() if line.strip().lower().startswith('.include')]
    require(sorted(includes)==sorted(r['path'] for r in sources['models'] if r!=entry), 'functional model closure incomplete')
    old = '"' + source['path'] + '"'
    require(wrapper.count(old)==1, 'ambiguous NFET include')
    out.mkdir(exist_ok=resume)
    def materialize(path, content):
        if resume and path.is_file():
            require(path.read_bytes()==content, 'existing variant input differs: '+str(path))
        else:
            with path.open('xb') as stream:
                stream.write(content)
    changed = out/Path(writer.TARGET).name
    materialize(changed,altered)
    new_entry = out/'models.spice'
    materialize(new_entry,wrapper.replace(old,'"'+str(changed)+'"').encode())
    sources['models'] = [ref(changed) if r==source else ref(new_entry) if r==entry else r for r in sources['models']]
    sources['modelEntry'] = ref(new_entry)
    sources['sourceProvenance']['thresholdVariant'] = dict(scale=str(scale),platformManifest=ref(manifest),
        sourceRequest=ref(base),selectedOrdinaryNfet=ref(changed),validatedBinCount=len(patches),
        scope=('Sample model for timing and leakage; positive and negative functional evidence bound to this point.'
               if sources['sourceProvenance'].get('sampledFunctionalControls') else
               'Timing and leakage remeasured on the selected NFET variant; functional controls retained from nominal validation.'))
    request = out/'request.base.json'
    if resume and request.is_file():
        require(json.loads(request.read_bytes())==sources,'existing base request differs from reconstructed sample')
        verify(sources)
    else:
        build(sources,request)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base',type=Path)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('expected_sha256')
    parser.add_argument('scale',type=Decimal)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    prepare(args.base.resolve(),args.manifest.resolve(),args.expected_sha256,args.scale,args.out.resolve())

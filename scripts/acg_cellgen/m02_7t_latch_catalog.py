"""Add the verified 7T latch to a fresh copy of the two-DFF research catalog."""
import argparse
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref, save, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['source', 'layout', 'request', 'producer', 'out']:
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    layout, request, producer, out = (p.resolve() for p in (args.layout, args.request, args.producer, args.out))
    manifest = read(producer/'manifest.json')
    if manifest['inputRequest']['sha256'] != ref(request)['sha256']:
        raise ValueError('producer request mismatch')
    result = load(manifest['outputs']['result'])
    if result['status'] != 'SCOPED_DIAGNOSTIC_LIBERTY_READY' or result['missing']:
        raise ValueError('missing measured latch records')
    verify(manifest)
    catalog = read(args.source/'experimental-catalog.json')
    recipe = read(args.source/'recipe.json')
    entries = {e['height']:e for e in catalog['cells'] if e['function']=='LATCH_N'}
    target = entries[7]
    if target['config'] is not None:
        raise ValueError('7T latch already bound')
    cfg = load(entries[9]['config'])
    generation = read(layout/'request.json')
    cell = generation['cell']
    if any(manifest['layout'][k] != cell[k] for k in ('netlist','gds','lef')) or manifest['extraction']['extractedNetlist'] != cell['pex']:
        raise ValueError('latch physical and measured inputs differ')
    out.mkdir()
    work = out/target['id']
    work.mkdir()
    meta = dict(master=cell['master'],subckt=cell['subckt'],height=7,charCategory='transparent-latch')
    cfg['cell'] = dict(cell, **dict(height=7,charCategory='transparent-latch',liberty=manifest['outputs']['liberty']))
    profile = load(cfg['nativeProfile'])
    profile.update(cell=meta, sourceHashes={k:v['sha256'] for k,v in cfg['cell'].items() if isinstance(v,dict)},
                   note='Measured 7T single-row latch, nominal diagnostic scope.')
    cfg['nativeProfile'] = save(work/'layout-profile.json', profile)
    writer_request = read(layout/'lef-request.json')
    lef = load(cfg['assets']['lefProfile'])
    lef.update({k:writer_request[k] for k in ('subckt','pins','siteHeightNm','siteWidthNm','rowCount')})
    lef['scope'] = 'provisional research SITE for a 7T composed single-row latch.'
    cfg['assets'].update(lefProfile=save(work/'lef-profile.json',lef),lefLayerMap=ref(Path(writer_request['layerMap'])),
                         lefCompositeBoundary=ref(Path(writer_request['compositeBoundary'])))
    cfg['layoutGeneration']['request'] = ref(layout/'request.json')
    cfg['charRuntime']['bridgeTemplate'] = ref(request)
    cfg['limitations'] = result['limitations']
    cfg['provenance'] = save(work/'provenance.json',dict(measurements=ref(producer/'manifest.json'),
                                                        publication=ref(layout/'receipt.json')))
    target.update(config=save(work/'config.json',cfg), master=cell['master'], subckt=cell['subckt'],generationSource='retained-layout')
    del target['sourceAbsenceReason']
    target['charSemantics']['producer'] = cfg['charRuntime']['latchProducer']
    for group in recipe['groups']:
        for label,point in group['points'].items():
            if label.startswith('h7-'):
                point['settings']['nativeProfiles'][cfg['nativeProfile']['sha256']] = cfg['nativeProfile']
    save(out/'experimental-catalog.json',catalog)
    save(out/'recipe.json',recipe)


if __name__ == '__main__':
    main()

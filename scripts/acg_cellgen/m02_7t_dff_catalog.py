"""Add measured 7T DFF entries to a fresh catalog snapshot for platform replay."""
import argparse
import json
from pathlib import Path
from dff_producer_request import ref, verify


def read(p):
    return json.loads(Path(p).read_text())


def load(binding):
    verify(binding)
    return read(binding['path'])


def save(path, value):
    path.write_text(json.dumps(value,indent=2)+'\n')
    return ref(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('measured',nargs='+',type=Path)
    args=parser.parse_args()
    source=args.catalog.resolve()
    out=args.out.resolve()
    out.mkdir()
    catalog=read(source/'experimental-catalog.json')
    recipe=read(source/'recipe.json')
    entries={(v['height'],v['function']):v for v in catalog['cells']}
    for measured in args.measured:
        measured=measured.resolve()
        base=read(measured/'request.json')
        verify(base)
        producer=read(measured/'producer/result.json')
        if not producer.get('accepted') or producer.get('master',base['master'])!=base['master']:
            raise ValueError('need accepted measured result')
        kind=base['function']
        entry=entries[7,kind]
        if entry['config'] is not None: raise ValueError('entry already configured')
        legacy=entries[9,kind]
        cfg=load(legacy['config'])
        spec=Path(base['gds']['path']).parent.name
        published=read(measured.parent/(spec+'-platform')/'receipt.json')
        verify(published)
        generation=load(published['request'])
        cell=generation['cell']
        if (cell['gds']!=base['gds'] or cell['pex']!=base['extractedNetlist'] or
                published['sourceSchematic']!=base['netlist'] or published['annotatedSchematic']!=cell['netlist']):
            raise ValueError('characterized and platform physical sources differ')
        work=out/entry['id']
        work.mkdir()
        master=base['master']
        meta=dict(master=master,subckt=master,height=7,charCategory='sequential')
        cfg['cell']=dict(cell,**dict(height=7,charCategory='sequential',liberty=ref(measured/'producer/candidate.lib')))
        hashes={k:v['sha256'] for k,v in cfg['cell'].items() if isinstance(v,dict)}
        profile=load(cfg['nativeProfile'])
        profile.update(cell=meta,sourceHashes=hashes,note='Declared source-bound single-row 7T DFF.')
        cfg['nativeProfile']=save(work/'layout-profile.json',profile)
        abstract=Path(cell['lef']['path']).parent
        lf=load(cfg['assets']['lefProfile'])
        lf.update(subckt=master,siteHeightNm=2100,scope='provisional research SITE for a 7T composed single-row cell.')
        cfg['assets'].update(lefProfile=save(work/'lef-profile.json',lf),lefLayerMap=ref(abstract/'layer-map.json'),
                             lefCompositeBoundary=ref(abstract/'boundary.json'))
        cfg['layoutGeneration']=dict(producer=published['publisher'],request=published['request'])
        cfg['charRuntime'].update(bridgeTemplate=ref(measured/'request.json'))
        cfg['limitations']=['Declared research 7T single-row layout with nominal measured timing and leakage.']
        cfg['provenance']=save(work/'provenance.json',dict(physical=base['sourceProvenance'],publication=published,
                               characterization=ref(measured/'producer/result.json')))
        entry.update(config=save(work/'config.json',cfg),generationSource='retained-layout',master=master,subckt=master)
        del entry['sourceAbsenceReason']
        entry['charSemantics']['producer']=cfg['charRuntime']['sequentialProducer']
        for group in recipe['groups']:
            for name,point in group['points'].items():
                if name.startswith('h7-'):
                    point['settings']['nativeProfiles'][cfg['nativeProfile']['sha256']]=cfg['nativeProfile']
    save(out/'experimental-catalog.json',catalog)
    save(out/'recipe.json',recipe)


if __name__=='__main__':
    main()

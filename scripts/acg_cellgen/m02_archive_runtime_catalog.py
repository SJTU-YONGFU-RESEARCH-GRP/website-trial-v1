"""Pin archived, byte-identical helper paths for an isolated research catalog."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import read, load, ref, save
from m02_ibex_finish_from_floorplan import checked
from dff_producer import require


def reuse_inventory(runtime, source_file):
    """Accept an existing archive only if the original inventory differs solely in helper paths."""
    record = read(source_file)
    require(runtime['charInventory']==record['source'], 'Original runtime inventory differs')
    expected = load(record['source'])
    seen = set()
    for binding in record['archives']:
        archive = checked(binding)
        helper, = [item for item in expected['helpers'] if Path(item['path']).name==archive.name]
        require(archive.name not in seen and helper['symlinkTarget'] is None and
                binding['sha256']==helper['sha256'] and not archive.is_symlink()
                and archive.stat().st_size==helper['sizeBytes'], 'Runtime helper archive differs')
        seen.add(archive.name)
        helper.update(path=str(archive),resolvedPath=str(archive.resolve(strict=True)))
    require(load(record['inventory'])==expected, 'Archived runtime changed beyond helper locations')
    return record['inventory']


def pin_pex_driver(runtime, destination):
    """Relocate only the original observed adapter to the configured, byte-identical archive."""
    inventory = load(runtime['pexInventory'])
    archive = checked(runtime['pexDriver'])
    tree = inventory['trees']['pexAdapterSources']
    helper, = inventory['helpers']
    member, = tree['files']
    if (member != helper or set(tree) != {'root', 'files'} or helper['symlinkTarget'] is not None
            or helper['path'] != helper['resolvedPath'] or Path(helper['path']).parent != Path(tree['root'])
            or archive.name != Path(helper['path']).name or archive.resolve(strict=True) != archive
            or archive.stat().st_size != helper['sizeBytes'] or runtime['pexDriver']['sha256'] != helper['sha256']):
        raise ValueError('Archived PEX adapter differs from the observed helper')
    tree['root'] = str(archive.parent)
    for file in (member, helper):
        file.update(path=str(archive), resolvedPath=str(archive))
    runtime['pexInventory'] = save(destination, inventory)


def prepare(source, cell, archives, out, *, same_inventory=False):
    catalog = read(source/'experimental-catalog.json')
    row, = [r for r in catalog['cells'] if r['id']==cell]
    config = load(row['config'])
    runtime = config['charRuntime']
    original = runtime['charInventory']
    inventory = load(original)
    for archive in archives:
        helper, = [h for h in inventory['helpers'] if Path(h['path']).name==archive.name]
        require(archive.is_absolute() and not archive.is_symlink() and helper['symlinkTarget'] is None
                and archive.stat().st_size==helper['sizeBytes'] and ref(archive)['sha256']==helper['sha256'],
                'Archive differs from pinned helper')
        helper.update(path=str(archive),resolvedPath=str(archive.resolve(strict=True)))
    require(not out.exists(),'Output catalog already exists')
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage=Path(tmp)/'catalog'
        stage.mkdir()
        inv=stage/'char-inventory.json'
        save(inv,inventory)
        with (stage/'runtime-check.json').open('w') as stream:
            subprocess.run([runtime['charInterpreter'],checked(runtime['runtimeVerifier']),'--inventory',inv,
                            '--sha256',ref(inv)['sha256']],check=True,stdout=stream,timeout=180)
        proof=read(stage/'runtime-check.json')
        require(proof['accepted'] and not proof['issues'] and proof['inventorySha256']==ref(inv)['sha256'],
                'Archived runtime did not pass full verification')
        def final(p):
            return dict(ref(p),path=str(out/p.name))
        members = catalog['cells'] if same_inventory else [row]
        sources = {}
        for member in members:
            cfg = load(member['config'])
            binding = cfg.get('charRuntime', {})
            if binding.get('charInventory') != original:
                continue
            require(all(binding[k]==runtime[k] for k in ('runtimeVerifier','charInterpreter')),
                    'Catalog cells use different runtime verifiers')
            sources[member['id']] = member['config']
            binding['charInventory'] = final(inv)
            target = stage/(member['id']+'.json')
            require(target.parent==stage and not target.exists(), 'Duplicate or invalid catalog cell')
            save(target,cfg)
            member['config'] = final(target)
        save(stage/'experimental-catalog.json',catalog)
        (stage/'recipe.json').write_bytes((source/'recipe.json').read_bytes())
        save(stage/'runtime-source.json',dict(source=original,archives=[ref(p) for p in archives],
             sourceCatalog=ref(source/'experimental-catalog.json'),sourceConfig=sources[cell],sourceConfigs=sources,inventory=final(inv)))
        stage.rename(out)


def carry_publication_runtime(base, publications):
    """Preserve a verified archived runtime when combining published cell requests."""
    selected = read(base/'experimental-catalog.json')['cells']
    for directory in publications:
        preparation = directory/'preparation.json'
        if not preparation.is_file():
            continue
        source = checked(read(preparation)['identity']['catalog'])
        archive = source.parent/'runtime-source.json'
        if not archive.is_file():
            continue
        record = read(archive)
        master = read(directory/'request.json')['master']
        source_cell, = [row for row in read(source)['cells'] if row['master']==master]
        binding = load(source_cell['config'])['charRuntime']['charInventory']
        require(binding==record['inventory'], 'Published cell references another archived inventory')
        checked(binding)
        cell, = [row for row in selected if row['id']==source_cell['id']]
        before = load(cell['config'])['charRuntime']['charInventory']
        if before==binding or before['sha256']==binding['sha256']:
            continue
        require(before==record['source'], 'Merged catalog uses a different base runtime')
        dest = base.parent/('runtime-'+cell['id'])
        prepare(base,cell['id'],[checked(x) for x in record['archives']],dest,same_inventory=True)
        merged = read(dest/'runtime-source.json')
        require(merged['inventory']['sha256']==binding['sha256'], 'Archived inventory was not reproduced')
        base = dest
        selected = read(base/'experimental-catalog.json')['cells']
    return base


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog',type=Path)
    parser.add_argument('cell')
    parser.add_argument('output',type=Path)
    parser.add_argument('archives',nargs='+',type=Path)
    parser.add_argument('--same-inventory',action='store_true',help='Bind every catalog cell sharing the original verified inventory')
    args=parser.parse_args()
    prepare(args.catalog.resolve(),args.cell,[p.absolute() for p in args.archives],args.output.resolve(),same_inventory=args.same_inventory)

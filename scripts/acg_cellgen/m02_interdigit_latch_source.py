"""Assemble and exercise the sampled negative-enable latch before detailed layout."""
from collections import Counter
import argparse
import fcntl
import re
from pathlib import Path
import model_variant
from m02_7t_fold_inverter_measure import check_latch_function, verify_derived_inverter
from m02_7t_latch_assembly_v1 import flat_spice, GATES
from m02_buffer_placement import checked, load, read, ref, save
from m02_interdigit_inverter_layout import ensure


def prepare(campaign, point):
    design_file=campaign/'sampled-cell-identities.json'
    design=read(design_file)
    variables,=[r['variables'] for r in design['points'] if r['pointId']==point]
    path=ensure(campaign,point,True)
    route=read(path)
    physical=load(route['source'])
    plan=load(physical['plan'])
    _,donor=verify_derived_inverter(path.parent,design_file,design,variables,route,physical,plan)
    inv=load(plan['inverter'])
    nand=load(inv['route'])
    parents={}
    for kind,card,netlist in [('inv',physical,inv['reference']),('nand',nand,inv['source'])]:
        pv=load(card['pv'])
        if pv['source_netlist_hash']!='sha256:'+netlist['sha256'] or not pv['pass']:
            raise ValueError('Latch primitive has no matching verified schematic')
        checked(netlist)
        parents[kind]=dict(gds=card['gds'],pv=card['pv'],lef=card['lef'],netlist=netlist,
                           lefEvidence=card['lefEvidence'])
    master='m02_interdigit_latch_n'
    spice=flat_spice(master,checked(parents['inv']['netlist']),checked(parents['nand']['netlist']))
    # Convert the SI suffixes on the ACG transistor dimensions for this scale=1u model.
    simulation,dimensions=re.subn(r'\b([wl]=[0-9.]+)u\b',r'\1',spice,flags=re.I)
    elements=[line.split()[0] for line in spice.splitlines() if line.startswith('X')]
    if len(set(elements))!=40 or len(elements)!=40 or dimensions!=80:
        raise ValueError('Expected one eight-device inverter and four eight-device NANDs')
    entry,=[c for c in load(design['catalog'])['cells'] if (c['height'],c['function'])==(variables['cell_height_tracks'],'LATCH_N')]
    assets=load(entry['config'])['assets']
    source=checked(assets['modelEntry'])
    folder=path.parent/'latch-source'/point
    folder.mkdir(exist_ok=True,parents=True)
    with (folder/'simulation.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if ref(Path(model_variant.__file__))['sha256']!=assets['modelVariant']['sha256']:
            raise ValueError('Model variant writer differs from catalog')
        model=folder/'model'
        if not model.exists():
            model_variant.create(source.parent,checked(assets['modelInventory']),assets['modelInventory']['sha256'],
                                 str(variables['vth0Scale']),model)
        manifest=read(model/'variant-manifest.json')
        if manifest['scale']!=str(variables['vth0Scale']) or manifest['sourceInventorySha256']!=assets['modelInventory']['sha256']:
            raise ValueError('Wrong model selection for latch')
        for item in manifest['files']:
            checked(dict(path=str(model/item['path']),sha256=item['sha256']))
        if '.option scale=1u' not in (model/source.name).read_text().lower():
            raise ValueError('Model dimensional scaling differs')
        for name,data in [('cell.sp',spice),('simulation.sp',simulation)]:
            target=folder/name
            if target.exists() and target.read_text()!=data: raise ValueError('Archived latch circuit changed')
            if not target.exists(): target.write_text(data)
        receipt=dict(point=point,variables=variables,design=ref(design_file),modelManifest=ref(model/'variant-manifest.json'),
                     model=ref(model/source.name),parents=parents,instances=GATES,mosCount=len(elements),master=master,
                     ports=['D','GATE_N','Q','VDD','VSS'],netlist=ref(folder/'simulation.sp'),reference=ref(folder/'cell.sp'),
                     parentRoutes=dict(inv=ref(path),nand=ref(donor/'route.json')))
        save(folder/'schematic-latch.json',receipt)
        check_latch_function(folder,receipt,schematic=True)
        return folder/'functional.json'


def record_route_diagnostics(work):
    report=work/'route-drc.rpt'
    status=work/'route.status.json'
    files={name:ref(work/name) for name in ('route.tcl','plan.json','route.status.json','route.log',
           'route-drc.rpt','routed.odb','routed.def') if (work/name).is_file()}
    types=Counter()
    layers=Counter()
    sources=Counter()
    if report.is_file():
        for line in report.read_text().splitlines():
            line=line.strip()
            if line.startswith('violation type: '): types[line.split(': ',1)[1]]+=1
            elif line.startswith('srcs: '): sources[' '.join(sorted(line.split()[1:]))]+=1
            elif line.startswith('bbox = ') and ' on Layer ' in line: layers[line.rsplit(' on Layer ',1)[1]]+=1
    result=dict(files=files,types=dict(types),layers=dict(layers),sources=dict(sources),
                markerCount=sum(types.values()),reportPresent=report.is_file(),
                routeExitCode=read(status)['exitCode'] if status.is_file() else None)
    save(work/'route-diagnostics.json',result)
    return result


def route_latch(campaign,point,function="LATCH_N",placement_only=False):
    from tempfile import mkdtemp
    from m02_7t_latch_assembly_v1 import prepare as prepare_layout, run, OR, PLATFORM, checked_work
    from m02_sampled_cell_wire_bounds import verify as verify_bounds
    if function=='LATCH_N':
        result=prepare(campaign,point)
        sample=load(read(result)['inputs']['schematic'])
        subdir='latch-layout'
    else:
        from m02_interdigit_dff_source import verify
        result=verify(campaign,point,function)
        dff=load(read(result)['inputs']['schematic'])
        sample=dict(load(dff['source']),**dff)
        subdir=function.lower()+'-layout'
    base=checked(sample['parentRoutes']['inv']).parent/subdir
    base.mkdir(exist_ok=True)
    with (base/'route.lock').open('a') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        recipe=dict(parentRoutes=sample['parentRoutes'],sourceSha256=sample['reference']['sha256'],
                    height=sample['variables']['cell_height_tracks'],
                    tools=[ref(path) for path in (Path(verify_bounds.__code__.co_filename).resolve(),Path(__file__).resolve(),Path(prepare_layout.__code__.co_filename).resolve(),
                           OR,PLATFORM/'lef/sky130_fd_sc_hd.tlef',PLATFORM/'make_tracks.tcl')])
        ready_work=None
        if function!='LATCH_N':
            recipe['tools'].append(ref(Path(verify.__code__.co_filename).resolve()))
            for path in sorted(base.glob('attempt-*/placement.json')):
                prior=read(path)
                if prior['recipe']!=recipe: continue
                checked_work(path.parent)
                for key in ('database','readback','plan'): checked(prior[key])
                if placement_only: return path
                if not (path.parent/'route.log').exists(): ready_work=path.parent
        for path in ([] if placement_only else sorted(base.glob('attempt-*/detailed-route.json'))):
            record=read(path)
            if record.get('recipe')==recipe and record['parentRoutes']==sample['parentRoutes'] and record['sourceSha256']==sample['reference']['sha256']:
                checked_work(path.parent)
                if 'bounds' not in record: continue
                bounds=load(record['bounds'])
                if bounds['outside'] or bounds['database']!=record['database'] or bounds['plan']!=record['plan']:
                    raise ValueError('Invalid routed boundary receipt')
                checked(record['defFile'])
                checked(record['database'])
                if checked(record['drc']).stat().st_size: raise ValueError('Stored latch route has violations')
                return path
        for path in ([] if placement_only else sorted(base.glob('attempt-*/rejected-route.json'))):
            rejected=read(path)
            if rejected['recipe']!=recipe: continue
            checked_work(path.parent)
            diagnostic=load(rejected['diagnostics'])
            for artifact in diagnostic['files'].values(): checked(artifact)
            bounds=load(rejected['bounds'])
            if bounds['plan']!=diagnostic['files']['plan.json'] or bounds['database']!=diagnostic['files']['routed.odb']:
                raise ValueError('Stored routing rejection has mismatched wire bounds')
            markers=diagnostic['markerCount']
            outside=len(bounds['outside'])
            if diagnostic['routeExitCode']!=0 or not (markers or outside):
                raise ValueError('Stored routing rejection has incomplete evidence')
            raise ValueError(f"Same cell geometry and routing recipe previously produced {markers} violations and {outside} out-of-bounds shapes: {path}")
        if ready_work is not None:
            work=ready_work
        else:
            work=Path(mkdtemp(prefix='attempt-',dir=base))
            cards={}
            inputs={}
            for kind,card in sample['parents'].items():
                abstract=load(card['lefEvidence'])
                boundary=abstract['compositeBoundary']
                if boundary['sourceGdsSha256']!=card['gds']['sha256'] or boundary['sourceOriginDbu']!=[0,0]:
                    raise ValueError('Primitive boundary does not match its physical source')
                nm=float(abstract['dbuUm'])*1000
                children=boundary['parentBoundariesDbu']
                bounds=[round(min(q[0] for q in children)*nm),round(max(q[2] for q in children)*nm)]
                cards[kind]=dict(master=abstract['topcell'],widthNm=round(boundary['sizeDbu'][0]*nm),
                                 railStartNm=bounds[0],railEndNm=bounds[1],
                                 padCentersNm=load(sample['parentRoutes'][kind])['coveredCentersNm'])
                folder=work/kind
                folder.mkdir()
                (folder/(kind+'.lef')).symlink_to(checked(card['lef']))
                for binding in card.values(): inputs[str(checked(binding))]=binding['sha256']
            inputs[str(checked(sample['reference']))]=sample['reference']['sha256']
            save(work/'cards.json',cards)
            inputs[str(work/'cards.json')]=ref(work/'cards.json')['sha256']
            save(work/'inputs.json',dict(refs=inputs,parentRoutes=sample['parentRoutes']))
            prepare_layout(work,sample)
            if function!='LATCH_N':
                from m02_interdigit_dff_source import check_placement
                placement=check_placement(work,recipe,sample)
                if placement_only: return placement
        try:
            run(work,'route',[str(OR),'-no_init','-exit',str(work/'route.tcl')],180,16)
        finally:
            record_route_diagnostics(work)
        checked_work(work)
        bounds=verify_bounds(work,OR,run)
        report=work/'route-drc.rpt'
        diagnostic=work/'route-diagnostics.json'
        markers=read(diagnostic)['markerCount']
        if report.stat().st_size and not markers:
            raise ValueError('Unrecognized nonempty detailed routing report: '+str(report))
        outside=len(bounds['outside'])
        if markers or outside:
            save(work/'rejected-route.json',dict(recipe=recipe,diagnostics=ref(diagnostic),bounds=ref(work/'wire-bounds.json')))
            raise ValueError(f'Detailed route has {markers} violations and {outside} out-of-bounds shapes: {work}')
        record=dict(recipe=recipe,bounds=ref(work/'wire-bounds.json'),parentRoutes=sample['parentRoutes'],sourceSha256=sample['reference']['sha256'],
                    plan=ref(work/'plan.json'),database=ref(work/'routed.odb'),
                    drc=ref(report),defFile=ref(work/'routed.def'))
        save(work/'detailed-route.json',record)
        return work/'detailed-route.json'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('--route',action='store_true')
    args=parser.parse_args()
    print((route_latch if args.route else prepare)(args.campaign.resolve(),args.point))

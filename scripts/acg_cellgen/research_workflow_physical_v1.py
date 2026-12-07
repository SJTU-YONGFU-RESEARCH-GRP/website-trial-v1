"""Read-only workflow PV/LEF coverage. Registry is server-owned, never candidate authority.
No simulator, layout tool or new process certificate is required by this parser.
"""
import importlib
import re
from pathlib import Path
import xml.etree.ElementTree as ET
from research_admission import checked, read_json, exact

class MissingPhysical(ValueError):
    pass

SOURCES = {'geometry':'research_workflow_physical_v1.py','gds':'common_gds_assembly.py',
           'gdsInputs':'physical_bringup_prepare.py','resolver':'support_role_resolver.py'}

def modules(refs):
    exact(refs, tuple(SOURCES) + tuple(k for k in ('officialLibrary','supportMacro','sourceFrame','officialGeometry','supportRows','supportReader','supportMembership') if k in refs), 'workflow geometry parser sources')
    if 'officialLibrary' in refs and checked(refs['officialLibrary']) != Path(__file__).resolve().with_name('official_library_source_v1.py'):raise ValueError('unexpected official source parser')
    here=Path(__file__).resolve().parent
    for key,name in SOURCES.items():
        if checked(refs[key]) != here/name:raise ValueError('unexpected geometry parser source')
    gds=importlib.import_module('common_gds_assembly')
    resolver=importlib.import_module('support_role_resolver')
    inputs=importlib.import_module('physical_bringup_prepare')
    for key,module in [('gds',gds),('resolver',resolver),('gdsInputs',inputs)]:
        if Path(module.__file__).resolve()!=here/SOURCES[key]:raise ValueError('foreign geometry parser module')
    return gds,resolver

def same_copy(left,right):
    checked(left);checked(right)
    if left['sha256']!=right['sha256']:raise ValueError('published workflow artifact bytes differ')

def pv_facts(ref, reports, decks, gds_sha, master, ports):
    """Recheck pvRuntime/charInputs summary invariants plus actual DRC XML contents."""
    p=read_json(ref);d=p.get('drc',{});l=p.get('lvs',{});n=l.get('named_ports',{})
    if (p.get('schema_version')!=2 or p.get('pass') is not True or p.get('overall_status')!='PASS'
        or d.get('pass') is not True or d.get('gds_sha256')!=gds_sha
        or p.get('input_sha256',{}).get('/work/input/cell.gds')!=gds_sha
        or p.get('topcell')!=master or d.get('coverage_schema')!='sky130.open-pdk-drc.v2'
        or l.get('pass') is not True or l.get('status')!='PASS' or l.get('exit_code')!=0
        or n.get('pass') is not True or any(n.get(k)!=[] for k in ('missing','extra','disconnected'))
        or type(n.get('expected')) is not list or len(n['expected'])!=len(ports) or set(n['expected'])!=set(ports)):
        raise ValueError('candidate-bound PV summary or named ports differ')
    bindings=l.get('pin_bindings',{})
    if (bindings.get('pass') is not True or bindings.get('policy')!='exact top port correspondence; symmetric alternate mappings fail closed'
        or bindings.get('mismatches')!=[] or type(bindings.get('pairs')) is not list or len(bindings['pairs'])!=len(ports)):
        raise ValueError('exact LVS pin bindings absent')
    for port in ports:
        if sum(type(v) is list and len(v)==3 and type(v[0]) is str and type(v[1]) is str and
               v[0].casefold()==port.casefold()==v[1].casefold() and v[2]=='Match' for v in bindings['pairs'])!=1:
            raise ValueError('LVS pin binding differs')
    if type(d.get('decks')) is not list or len(d['decks'])!=2 or len(reports)!=2 or len(decks)!=2:
        raise ValueError('two PV DRC decks and reports required')
    coverage = {}
    generators = set()
    for item,report,deck,name in zip(d['decks'],reports,decks,('sky130A_mr','sky130A_feol')):
        if (item.get('id')!=name or item.get('status')!='PASS' or item.get('marker_count')!=0
            or item.get('groups')!=['FEOL','BEOL','OFFGRID'] or item.get('deck_sha256')!=deck
            or not re.fullmatch('[a-f0-9]{64}',str(deck)) or item.get('report_sha256')!=report['sha256']):
            raise ValueError('PV DRC report/deck binding differs')
        root=ET.fromstring(checked(report,16*1024*1024).read_bytes())
        if root.tag!='report-database' or root.find('items') is None or root.findall('./items/item'):
            raise ValueError('actual DRC XML is invalid or contains markers')
        categories = [node.findtext('name', '').strip() for node in root.findall('./categories/category')]
        generator = root.findtext('generator', '').strip()
        if root.findtext('top-cell') != master:
            raise ValueError('DRC XML top cell differs: ' + name)
        if not categories or not all(categories):
            raise ValueError('DRC XML has no named rule coverage: ' + name)
        if not generator or generator in generators:
            raise ValueError('Missing or repeated DRC XML generator: ' + name)
        generators.add(generator)
        coverage[name] = {'generator':generator, 'namedCategories':len(set(categories))}
    return {'master':master,'ports':sorted(ports),'drcMarkerCounts':[0,0],'deckSha256':decks,'drcCoverage':coverage}

def selected_geometry(evidence, plan, branch, masters, registry_ref, scope=None):
    """Cover every verified selected master; individual proof does not confer library coverage.

    Official baseline records are administrator-owned fixed sources, distinct
    from workflow-PV records. Neither kind establishes placement/site/PG claims.
    """
    exact(evidence,('kind','records'),'workflow physical request')
    if evidence['kind']!='workflow-physical.v1':raise ValueError('unsupported workflow physical kind')
    ids=evidence['records']
    if type(ids) is not list or not ids or any(type(x) is not str or not x for x in ids) or len(set(ids))!=len(ids):
        raise ValueError('unique physical record IDs required')
    if registry_ref is None:raise MissingPhysical('platform workflow physical registry absent')
    registry=read_json(registry_ref)
    exact(registry,('schemaVersion','parserSources','records'),'workflow physical registry')
    if registry['schemaVersion']!='acg.platform-workflow-physical-registry.v1' or type(registry['records']) is not list:
        raise ValueError('invalid workflow physical registry')
    gds,resolver=modules(registry['parserSources'])
    role_resolution = None
    referenced_masters = None
    records={}
    for item in registry['records']:
        if type(item) is not dict or type(item.get('id')) is not str or not item['id'] or item['id'] in records:
            raise ValueError('duplicate or invalid physical registry ID')
        records[item['id']]=item
    for key in ids:
        if key not in records:raise MissingPhysical('platform physical record absent: '+key)
    selected_gds=plan['common']['gds'];selected_lef=plan['branches'][branch]['lef']
    _,combined,grid,_=gds.parse(checked(selected_gds,128*1024*1024).read_bytes())
    macros=resolver.lef_blocks(checked(selected_lef,64*1024*1024).read_text(),'MACRO')
    wanted=set(masters)
    if len(wanted)!=len(masters) or not wanted or not wanted<=set(macros):raise ValueError('invalid selected master inventory')
    if 'liberty' in plan['branches'][branch]:
        cells=resolver.lib_groups(checked(plan['branches'][branch]['liberty']).read_text(),'cell')
        if not set(cells)<=wanted:raise ValueError('selected Liberty cell omitted from physical coverage')
    retained=[registry_ref,selected_gds,selected_lef];covered=set();proofs=[]
    for key in ids:
        if key not in records:raise MissingPhysical('platform physical record absent: '+key)
        r=records[key]
        base=('id','kind','branch','selectedGds','selectedLef','expected')
        if r.get('kind')=='workflow-pv':exact(r,base+('workflowInputs','workflowId'),'workflow PV record')
        elif r.get('kind')=='official-release-geometry.v1':exact(r,base,'official distributor geometry')
        elif r.get('kind') in ('official-library-provenance.v1','scoped-support-pv.v1'):exact(r,base+('selectedLiberty',),'official baseline record')
        else:raise ValueError('unsupported physical record origin')
        if r['branch']!=branch or r['selectedGds']!=selected_gds or r['selectedLef']!=selected_lef:
            raise ValueError('selected geometry binding differs')
        e=r['expected']
        if r['kind']=='official-release-geometry.v1':
            exact(e,('report',),'official geometry report')
            import m02_official_geometry_source as official_geometry
            if (branch!='reference' or covered or checked(registry['parserSources']['officialGeometry'])!=
                    Path(official_geometry.__file__).resolve() or Path(official_geometry.__file__).resolve()!=
                    Path(__file__).resolve().with_name('m02_official_geometry_source.py')):
                raise ValueError('Invalid official geometry source')
            facts=official_geometry.verify_selected(e['report'],plan,masters)
            covered.update(masters)
            proofs.append({'record':key,'origin':r['kind'],'masters':sorted(masters),'facts':facts})
            retained.append(e['report'])
            continue
        if r['kind']=='scoped-support-pv.v1':
            exact(e,('report',),'support report binding')
            if branch!='treatment' or r['selectedLiberty']!=plan['branches'][branch]['liberty']:
                raise ValueError('Different support library')
            from m02_support_row_sources import verify_selected_reports
            facts=verify_selected_reports(e['report'],plan,registry['parserSources'])
            names=set(facts['masters'])
            if names & covered or not names<=wanted:
                raise ValueError('Unexpected support coverage')
            covered.update(names)
            proofs.append({'record':key,'origin':r['kind'],'masters':sorted(names),'facts':facts})
            retained.append(e['report'])
            continue
        if r['kind']=='workflow-pv':
            exact(e,('master','sourceGds','sourceLef','lefEvidence','pvSummary','drcReports','drcDeckSha256'),'workflow geometry expectation')
            names=[e['master']]
            workflow=read_json(r['workflowInputs'])
            if workflow.get('schemaVersion')!='acg.candidate-workflow-inputs.v1' or not workflow.get('ownerId') or type(workflow.get('cells')) is not list:
                raise ValueError('server-resolved workflow required')
            matches=[c for c in workflow['cells'] if c.get('workflowId')==r['workflowId']]
            if len(matches)!=1:raise ValueError('unique workflow physical cell required')
            cell=matches[0]
            if cell['masterName']!=e['master']:raise ValueError('workflow master differs')
            for name,asset in [('gds','sourceGds'),('lef','sourceLef')]:same_copy(cell[name],e[asset]);retained.append(cell[name])
            for name,asset in [('lefEvidence','lefEvidence'),('pv','pvSummary')]:
                same_copy(cell['evidence'][name],e[asset]);retained.append(cell['evidence'][name])
            if [x['sha256'] for x in cell['evidence']['drcReports']]!=[x['sha256'] for x in e['drcReports']]:raise ValueError('workflow DRC reports differ')
            for ref in cell['evidence']['drcReports']:checked(ref);retained.append(ref)
            lef=read_json(e['lefEvidence'])
            if (lef.get('schemaVersion')!='acg.lef.evidence.v1' or lef.get('topcell')!=e['master']
                or lef.get('gdsSha256')!=e['sourceGds']['sha256'] or lef.get('lefSha256')!=e['sourceLef']['sha256']
                or lef.get('subckt')!=cell['identity']['cellName'] or lef.get('netlistSha256')!=cell['identity']['sourceHashes']['netlist']
                or lef.get('manifestSha256')!=cell['evidence']['generation']['sha256']):raise ValueError('LEF producer binding differs')
            source_macros=resolver.lef_blocks(checked(e['sourceLef']).read_text(),'MACRO')
            if e['master'] not in source_macros:raise ValueError('workflow LEF master absent')
            ports=resolver.lef_blocks(source_macros[e['master']],'PIN')
            if type(lef.get('pinDirections')) is not dict or set(lef['pinDirections'])!=set(ports):raise ValueError('LEF pin inventory differs')
            facts=pv_facts(e['pvSummary'],e['drcReports'],e['drcDeckSha256'],e['sourceGds']['sha256'],e['master'],ports)
            retained.extend([r['workflowInputs'],e['lefEvidence'],e['pvSummary'],*e['drcReports']])
        else:
            exact(e,('masters','sourceGds','sourceLef','sourceLiberty','pdk','condition'),'official baseline expectation');names=e['masters']
            if scope is None or r['selectedLiberty'] != plan['branches'][branch]['liberty']:raise ValueError('official selected library differs')
            from research_admission import official_source, official_cell_copies
            projected={'id':r['id'],'kind':r['kind'],'branch':'reference','selectedLiberty':e['sourceLiberty'],
                       'expected':{k:e[k] for k in ('sourceLiberty','pdk','condition')}}
            proof=official_source(projected,{'branches':{'reference':{'liberty':e['sourceLiberty']}}},'reference',scope,registry['parserSources'])
            selected_cells,source_cells=official_cell_copies(r['selectedLiberty'],e['sourceLiberty'])
            workflow_names={x['expected']['master'] for x in registry['records'] if x.get('kind')=='workflow-pv' and x.get('branch')==branch and x.get('selectedGds')==selected_gds and x.get('selectedLef')==selected_lef}
            for name in names:
                if name in workflow_names or name not in selected_cells or name not in source_cells or selected_cells[name].split()!=source_cells[name].split():raise ValueError('official cell changed or generated master cannot inherit source')
            retained.extend([r['selectedLiberty'],e['sourceLiberty'],e['pdk']['inventory']])
            if type(names) is not list or not names or len(set(names))!=len(names):raise ValueError('unique official baseline masters required')
            facts={'origin':'official-library-provenance','measurementPerformed':False,'masters':names,'source':proof}
        source_refs = e['sourceGds'] if type(e['sourceGds']) is list else [e['sourceGds']]
        if not source_refs:raise ValueError('official GDS sources absent')
        source={};source_grid=None
        for source_ref in source_refs:
            _,part,part_grid,_=gds.parse(checked(source_ref,128*1024*1024).read_bytes())
            if source_grid is not None and part_grid != source_grid:raise ValueError('source GDS grid differs')
            source_grid=part_grid
            for name,body in part.items():
                if name in source and source[name]!=body:raise ValueError('conflicting GDS source structure')
                source[name]=body
        retained.extend(source_refs)
        factor=source_grid/grid
        if factor!=int(factor) or factor<1:raise ValueError('source GDS grid cannot be preserved exactly')
        source_macros=resolver.lef_blocks(checked(e['sourceLef'],64*1024*1024).read_text(),'MACRO')
        for name in names:
            if name not in wanted or name in covered or name not in source or name not in source_macros:raise ValueError('extra/duplicate/missing physical source master')
            pending=[name];closure=set()
            while pending:
                current=pending.pop()
                if current in closure:continue
                if current not in source:raise ValueError('source GDS dependency missing')
                closure.add(current);pending.extend(gds.references(source[current])-closure)
            for current in closure:
                if combined.get(current)==gds.scale_structure(source[current],int(factor)):
                    continue
                frame_ref=registry['parserSources'].get('sourceFrame')
                if (frame_ref is None or r['kind']!='workflow-pv' or branch!='treatment' or
                        current!=name or set(source)!={name} or current not in combined):
                    raise ValueError('common GDS physical structure differs: '+current)
                installed=Path(__file__).resolve().with_name('m02_align_candidate_frames.py')
                if checked(frame_ref)!=installed:
                    raise ValueError('unexpected source frame parser')
                from m02_align_candidate_frames import verify_selected_frame
                if referenced_masters is None:
                    referenced_masters=set().union(*(gds.references(body) for body in combined.values()))
                if current in referenced_masters:
                    raise ValueError('referenced GDS structure cannot change frame: '+current)
                facts['sourceFrame']=verify_selected_frame(source[name],combined[name],source_grid,int(factor),
                                                          lef,macros[name],e['sourceGds']['sha256'])
            if macros[name].split() != source_macros[name].split():
                helper = registry['parserSources'].get('supportMacro')
                if branch != 'treatment' or r['kind'] != 'workflow-pv' or helper is None:
                    raise ValueError('selected LEF macro differs: '+name)
                installed = Path(__file__).resolve().with_name('m02_support_macro_equivalence.py')
                if checked(helper) != installed:
                    raise ValueError('unexpected macro equivalence parser')
                import m02_support_macro_equivalence as equivalence
                if Path(equivalence.__file__).resolve() != installed:
                    raise ValueError('foreign macro equivalence parser')
                if role_resolution is None:
                    tech, lib = plan['common']['technology'], plan['branches'][branch]['liberty']
                    role_resolution = resolver.resolve(checked(tech).read_text(), checked(selected_lef,64*1024*1024).read_text(), checked(lib).read_text())
                    retained.extend([tech,lib])
                roles = [role + ':' + item['pin']
                         for role in ('abc_driver','resize_buffer','cts_buffer','cts_inverter','tie_high','tie_low')
                         for item in role_resolution['roles'][role] if item['cell'] == name]
                facts['supportMacro'] = {'roles':roles, 'containedRails':equivalence.check_macro(source_macros[name],macros[name],roles)}
            covered.add(name)
        proofs.append({'record':key,'origin':r['kind'],'masters':names,'facts':facts})
        retained.append(e['sourceLef'])
    if covered!=wanted:raise MissingPhysical('physical coverage absent: '+','.join(sorted(wanted-covered)))
    for ref in [*retained,*registry['parserSources'].values()]:checked(ref)
    return {'kind':'workflow-physical.v1','masters':sorted(covered),'records':proofs,'registry':registry_ref,
            'scope':'Selected GDS/LEF membership; workflow records require PV, official records verify unchanged source only without new PV or measurement; no site/PDN or unapplied-control inference'}

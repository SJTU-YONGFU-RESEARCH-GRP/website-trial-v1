"""Prepare instance-specific access evidence for a placed, AP-bearing branch.

This adapter does not route or certify a design.  Its inputs are the common
locked per-master map and the actual branch OpenDB.  The existing V2 consumer
must still check the resulting geometry and access points in a fresh process.
"""
import hashlib
import json
import re
import router_access_policy_v2 as v


def vectors(block, policies):
    if not isinstance(policies, dict):
        raise ValueError('per-master policies required')
    found = {}
    for inst in block.getInsts():
        name = inst.getMaster().getName()
        if name not in policies:
            continue
        policy = policies[name]
        count, phase = policy.get('count'), policy.get('phase')
        digest = policy.get('normalizedSha256')
        if type(count) is not int or count not in (1, 2) or type(phase) is not int or phase not in (0, 1) or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('invalid locked access policy: ' + name)
        orient, loc = str(inst.getOrient()), list(inst.getLocation())
        if orient not in ('R0', 'MX') or len(loc) != 2 or any(type(x) is not int for x in loc):
            raise ValueError('unsupported actual instance transform')
        rows = found.setdefault(name, {})
        if inst.getName() in rows:
            raise ValueError('duplicate actual instance')
        rows[inst.getName()] = dict(orientation=orient, bboxLocationNm=loc)
    return {name: dict(schemaVersion='acg.router-access-vector.v2', instances=items,
                       count=policies[name]['count'], phase=policies[name]['phase'],
                       globalGridNm=dict(v.GRID), nativeAccessSha256=policies[name]['normalizedSha256'])
            for name, items in found.items()}


def macro_text(text, name, *, optional=False):
    # Compare the complete macro, including pin geometry and properties; neither
    # branch identity nor a matching name alone proves its physical source.
    lines=text.splitlines(); starts=[i for i,line in enumerate(lines) if line.strip() == 'MACRO '+name]
    if not starts and optional: return None
    if len(starts)!=1: raise ValueError('missing or duplicate LEF macro: '+name)
    start=starts[0]
    ends=[i for i in range(start+1,len(lines)) if lines[i].strip() == 'END '+name]
    if not ends: raise ValueError('unterminated LEF macro: '+name)
    end=ends[0]
    if any(line.strip() == 'PIN '+name for line in lines[start+1:end]):
        raise ValueError('ambiguous LEF macro/pin end: '+name)
    if any(line.strip().startswith('MACRO ') for line in lines[start+1:end]):
        raise ValueError('nested LEF macro')
    return '\n'.join(line.strip() for line in lines[start:end+1] if line.strip())


def applicable_policies(policies, branch_lef, checked):
    from pathlib import Path
    target=Path(checked(branch_lef)).read_text()
    result={}
    for name,policy in policies.items():
        source=Path(checked(policy['lef'])).read_text()
        if macro_text(target,name,optional=True)==macro_text(source,name): result[name]=policy
    return result

def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def annotate_lef(text, policies):
    """Publish exact V2 properties; no guessed pin names or silent overwrites."""
    existing = v.parse_lef_policies(text)
    if any(value['raw'] or value['pins'] for value in existing.values()):
        raise ValueError('source LEF already has router metadata')
    if not set(policies).issubset(existing):
        raise ValueError('selected master missing from LEF')
    if not policies:
        return text
    definition_lines = ('  MACRO ACG_ROUTER_ACCESS_V2 STRING ;\n'
                        '  PIN ACG_ROUTER_PIN_V2 STRING ;\n')
    definitions = 'PROPERTYDEFINITIONS\n' + definition_lines + 'END PROPERTYDEFINITIONS\n'
    out, macro, pin, seen = [], None, None, {}
    has_definitions = any(line.strip() == 'PROPERTYDEFINITIONS' for line in text.splitlines())
    if sum(line.strip() == 'PROPERTYDEFINITIONS' for line in text.splitlines()) > 1:
        raise ValueError('ambiguous LEF property definitions')
    inserted = False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if has_definitions and stripped == 'END PROPERTYDEFINITIONS':
            out.append(definition_lines); inserted = True
        match = re.fullmatch(r'MACRO ([^\s;]+)', stripped)
        if match:
            if not inserted:
                if has_definitions: raise ValueError('property definitions must precede macros')
                out.append(definitions); inserted = True
            macro = match.group(1); pin = None
            out.append(line)
            if macro in policies:
                value = policies[macro]
                v.decode_policy(v.encode_policy(value))
                out.append('  PROPERTY ACG_ROUTER_ACCESS_V2 "' + v.encode_policy(value) + '" ;\n')
                seen[macro] = set()
            continue
        match = re.fullmatch(r'PIN ([^\s;]+)', stripped)
        if macro and match:
            pin = match.group(1); out.append(line)
            if macro in policies and pin in policies[macro]['signalPins']:
                if pin in seen[macro]:
                    raise ValueError('duplicate signal pin')
                seen[macro].add(pin)
                out.append('    PROPERTY ACG_ROUTER_PIN_V2 "signal" ;\n')
            continue
        if macro and stripped == 'END ' + (pin or macro):
            if pin is not None: pin = None
            else: macro = None
        out.append(line)
    if any(seen.get(name) != set(policy['signalPins']) for name, policy in policies.items()):
        raise ValueError('signal pin inventory differs from LEF')
    result = ''.join(out)
    if hashlib.sha256(v.unannotated_lef(result).encode()).hexdigest() != hashlib.sha256(text.encode()).hexdigest():
        raise ValueError('annotation changed source LEF')
    return result


def prepare(odb, db, policies, branch_lef, output, checked):
    """Build annotated checkpoint and exact V2 proof from actual branch instances."""
    from pathlib import Path
    block = db.getChip().getBlock()
    if block is None or block.getDbUnitsPerMicron() != 1000:
        raise ValueError('actual OpenDB must use 1000 DBU/um')
    out = Path(output)
    vecs = vectors(block, policies)
    if not vecs:
        return None
    out.mkdir(exist_ok=False)
    lef_text = Path(checked(branch_lef)).read_text()
    lef_hash = hashlib.sha256(lef_text.encode()).hexdigest()
    masters = {}
    for inst in block.getInsts():
        master = inst.getMaster()
        if master.getName() in vecs:
            key = master.getName()
            if key in masters and v.master_geometry(masters[key]) != v.master_geometry(master):
                raise ValueError('ambiguous duplicate master')
            masters[key] = master
    props, evidence = {}, {}
    def write(name, data):
        path = out / name
        with path.open('xb') as stream: stream.write(data)
        return str(path)
    for idx, name in enumerate(sorted(vecs)):
        source = policies[name]
        for key in ('sidecar','profile','generationConfig','source','gds','lef'):
            checked(source[key])
        raw = json.loads(Path(checked(source['sidecar'])).read_bytes())
        sidecar = canonical_bytes(raw)
        if hashlib.sha256(sidecar).hexdigest() != source['normalizedSha256']:
            raise ValueError('normalized sidecar differs')
        native_path = write(f'{idx}-sidecar.json', sidecar)
        vector_path = write(f'{idx}-vector.json', canonical_bytes(vecs[name]))
        config = source['generationConfig']
        profile = dict(schemaVersion='acg.frozen-profile-inputs.v1', files=[dict(
            source='config.json', snapshot=str(checked(config)), sha256=config['sha256'])])
        profile_path = write(f'{idx}-profile.json', canonical_bytes(profile))
        geom = v.master_geometry(masters[name])
        pins = sorted(term.getName() for term in masters[name].getMTerms() if str(term.getSigType()) == 'SIGNAL')
        mode = raw.get('shapeMode')
        geometry_profile = v.SELECTED_SITE_PROFILE if mode == 'selected-site-v1' else v.GEOMETRY_PROFILE
        policy = dict(schemaVersion=v.SCHEMA, count=source['count'], phase=source['phase'],
                      globalGridNm=dict(v.GRID), gdsSha256=source['gds']['sha256'],
                      profileSha256=v.digest(profile_path), vectorSha256=v.digest(vector_path),
                      masterGeometrySha256=v.canonical_hash(geom), signalPins=pins,
                      unannotatedLefSha256=lef_hash, nativeAccessSha256=source['normalizedSha256'],
                      selectionMode='exact-native-centers', geometryProfile=geometry_profile)
        v.decode_policy(v.encode_policy(policy))
        props[name] = policy
        evidence[name] = dict(gds=str(checked(source['gds'])), profile=profile_path,
                              vector=vector_path, nativeAccess=native_path)
    annotated = annotate_lef(lef_text, props)
    annotated_path = write('annotated.lef', annotated.encode())
    for name, master in masters.items():
        if v.property_value(odb, master, v.MACRO_PROPERTY) is not None:
            raise ValueError('master already annotated')
        odb.dbStringProperty.create(master, v.MACRO_PROPERTY, v.encode_policy(props[name]))
    annotated_odb = out / 'annotated.odb'
    odb.write_db(db, str(annotated_odb))
    result = v.run_filter(annotated_odb, out/'filtered.odb', out/'filter-report.json',
                          lef=annotated_path, provenance_by_master=evidence)
    return dict(checkpoint=str(out/'filtered.odb'), annotatedCheckpoint=str(annotated_odb), report=str(out/'filter-report.json'),
                annotatedLef=annotated_path, masters=sorted(vecs), filterResult=result)

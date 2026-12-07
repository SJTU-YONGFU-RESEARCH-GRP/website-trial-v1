"""Match the physical support sources to the actual M02 qualification plan."""
import argparse
import json
from pathlib import Path

from common_gds_assembly import parse, references, scale_structure
from research_admission import checked
from support_role_resolver import lef_blocks, lib_groups
from m02_7t_dff_catalog import ref


def same_macro(source, selected, role):
    if source.split() == selected.split():
        return True
    from m02_support_macro_equivalence import rectangle
    lines = [s.strip() for s in selected.splitlines() if s.strip()]
    if role not in ('well_tap','filler') or lines[:2] != [
        f'PROPERTY ACG_SUPPORT_ROLE "{role}" ;', 'PROPERTY ACG_RAILS "VDD,VSS,met1" ;'
    ]:
        return False
    selected = '\n'.join(lines[2:])
    if role == 'well_tap':
        for name in ('VDD','VSS'):
            original = lef_blocks(source,'PIN')[name]
            changed = lef_blocks(selected,'PIN')[name]
            if original.split() == changed.split():
                continue
            def extract(pin):
                rows = [s.strip() for s in pin.splitlines() if s.strip()]
                if rows.count('PORT') != 1 or rows.count('LAYER met1 ;') != 1 or rows.count('END') != 1:
                    raise ValueError('Ambiguous tap pin')
                start, stop = rows.index('LAYER met1 ;')+1, rows.index('END')
                if start != rows.index('PORT')+2 or start >= stop:
                    raise ValueError('Unexpected tap port')
                boxes = [rectangle(s) for s in rows[start:stop]]
                if any(b is None for b in boxes):
                    raise ValueError('Unsupported tap geometry')
                return rows[:start]+rows[stop:], boxes
            before, a = extract(original)
            after, b = extract(changed)
            if before != after or selected.count(changed) != 1:
                return False
            # Every elementary rectangle between consecutive edges is wholly in or out.
            xs = sorted({v for box in a+b for v in (box[0],box[2])})
            ys = sorted({v for box in a+b for v in (box[1],box[3])})
            for x in xs[:-1]:
                for y in ys[:-1]:
                    def filled(boxes):
                        return any(l <= x < r and lo <= y < hi for l,lo,r,hi in boxes)
                    if filled(a) != filled(b):
                        return False
            selected = selected.replace(changed,'\n'+original+'\n',1)
    return source.split() == selected.split()


def check(plan, bundle, antenna):
    branches = plan['branches']['treatment']
    macros = lef_blocks(checked(branches['lef']).read_text(), 'MACRO')
    cells = lib_groups(checked(branches['liberty']).read_text(), 'cell')
    _, selected, grid, _ = parse(checked(plan['common']['gds']).read_bytes())
    bindings = bundle['bindings']
    rows = {}
    roles = [b['role'] for b in bindings]
    if sorted(roles) != sorted(['filler'] * 6 + ['well_tap']):
        raise ValueError('Unexpected physical support inventory')
    for binding in [*bindings, dict(antenna, role='antenna')]:
        name = binding['master']
        if name in rows:
            raise ValueError('Duplicate support master ' + name)
        source = lef_blocks(checked(binding['lef']).read_text(), 'MACRO')
        if name not in source or name not in macros or not same_macro(source[name], macros[name], binding['role']):
            raise ValueError('Different support LEF ' + name)
        _, structures, source_grid, _ = parse(checked(binding['gds']).read_bytes())
        factor = source_grid / grid
        if factor != int(factor) or factor < 1:
            raise ValueError('Incompatible GDS grid')
        pending = [name]
        seen = set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            body = structures[current]
            if selected.get(current) != scale_structure(body, int(factor)):
                raise ValueError('Different support GDS structure ' + current)
            pending.extend(references(body) - seen)
        if binding['role'] == 'antenna':
            original = lib_groups(checked(binding['liberty']).read_text(), 'cell')
            if cells[name].split() != original[name].split():
                raise ValueError('Different antenna Liberty cell ' + name)
        rows[name] = dict(role=binding['role'], structures=sorted(seen),
                          lef=binding['lef'], gds=binding['gds'])
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('plan', 'bundle', 'antenna', 'output'):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    inputs = {key:ref(getattr(args,key)) for key in ('plan','bundle','antenna')}
    rows = check(*(json.loads(checked(inputs[key]).read_bytes()) for key in inputs))
    result = dict(inputs=inputs, checker=ref(Path(__file__)), masters=rows,
                  scope='Selected source geometry and antenna interface membership only')
    args.output.write_text(json.dumps(result,indent=2)+'\n')

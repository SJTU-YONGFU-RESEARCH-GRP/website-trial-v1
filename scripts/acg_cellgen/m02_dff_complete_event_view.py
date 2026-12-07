"""Export both measured event paths and read back three input loads per selected DFF."""
import argparse
from pathlib import Path
import re
import tempfile

from dff_producer import ref, require
from m02_7t_dff_catalog import read
from m02_archive_library_views import tokens
from measured_characterization_v1 import check_library_context
from support_role_resolver import lib_groups
from m02_dff_input_load import readback
from m02_ibex_finish_from_floorplan import checked, save
from m02_plan_dff_measurements import build, prior_inventories


def write_cell(master, row, directory):
    req = read(checked(row['template']))
    base = read(checked(row['publication']))['liberty']
    source = checked(base).read_text()
    require('capacitive_load_unit (1, pf);' in source, 'unsupported base Liberty units')
    loads = {req['pins'][key]: [] for key in ('D', 'CLK', 'async')}
    events = {}
    for eid, bindings in sorted(row['replayed'].items()):
        windows = read(checked(bindings['eventEnergy']))
        charge = read(checked(bindings['capacitance']))
        comparison = read(checked(windows['source']))
        require(comparison['event']['id'] == eid and charge['comparison'] == windows['source']
                and charge['stateWindows'] == bindings['eventEnergy'], 'event sources differ')
        paths = {}
        for side in ('direct', 'independent'):
            metric = charge['paths'][side]['metric']
            raw = comparison['results'][side]['measurement']
            require(metric['unit'] == 'F' and metric['value'] == raw['effectiveCapacitanceF']
                    and raw['deembeddedEnergyJ'] == windows['paths'][side]['deembeddedEnergyJ'],
                    'waveform energy or charge differs')
            paths[side] = dict(capacitanceF=metric['value'], railEnergyJ=raw['railEventEnergyJ'],
                               deembeddedEnergyJ=raw['deembeddedEnergyJ'])
        pin = charge['physicalPin']
        loads[pin].append(eid)
        events[eid] = dict(pin=pin, sources=bindings, paths=paths)

    require(len(events) == 36 and all(loads.values()), 'incomplete event domain')
    results = {}
    for side in ('direct', 'independent'):
        text = source
        pins = {}
        for pin, ids in loads.items():
            maximum = max(events[e]['paths'][side]['capacitanceF'] for e in ids) * 1e12
            body = lib_groups(lib_groups(text,'cell')[master],'pin')[pin]
            scalar = list(re.finditer(r'(?<![\w])capacitance\s*:\s*([^;]+);',body))
            require(len(scalar) <= 1, 'duplicate input capacitance: ' + pin)
            if scalar:
                value = scalar[0].span(1)
                require(text.count(body) == 1, 'ambiguous input pin body: ' + pin)
                updated = body[:value[0]] + format(maximum,'.17g') + body[value[1]:]
                text = text.replace(body,updated,1)
            else:
                pattern = r'(\bpin\s*\(\s*' + re.escape(pin) + r'\s*\)\s*\{)'
                text, count = re.subn(pattern, lambda m: m[1] + f'\n      capacitance : {maximum:.17g};', text)
                require(count == 1, 'ambiguous input pin: ' + pin)
            pins[pin] = dict(maximumPf=maximum, events=ids)
        lib = directory / (master + '-' + side + '.lib')
        lib.write_text(text)
        results[side] = dict(file=lib.name, sha256=ref(lib)['sha256'], pins=pins,
                             openstaPf=readback(lib, master, pins))
    return dict(publication=row['publication'], baseLiberty=base, events=events, views=results)


def selected_views(plan, cells, stage):
    web = read(checked(plan['qualification']))
    require(web['candidate'] == plan['candidate'] and web['coordinate'] == plan['coordinate'],
            'incorrect selected candidate')
    selected = read(checked(web['releaseReadback']))['liberty']
    source = checked(selected).read_text()
    originals = lib_groups(source, 'cell')
    results = {}
    for side in ('direct', 'independent'):
        text = source
        expected = dict(originals)
        for master, cell in cells.items():
            base = checked(cell['baseLiberty']).read_text()
            check_library_context(source, base)
            original = originals[master]
            require(tokens(original) == tokens(lib_groups(base, 'cell')[master]) and text.count(original) == 1,
                    'selected DFF differs from published base: ' + master)
            view = (stage/cell['views'][side]['file']).read_text()
            body = lib_groups(view, 'cell')[master]
            text = text.replace(original, body, 1)
            expected[master] = body
        require(lib_groups(text, 'cell') == expected, 'unexpected change to selected library')
        lib = stage/('selected-' + side + '.lib')
        lib.write_text(text)
        actual = {m:readback(lib, m, c['views'][side]['pins']) for m,c in cells.items()}
        results[side] = dict(file=lib.name, sha256=ref(lib)['sha256'], openstaPf=actual)
    return dict(baseLiberty=selected, masters=sorted(originals), views=results)


def export(release, plan_path, out):
    plan = read(plan_path)
    require(all(len(row['replayed']) == 36 for row in plan['cells'].values()), 'full event coverage required')
    inputs = read(release/'inputs.json')
    inventories = prior_inventories(plan_path, inputs['coordinate'])
    require(plan == build(release, list(dict.fromkeys(inventories))), 'plan differs from waveform replay')
    export_verified(plan, plan_path, out)


def export_verified(plan, plan_path, out, master=None):
    require(len(plan['cells']) == 2 and (master is None or master in plan['cells']),
            'expected the candidate DFF pair and a selected master')
    rows = plan['cells'] if master is None else {master:plan['cells'][master]}
    require(all(len(r['replayed']) == 36 for r in rows.values()), 'complete DFF event domain required')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp)/'views'
        stage.mkdir()
        cells = {name: write_cell(name, row, stage) for name, row in rows.items()}
        save(stage/'verification.json', dict(candidate=plan['candidate'], coordinate=plan['coordinate'],
             plan=ref(plan_path), cells=cells, selectedLibrary=selected_views(plan, cells, stage), scope='All legal input events at the bound PVT, slew and output load'))
        if out.exists():
            require({p.name:p.read_bytes() for p in out.iterdir()} ==
                    {p.name:p.read_bytes() for p in stage.iterdir()}, 'existing views differ')
        else:
            stage.rename(out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('release', 'plan', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    export(args.release.resolve(), args.plan.resolve(), args.output.resolve())

"""Bind CTS output limits to the published buffer's sampled load and transition data."""
import hashlib
import json
import math
import re
from pathlib import Path
from m02_7t_dff_catalog import read, ref
from m02_bind_measured_round7_v1 import numbers
from repair_resize_semantics_v1 import library_cells


def checked(record, archived):
    p = archived if archived.is_file() else Path(record['path'])
    if ref(p)['sha256'] != record['sha256']:
        raise ValueError('Changed measurement artifact: '+str(p))
    return p


def apply_measured_limits(result, master, liberty, merged):
    artifacts = result['artifacts']
    canonical = artifacts['characterizationConditionsCanonicalJson']
    if (result['accepted'] is not True or result['code'] != 'PASS'
            or hashlib.sha256(canonical.encode()).hexdigest() != artifacts['conditionsSha256']
            or artifacts['scanLibcharLiberty']['sha256'] != ref(liberty)['sha256']):
        raise ValueError('BUF selection and measurement differ')
    conditions = json.loads(canonical)
    source = liberty.read_text()
    body = library_cells(source)[master]
    if library_cells(merged)[master] != body or merged.count(body) != 1:
        raise ValueError('Exported BUF differs from measured body')
    for unit in ('capacitive_load_unit (1, pf);', 'time_unit : "1ns";'):
        if unit not in merged or unit not in source:
            raise ValueError('Unsupported measurement units')
    spec, = conditions['cells']
    if (spec['name'],spec['inputs'],spec['output'],spec['function']) != (master,['A'],'Y','A'):
        raise ValueError('Unexpected characterized clock buffer')
    axes = [[float(format(v * scale,'.12g')) for v in conditions[key]]
            for key,scale in [('slewSeconds',1e9),('loadFarads',1e12)]]
    transitions = []
    for kind in ('cell_rise','cell_fall','rise_transition','fall_transition'):
        table, = re.findall(r'\b'+kind+r'\s*\(scan_nldm\)\s*\{([^{}]*)\}',body)
        values = numbers(table,'values')
        if ([numbers(table,'index_1'),numbers(table,'index_2')] != axes
                or len(values) != len(axes[0])*len(axes[1])
                or not all(math.isfinite(x) and x>0 for x in axes[0]+axes[1]+values)):
            raise ValueError('Incomplete or inconsistent measured BUF grid')
        if kind.endswith('transition'):
            transitions.extend(values)
    token = 'pin (Y) {'
    if body.count(token) != 1 or re.search(r'\bmax_(?:transition|capacitance)\s*:',body):
        raise ValueError('Unexpected BUF pin or existing declared limits')
    limits = f'\n      /* Sampled domain only. */\n      max_capacitance : {max(axes[1]):.12g};\n      max_transition : {max(transitions):.12g};'
    backend_body = body.replace(token,token+limits)
    extra = []
    for template in ('scan_nldm', 'scan_power'):
        pattern = r'\b(?:lu_table_template|power_lut_template)\s*\('+template+r'\)\s*\{[^{}]*\}'
        published, = re.findall(pattern, source)
        common, = re.findall(pattern, merged)
        published_axes = [numbers(published, key) for key in ('index_1','index_2')]
        if [numbers(common, key) for key in ('index_1','index_2')] == published_axes:
            continue
        # ABC requires local axes to have the same cardinality as the named template.
        alias = template+'_buf_grid'
        if re.search(r'\b'+alias+r'\b', merged) or published_axes != axes:
            raise ValueError('Unexpected buffer template or conflicting backend alias')
        extra.append(published.replace('('+template+')','('+alias+')'))
        backend_body = backend_body.replace('('+template+')','('+alias+')')
    text = merged.replace(body, backend_body)
    if extra:
        first_cell = re.search(r'(?m)^\s*cell\s*\(', text)
        if first_cell is None:
            raise ValueError('Cannot locate first library cell')
        pos = first_cell.start()
        text = text[:pos]+'\n'+'\n'.join(extra)+'\n'+text[pos:]
    return text, axes, max(transitions)


def derive(library, master, original, destination, *, create):
    manifest = read(library/'export/library-manifest.json')
    cell, = [c for c in manifest['selection']['cells'] if c['masterName'] == master]
    binding = cell['evidence']['characterization']
    measurement = checked(binding, library/'cell-characterizations'/(master+'.json'))
    result = read(measurement)
    liberty = checked(cell['liberty'], library/'cell-views'/master/'source.lib')
    text, axes, transition = apply_measured_limits(result, master, liberty, original.read_text())
    if create:
        with destination.open('x') as stream:
            stream.write(text)
    elif destination.read_text() != text:
        raise ValueError('Backend Liberty differs from measured source')
    return dict(source=ref(original), measurement=dict(path=binding['path'],sha256=binding['sha256']), output=ref(destination),
                inputSlewNs=axes[0],outputLoadPf=axes[1],observedMaxTransitionNs=transition,
                scope='Sampled loading and observed transitions only.',eligible=False)

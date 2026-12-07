"""Build a diagnostic LEF with upper-layer D access on the M02 reset flip-flop."""
import argparse
from pathlib import Path
import re


def routing_view(lef, include_met2=False):
    master_name = 'research_nand_dff_reset_v1'
    start_line = 'MACRO ' + master_name + '\n'
    end_line = '\nEND ' + master_name + '\n'
    if lef.count(start_line) != 1:
        raise ValueError('Expected exactly one M02 reset master')
    start = lef.index(start_line)
    end = lef.index(end_line, start)
    cell = lef[start:end]
    if cell.count('  PIN D\n') != 1 or cell.count('  OBS\n') != 1:
        raise ValueError('Expected one D terminal and one obstruction section')
    pin = cell.split('  PIN D\n', 1)[1].split('  END D\n', 1)[0]
    match = re.fullmatch(r'    DIRECTION INPUT ;\n    USE SIGNAL ;\n    PORT\n(.*?)    END\n', pin, re.S)
    if not match:
        raise ValueError('Unsupported D terminal syntax')
    geometry = match[1]
    groups = re.findall(r'      LAYER (\w+) ;\n((?:      POLYGON [^\n]+\n)+)', geometry)
    sections = [(layer, '      LAYER '+layer+' ;\n'+polygons) for layer, polygons in groups]
    if (''.join(text for _, text in sections) != geometry or
        {layer for layer, _ in sections} != {'met1','met2','met3','via','via2'}):
        raise ValueError('Unsupported D terminal layers or geometry')
    access_layers = ('met3', 'met2', 'via2') if include_met2 else ('met3',)
    by_layer = dict(sections)
    if len(by_layer) != len(sections):
        raise ValueError('Repeated layer in D terminal')
    keep = ''.join(by_layer[layer] for layer in access_layers)
    move = ''.join(text for layer, text in sections if layer not in access_layers)
    cell = cell.replace('  PIN D\n'+pin, '  PIN D\n'+pin.replace(geometry,keep), 1)
    cell = cell.replace('  OBS\n', '  OBS\n'+move, 1)
    return lef[:start]+cell+lef[end:]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--include-met2', action='store_true', help='Also retain second-layer metal and its vias to the third layer')
    args = parser.parse_args()
    view = routing_view(args.original.read_text(), args.include_met2)
    if args.output.exists():
        if args.output.read_text() != view:
            parser.error('Output already contains a different LEF')
    else:
        with args.output.open('x') as stream:
            stream.write(view)

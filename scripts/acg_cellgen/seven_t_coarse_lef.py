#!/usr/bin/env python3
"""Create a coarse-site LEF variant of ONE research macro (single-macro LEF output).

Parameterised coarse site (default 0.46 x 2.70): adds the SITE definition, rewrites the macro SIZE
width to ceil(orig/site_width)*site_width and points the macro at the coarse site. Pins/OBS geometry
is kept byte-identical and left-aligned; the output LEF contains exactly the target macro.
"""
import argparse
import hashlib
import json
import re
from decimal import Decimal, ROUND_CEILING
from pathlib import Path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--lef', required=True)
    ap.add_argument('--cell', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--audit', required=True)
    ap.add_argument('--site-width', default='0.46')
    ap.add_argument('--site-height', default='2.70')
    ap.add_argument('--site-name', default='acg_sky130_research_w460_h2700')
    args = ap.parse_args()
    site_width = Decimal(args.site_width)
    site_height = Decimal(args.site_height)
    site_name = args.site_name
    lines = Path(args.lef).read_text().splitlines()
    site_start = next(i for i, l in enumerate(lines) if l.startswith('SITE '))
    preface = lines[:site_start]
    start = next((i for i, l in enumerate(lines)
                  if re.match(r'^MACRO\s+' + re.escape(args.cell) + r'\s*$', l)), None)
    if start is None:
        raise SystemExit('macro %s not found' % args.cell)
    end = next(i for i in range(start, len(lines)) if lines[i].split()[:2] == ['END', args.cell])
    block = list(lines[start:end + 1])
    new_size = None
    for k, l in enumerate(block):
        m = re.match(r'^  SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;\s*$', l)
        if m:
            orig_w = Decimal(m.group(1))
            orig_h = Decimal(m.group(2))
            multiple = (orig_w / site_width).to_integral_value(rounding=ROUND_CEILING)
            new_w = multiple * site_width
            new_size = (orig_w, orig_h, new_w, int(multiple))
            block[k] = '  SIZE %s BY %s ;' % (new_w.quantize(Decimal('0.01')), orig_h)
            continue
        if l.startswith('  SITE ') and l.endswith(';'):
            block[k] = '  SITE ' + site_name + ' ;'
    if new_size is None:
        raise SystemExit('macro SIZE not found')
    site_block = ['SITE ' + site_name, '  CLASS CORE ;',
                  '  SIZE %s BY %s ;' % (site_width, site_height), '  SYMMETRY Y ;',
                  'END ' + site_name]
    text = '\n'.join(preface + site_block + [''] + block + ['END LIBRARY']) + '\n'
    Path(args.out).write_text(text)
    pins = [l.split()[1] for l in block if l.startswith('  PIN ')]
    out_lines = text.splitlines()
    audit = {
        'schemaVersion': 'acg.coarse-site.lef.v1',
        'input': {'lef': args.lef, 'sha256': sha(args.lef), 'cell': args.cell},
        'site': {'name': site_name, 'widthUm': str(site_width), 'heightUm': str(site_height)},
        'size': {'originalUm': [str(new_size[0]), str(new_size[1])],
                 'siteMultiple': new_size[3],
                 'newUm': [str(new_size[2].quantize(Decimal('0.01'))), str(new_size[1])],
                 'areaOriginalUm2': float(new_size[0] * new_size[1]),
                 'areaNewUm2': float(new_size[2].quantize(Decimal('0.01')) * new_size[1])},
        'pins': pins, 'pinCount': len(pins), 'hasObs': any(l.strip() == 'OBS' for l in block),
        'outputMacroCount': sum(1 for l in out_lines if l.startswith('MACRO ')),
        'geometryPolicy': 'single-macro LEF; pins/OBS byte-preserved and left-aligned; only SIZE '
                          'width and SITE name changed',
        'output': {'lef': args.out, 'sha256': sha(args.out)},
    }
    Path(args.audit).write_text(json.dumps(audit, indent=2) + '\n')
    print(json.dumps({'size': audit['size'], 'macros': audit['outputMacroCount']}))


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Native single-device DC/AC characterization; no model conversion or extracted claims.

Input JSON keys: modelFiles (absolute paths), entry (one of modelFiles), section
(string or null), modelName, modelKind (primitive|subckt), polarity (n|p),
wUm, lUm, vddV, vssV, temperatureC, frequencyHz. A subcircuit must expose
D G S B in that order and accept W/L in the explicit dimensionUnit. Relative
model includes must resolve to supplied files and are rewritten to staged paths. Trusted
model content is required: ngspice itself interprets it as a netlist.

CLI: scan_iv.py --input INPUT.json --output OUTPUT_DIR --ngspice /path/to/ngspice
[--timeout 120]. Source and bulk are tied together at zero; voltages are relative
to source. Cgg is -imag(I(Vgate))/(2*pi*f), the passive input capacitance sign
because SPICE reports voltage-source current flowing into its positive terminal.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import re
import subprocess
import os
from pathlib import Path

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_.$-]*$')

def number(obj, key, positive=False):
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{key} must be finite numeric')
    if positive and value <= 0:
        raise ValueError(f'{key} must be positive')
    return float(value)

def ident(value, key):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise ValueError(f'invalid {key}')
    return value

def filehash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def rows(path, columns):
    result = []
    for line in path.read_text().splitlines():
        values = [float(x) for x in line.split()]
        if len(values) != columns or not all(math.isfinite(x) for x in values):
            raise ValueError(f'invalid table {path.name}')
        result.append(values)
    if not result:
        raise ValueError(f'empty table {path.name}')
    return result

# Rewrite only paths in a verified, explicitly supplied closure. ngspice otherwise
# resolves nested relative includes inconsistently across distributions.
def materialize_models(paths, entry, out):
    allowed=set(paths)
    rewritten=out/'model-closure'
    rewritten.mkdir(exist_ok=False)
    destinations={p:rewritten/(str(i)+'.spice') for i,p in enumerate(paths)}
    visited=set()
    pattern=re.compile(r"^(\s*\.(?:include|inc)\s+)(?:\"([^\"]+)\"|'([^']+)'|(\S+))(\s*(?:\$.*)?)$",re.I)
    libpattern=re.compile(r"^(\s*\.lib\s+)(?:\"([^\"]+)\"|'([^']+)'|(\S+))(\s+[^\s]+\s*)$",re.I)
    def visit(source):
        if source in visited: return
        visited.add(source)
        result=[]
        for line in source.read_text().splitlines(keepends=True):
            body=line.rstrip('\r\n'); ending=line[len(body):]
            match=pattern.fullmatch(body) or libpattern.fullmatch(body)
            if match:
                relative=next(v for v in match.group(2,3,4) if v is not None)
                if os.path.isabs(relative) or any(c in relative for c in '\x00\n\r'):
                    raise ValueError('absolute or invalid model include')
                target=(source.parent/relative).resolve(strict=True)
                if target not in allowed: raise ValueError('model include is not in locked closure')
                visit(target)
                body=match.group(1)+'"'+str(destinations[target])+'"'+match.group(5)
            elif re.match(r'^\s*\.(?:include|inc)\b',body,re.I) or re.match(r'^\s*\.lib\s+\S+\s+\S+',body,re.I):
                raise ValueError('unsupported model include syntax')
            result.append(body+ending)
        destinations[source].write_text(''.join(result))
    visit(entry)
    return destinations[entry]

def run(config, out, executable, timeout):
    paths = config['modelFiles']
    if not isinstance(paths, list) or not paths:
        raise ValueError('modelFiles must be a nonempty list')
    resolved = []
    for name in paths:
        if not isinstance(name, str) or not Path(name).is_absolute():
            raise ValueError('model files must be absolute paths')
        path = Path(name).resolve(strict=True)
        if not path.is_file() or any(c in str(path) for c in '\n\r"'):
            raise ValueError('invalid model file path')
        resolved.append(path)
    entry = Path(config['entry']).resolve(strict=True)
    if not Path(config['entry']).is_absolute() or entry not in resolved:
        raise ValueError('entry must be an absolute member of modelFiles')
    section = config['section']
    if section is not None:
        ident(section, 'section')
    model = ident(config['modelName'], 'modelName')
    kind, polarity = config['modelKind'], config['polarity']
    if kind not in ('primitive', 'subckt') or polarity not in ('n', 'p'):
        raise ValueError('invalid modelKind or polarity')
    unit = config.get('dimensionUnit', 'metres')
    if unit not in ('metres','micrometres') or (kind == 'primitive' and unit != 'metres'): raise ValueError('invalid dimension unit')
    scale = 1e-6 if unit == 'metres' else 1
    width = number(config, 'wUm', True)*scale
    length = number(config, 'lUm', True)*scale
    supply = number(config, 'vddV')-number(config, 'vssV')
    if supply <= 0: raise ValueError('vddV must exceed vssV')
    temp = number(config, 'temperatureC')
    if temp <= -273.15: raise ValueError('temperatureC must exceed absolute zero')
    freq = number(config, 'frequencyHz', True)
    if not math.isfinite(timeout) or timeout <= 0: raise ValueError('invalid timeout')
    sign = 1 if polarity == 'n' else -1
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    names = ['scan.cir', 'ngspice.log', *(f'iv_{i}.dat' for i in range(5)), 'ac.dat', 'metrics.json', 'iv.png']
    for name in names:
        target = out/name
        if target.is_symlink() or target.resolve() in resolved:
            raise ValueError('output artifact conflicts with a model file or symlink')
    staged_entry = materialize_models(resolved, entry, out)
    include = f'.lib "{staged_entry}" {section}' if section else f'.include "{staged_entry}"'
    instance = f'{"M" if kind == "primitive" else "X"}dut d g 0 0 {model} w={width:.17g} l={length:.17g}'
    deck = ['Native device IV scan', include, f'.temp {temp:.17g}', 'Vdrain d 0 0', 'Vgate g 0 0 AC 1', instance, '.control', 'set noaskquit', 'set wr_singlescale', 'set numdgt=15']
    for i in range(5):
        gate = sign*supply*i/4
        deck += [f'alter Vgate = {gate:.17g}', f'dc Vdrain 0 {sign*supply:.17g} {sign*supply/100:.17g}', f'wrdata iv_{i}.dat i(Vdrain)']
    deck += [f'alter Vgate = {sign*supply:.17g}', f'alter Vdrain = {sign*supply:.17g}', f'ac lin 1 {freq:.17g} {freq:.17g}', 'wrdata ac.dat imag(i(Vgate))', 'quit', '.endc', '.end']
    deckpath = out/'scan.cir'
    deckpath.write_text('\n'.join(deck)+'\n')
    for name in [*(f'iv_{i}.dat' for i in range(5)), 'ac.dat', 'metrics.json', 'iv.png']:
        (out/name).unlink(missing_ok=True)
    proc = subprocess.run([str(executable), '-b', str(deckpath)], cwd=out, capture_output=True, text=True, timeout=timeout)
    log = proc.stdout + '\n' + proc.stderr
    (out/'ngspice.log').write_text(log)
    if proc.returncode or re.search(r'(?im)^\s*(?:error|fatal|run simulation\(s\) aborted)', log):
        raise RuntimeError(f'ngspice failed; see {out / "ngspice.log"}')
    curves = [rows(out/f'iv_{i}.dat', 2) for i in range(5)]
    ac = rows(out/'ac.dat', 2)
    for curve in curves:
        if len(curve) < 100 or not math.isclose(curve[-1][0], sign*supply, rel_tol=1e-7, abs_tol=1e-12):
            raise ValueError('incomplete DC sweep')
    if len(ac) != 1 or not math.isclose(ac[0][0], freq, rel_tol=1e-7): raise ValueError('incomplete AC analysis')
    drive = -sign*curves[-1][-1][1]
    off = -sign*curves[0][-1][1]
    cgg = -ac[0][1]/(2*math.pi*freq)
    if not all(math.isfinite(x) for x in (drive,off,cgg)):
        raise ValueError('nonfinite metrics')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    for i, curve in enumerate(curves):
        ax.plot([sign*r[0] for r in curve], [-sign*r[1] for r in curve], label=f'|Vgs|={supply*i/4:.4g} V')
    ax.set(xlabel='|Vds| (V)', ylabel='Drain current magnitude (A)', title='Device DC output characteristics')
    ax.legend(); ax.grid(True); fig.tight_layout(); fig.savefig(out/'iv.png', dpi=150); plt.close(fig)
    result = {'schemaVersion':'dtco.native-iv.v1', 'metrics': {'IdriveA':drive,'IoffA':off,'CggF':cgg}, 'bias': {'sourceV':0, 'bulkV':0,'onVgsV':sign*supply,'onVdsV':sign*supply,'offVgsV':0,'offVdsV':sign*supply,'frequencyHz':freq,'temperatureC':temp}, 'model': {'entry':str(entry),'section':section,'modelName':model,'modelKind':kind,'polarity':polarity,'wUm':config['wUm'],'lUm':config['lUm'],'files':[{'path':str(p),'sha256':filehash(p)} for p in resolved]}, 'artifacts': {'dcTables':[f'iv_{i}.dat' for i in range(5)],'acTable':'ac.dat','plot':'iv.png','deck':'scan.cir','log':'ngspice.log'}, 'limitations':['Includes are rewritten to the explicitly supplied, hashed model closure.', 'Subcircuits require D G S B order and the configured W/L units.', 'Gate capacitance is the on-state small-signal input capacitance at the specified frequency, not a transient charge measurement.', 'The model content is trusted and interpreted by ngspice; source/bulk are tied.']}
    (out/'metrics.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True); parser.add_argument('--output',required=True)
    parser.add_argument('--ngspice',required=True); parser.add_argument('--timeout',type=float,default=120)
    args=parser.parse_args()
    result=run(json.loads(Path(args.input).read_text()),args.output,args.ngspice,args.timeout)
    print(json.dumps(result,allow_nan=False))
if __name__=='__main__': main()

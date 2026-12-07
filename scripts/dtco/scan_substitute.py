#!/usr/bin/env python3
"""Rewrite explicit W/L instance literals using SPICE-Model-AST lossless statements.

Config: sourceNetlists (absolute file paths), entry (a member), cells (mapping
INV/NAND2/XOR3 to actual .subckt names), nmos and pmos (nonempty arrays of
{name,kind} identities; kind is primitive or subckt), wUm, lUm. All files must
be standalone: includes, library sections, nested cells and non-M/X elements
within targets are rejected. X devices must have exactly D G S B nodes. This
strict subset avoids guessing device identity or traversing hierarchy.

CLI: --input CONFIG --output DIR --ast-root /path/to/SPICE-Model-AST. Output is
one customized file per source, with original basenames, and audit.json. AST
statement parsing and its lossless parameter-token spans preserve every byte
outside the NMOS W/L values, including continuations and PMOS devices.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib
import json
import math
import re
import sys
from pathlib import Path

ID = re.compile(r'^[A-Za-z_][A-Za-z0-9_.$-]*$')

def digest(data): return hashlib.sha256(data).hexdigest()
def valid_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value): raise ValueError('invalid identifier')
    return value

def identities(config, key):
    values=config[key]
    if not isinstance(values,list) or not values: raise ValueError(key+' must be nonempty')
    result=set()
    for item in values:
        if set(item) != {'name','kind'} or item['kind'] not in ('primitive','subckt'): raise ValueError('invalid device identity')
        pair=(valid_id(item['name']).lower(),item['kind'])
        if pair in result: raise ValueError('duplicate device identity')
        result.add(pair)
    return result

def run(config, out, ast_root):
    ast_root=Path(ast_root).resolve(strict=True)
    if not (ast_root/'src/spice_ast/lossless.py').is_file(): raise ValueError('invalid AST root')
    sys.path.insert(0,str(ast_root/'src'))
    ast=importlib.import_module('spice_ast.lossless')
    if not Path(ast.__file__).resolve().is_relative_to(ast_root): raise ValueError('incorrect loaded AST package')
    version_match=re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', (ast_root/'pyproject.toml').read_text())
    if not version_match: raise ValueError('AST version unavailable')
    version=version_match.group(1)
    sources=config['sourceNetlists']
    if not isinstance(sources,list) or not sources: raise ValueError('sourceNetlists must be nonempty')
    paths=[]
    for name in sources:
        if not isinstance(name,str) or not Path(name).is_absolute(): raise ValueError('absolute source paths required')
        path=Path(name).resolve(strict=True)
        if not path.is_file() or path in paths: raise ValueError('invalid or duplicate source')
        paths.append(path)
    entry=Path(config['entry']).resolve(strict=True)
    if not Path(config['entry']).is_absolute() or entry not in paths: raise ValueError('entry must belong to sourceNetlists')
    if len({p.name for p in paths}) != len(paths): raise ValueError('source basenames must be distinct')
    cells=config['cells']
    if not isinstance(cells,dict) or set(cells) != {'INV','NAND2','XOR3'}: raise ValueError('all three explicit target cells required')
    targets={valid_id(v).lower():k for k,v in cells.items()}
    if len(targets)!=3: raise ValueError('target cell names must be distinct')
    nmos=identities(config,'nmos'); pmos=identities(config,'pmos')
    if nmos & pmos: raise ValueError('ambiguous NMOS/PMOS identity')
    unit=config.get('dimensionUnit','metres')
    if unit not in ('metres','micrometres') or (unit == 'micrometres' and any(kind == 'primitive' for _,kind in nmos)): raise ValueError('invalid dimension unit')
    dimensions={}
    for key in ('wUm','lUm'):
        val=config[key]
        if isinstance(val,bool) or not isinstance(val,(int,float)) or not math.isfinite(val) or val<=0: raise ValueError('invalid '+key)
        dimensions[key]=val
    out=Path(out).resolve(); out.mkdir(parents=True,exist_ok=True)
    dests=[out/p.name for p in paths]+[out/'audit.json']
    if len(set(dests)) != len(dests): raise ValueError('output name collision')
    for dst in dests:
        if dst.is_symlink() or dst.resolve() in paths: raise ValueError('output conflicts with source or symlink')
    seen={}; changes=[]; files=[]
    for path,dst in zip(paths,dests):
        doc=ast.parse_document(path,dialect='ngspice',follow_includes=False)
        if doc.includes or doc.sections: raise ValueError('includes and library sections unsupported')
        original=doc.text; stack=[]; edits=[]; instance_names=set()
        for stmt in doc.statements:
            text=stmt.text.strip()
            if not text: continue
            words=text.split()
            directive=words[0].lower()
            if directive=='.subckt':
                if len(words)<2: raise ValueError('malformed subckt')
                name=valid_id(words[1]).lower()
                if stack: raise ValueError('nested subcircuits unsupported')
                stack.append(name); instance_names=set()
                if name in targets:
                    if name in seen: raise ValueError('duplicate target cell')
                    seen[name]=0
                continue
            if directive=='.ends':
                if not stack or len(words)>2 or (len(words)==2 and words[1].lower()!=stack[-1]): raise ValueError('unmatched .ends')
                stack.pop(); continue
            if not stack or stack[-1] not in targets: continue
            cell=stack[-1]
            match=re.match(r'^\s*([MmXx][^\s]+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)(?:\s+|$)', stmt.text)
            if not match: raise ValueError('unsupported target statement: '+text)
            instance,d,g,s,b,model=match.groups()
            valid_id(instance); valid_id(model)
            if instance.lower() in instance_names: raise ValueError('duplicate transistor instance')
            instance_names.add(instance.lower())
            kind='primitive' if instance[0].lower()=='m' else 'subckt'
            identity=(model.lower(),kind)
            if identity not in nmos and identity not in pmos: raise ValueError('unclassified transistor identity: '+model)
            params=ast._parameters(stmt,match.end(),'ngspice')
            if any(p.previous_tokens for p in params.values()): raise ValueError('duplicate parameter assignment')
            if identity in pmos: continue
            if not all(x in params for x in ('w','l')): raise ValueError('NMOS must explicitly specify W and L')
            before={}
            for key,dim in [('w','wUm'),('l','lUm')]:
                token=params[key]
                if token.numeric_value is None or token.numeric_value<=0: raise ValueError('NMOS W/L must be positive contiguous numeric literals')
                value=f'{dimensions[dim]*(1e-6 if unit == "metres" else 1):.17g}'
                edits.append((token.start,token.end,value)); before[key]=token.raw_value
            seen[cell]+=1
            changes.append({'source':str(path),'cell':cells[targets[cell]],'role':targets[cell],'instance':instance,'model':model,'kind':kind,'nodes':[d,g,s,b],'before':before,'after':{'wMetres':dimensions['wUm']*1e-6,'lMetres':dimensions['lUm']*1e-6}})
        if stack: raise ValueError('unclosed subcircuit')
        for card in doc.models:
            for name,kind in nmos|pmos:
                if kind=='primitive' and card.name.lower()==name:
                    expected='nmos' if (name,kind) in nmos else 'pmos'
                    matches=[x for x in doc.models if x.name.lower()==name]
                    if len(matches)!=1 or card.polarity!=expected: raise ValueError('ambiguous or conflicting model definition')
        transformed=ast._apply(original,edits)
        files.append((path,dst,original.encode(),transformed.encode()))
    if set(seen)!=set(targets) or any(v==0 for v in seen.values()): raise ValueError('each target cell must contain at least one matching NMOS')
    audit={'schemaVersion':'dtco.cell-substitution.v1','ast':{'root':str(ast_root),'version':version,'losslessModuleSha256':digest(Path(ast.__file__).read_bytes())},'entry':str(entry),'files':[{'source':str(src),'sourceSha256':digest(old),'output':str(dst),'outputSha256':digest(new)} for src,dst,old,new in files], 'changes':changes,'limitations':['Standalone ngspice syntax only; includes and library sections are rejected.', 'Targets must contain only explicitly classified four-terminal M/X devices; no nested hierarchy.', 'NMOS W/L must be explicit positive contiguous numeric literals. Expressions and implicit dimensions are rejected.', 'Model polarity identities are supplied by caller; external model definitions are not verified.']}
    for _,dst,_,new in files: dst.write_bytes(new)
    (out/'audit.json').write_text(json.dumps(audit,indent=2,allow_nan=False)+'\n')
    return audit

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--input',required=True); p.add_argument('--output',required=True); p.add_argument('--ast-root',required=True)
    a=p.parse_args(); print(json.dumps(run(json.loads(Path(a.input).read_text()),a.output,a.ast_root),allow_nan=False))
if __name__=='__main__': main()

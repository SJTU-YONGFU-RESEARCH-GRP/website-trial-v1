"""Derive an experimental physical-only LEF role without changing geometry."""
import argparse
import hashlib
import json
from pathlib import Path
import re

def apply_role(source, output, receipt, macro, role):
    if role not in ('tap', 'filler') or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', macro):
        raise ValueError('invalid macro or support role')
    raw = Path(source).read_bytes()
    text = raw.decode('ascii')
    # Stop before the next MACRO or END LIBRARY; an exact CORE declaration is required.
    start = re.search(r'^MACRO ' + re.escape(macro) + r'\s*$', text, re.M)
    if start is None or len(re.findall(r'^MACRO ' + re.escape(macro) + r'\s*$', text, re.M)) != 1:
        raise ValueError('macro missing or ambiguous')
    tail = re.search(r'^END ' + re.escape(macro) + r'\s*$', text[start.end():], re.M)
    if tail is None: raise ValueError('unterminated macro')
    end = start.end() + tail.end()
    part = text[start.start():end]
    if len(re.findall(r'^  CLASS CORE ;$', part, re.M)) != 1:
        raise ValueError('expected one unmodified CORE macro class')
    kind = 'WELLTAP' if role == 'tap' else 'SPACER'
    changed = text[:start.start()] + re.sub(r'^  CLASS CORE ;$', '  CLASS CORE '+kind+' ;', part, count=1, flags=re.M) + text[end:]
    if Path(output).exists() or Path(receipt).exists(): raise ValueError('output already exists')
    Path(output).write_text(changed, encoding='ascii')
    digest = lambda b: hashlib.sha256(b).hexdigest()
    Path(receipt).write_text(json.dumps({'schemaVersion':'acg.research-support-lef-role.v1','role':role,'macro':macro,'sourceSha256':digest(raw),'outputSha256':digest(changed.encode('ascii')),'scope':'experimental declaration only; physical qualification required'},indent=2)+'\n')

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--output',required=True);p.add_argument('--receipt',required=True);p.add_argument('--macro',required=True);p.add_argument('--role',choices=('tap','filler'),required=True);a=p.parse_args();apply_role(a.source,a.output,a.receipt,a.macro,a.role)
if __name__=='__main__': main()

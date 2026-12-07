"""Rebind round7 DFF scalar measurements in a diagnostic 1 ns Liberty library."""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path

from dff_producer import crossings, legacy_liberty, measured_liberty, ref, validate
from repair_resize_semantics_v1 import library_cells


def bind(text, request):
    payload = json.loads(request.read_text())
    ctx = validate(payload, request)
    if ctx['timingSource'] != 'measured-on-source' or ctx['asyncResults'] or ctx['pulseResults']:
        raise ValueError('expected round7 source with clock/data measurements only')
    master = ctx['master']
    original = library_cells(text)[master]
    declared = library_cells(legacy_liberty(ctx))[master]
    # The round7 merge inserted diagnostic limits at cell scope. Their provenance
    # does not prove a DFF output rating. Keep them in the audit only.
    limits = re.findall(r'^      (max_(?:capacitance|transition)) : ([\d.eE+-]+);\n', original, re.M)
    clean = re.sub(r'^      max_(?:capacitance|transition) : [\d.eE+-]+;\n', '', original, flags=re.M)
    # The historical SET cell in round7 used an undriven SN during characterization.
    # Its digest only identifies the input to replace, never a source of timing values.
    legacy_set = (master == 'research_nand_dff_set_v1' and
                  hashlib.sha256(original.encode()).hexdigest() ==
                  '99f081b9add1cd48dbca312b9988eecb2f6b685d5d5848d942dfcf8e4ffff410')
    if (clean != declared and not legacy_set) or sorted(k for k,v in limits) != ['max_capacitance','max_transition']:
        raise ValueError('target DFF differs from measured source or expected round7 limits')
    candidate, measured_slew = measured_liberty(ctx,payload)
    body = library_cells(candidate)[master]
    if text.count(original) != 1:
        raise ValueError('ambiguous replacement')
    return text.replace(original,body),dict(master=master,request=ref(str(request.resolve())),excludedCellScopeLimits=dict(limits),outputTransitions=measured_slew)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('requests',type=Path,nargs=2)
    args=parser.parse_args()
    text=args.base.read_text()
    if re.findall(r'\btime_unit\s*:\s*"([^"]+)"',text)!=['1ns']:
        raise ValueError('expected one 1ns library')
    records=[]
    for request in args.requests:
        text, record=bind(text,request)
        records.append(record)
    args.out.mkdir(parents=True,exist_ok=False)
    dest=args.out/'diagnostic.lib'
    dest.write_text(text)
    (args.out/'binding.json').write_text(json.dumps(dict(base=ref(str(args.base.resolve())),
        cells=records,output=ref(str(dest.resolve())),scope='Measured TT single-point sequential timing only.'),indent=2)+'\n')


if __name__=='__main__':
    main()

"""Export placement suggestions for the exact OpenDB snapshot held by a running router."""
import os
import sys
from pathlib import Path

import openroad

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_place_repair_buffers import place

tech = openroad.Tech()
design = openroad.Design(tech)
design.evalTclString('read_db -hier $::env(M02_REPAIRED_DB)')
block = design.getBlock()
before = {inst.getName():(*inst.getLocation(),inst.getOrient()) for inst in block.getInsts()}
target = Path(os.environ['M02_SITE_MOVES'])
try:
    moves, _ = place(block)
except ValueError as exc:
    # The native legalizer supports multi-row cells, constraints and larger moves.
    print('M02_NATIVE_PLACEMENT_REQUIRED',str(exc))
    target.write_text('native\n')
else:
    with target.open('x') as output:
        output.write(f'{len(moves)}\n')
        for name,x,y,orient in moves:
            if any(c in name for c in '\r\n\t'):
                raise ValueError('Unrepresentable instance name')
            old_x,old_y,old_orient=before[name]
            print(name,old_x,old_y,old_orient,x,y,orient,file=output,sep='\t')

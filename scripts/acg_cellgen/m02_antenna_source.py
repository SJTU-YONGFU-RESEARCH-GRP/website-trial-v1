"""Inventory the official antenna cell at database precision using KLayout."""
import hashlib
import json
from pathlib import Path
import pya


def inspect(receipt,output):
    binding=json.loads(Path(receipt).read_text())
    source=binding['commonGds']
    if hashlib.sha256(Path(source['path']).read_bytes()).hexdigest()!=source['sha256']:
        raise ValueError('Official source GDS mismatch')
    master,=binding['roles']['antenna']
    layout=pya.Layout()
    layout.read(source['path'])
    cell=layout.cell(master['cell'])
    if cell is None or cell.child_instances():
        raise ValueError('Expected the verified flat antenna master')
    layers={}
    for layer in layout.layer_indices():
        info=layout.get_info(layer)
        shapes=list(cell.shapes(layer).each())
        if shapes:
            layers[str(info)]=[str(shape) for shape in shapes]
    Path(output).write_text(json.dumps(dict(source=source,master=master,dbuUm=layout.dbu,layers=layers),indent=2)+'\n')


if 'receipt' in globals():
    inspect(receipt,output)

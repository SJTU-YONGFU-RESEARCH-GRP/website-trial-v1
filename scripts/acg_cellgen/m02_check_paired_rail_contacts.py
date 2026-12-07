"""Read main supply contacts from one placed Ibex branch using OpenROAD -python."""
import json
import os
from pathlib import Path
import sys

from openroad import Design, Tech

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_placed_rail_contacts import measure
from m02_7t_dff_catalog import ref


def main():
    side = os.environ['M02_RAIL_BRANCH']
    if side not in ('research','official'):
        raise ValueError('Expected official or research branch')
    database = Path(os.environ['M02_RAIL_DATABASE']).resolve(strict=True)
    tech = Tech()
    design = Design(tech)
    design.readDb(str(database))
    # Reproduce the pre-routing supply hook on a private in-memory CTS database.
    design.evalTclString('global_connect')
    result = measure(design.getBlock(),research=side=='research')
    record = dict(branch=side,database=ref(database),measurement=result)
    output = Path(os.environ['M02_RAIL_OUTPUT'])
    output.write_text(json.dumps(record,indent=2)+'\n')
    if not result['passed']:
        raise ValueError(f"{side}: {len(result['failures'])} main supply terminals failed contact verification")


if __name__=='__main__':
    main()

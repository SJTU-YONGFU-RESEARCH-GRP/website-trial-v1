"""Select the actual extracted latch used by the timing, leakage and charge decks."""
import json
import os
from pathlib import Path

import m02_7t_latch_measure_v1 as seven
from m02_7t_dff_catalog import load

NINE = seven.TEMPLATE.parents[1]


def common(work, out, measured):
    if work != NINE:
        return seven.common(work, out, measured)
    cfg = json.loads(seven.TEMPLATE.read_bytes())
    extra = seven.bind_models(cfg, measured) if measured else {}
    ev = load(cfg['extractionEvidence'])
    if (ev['status'] != 'PASS' or ev['gdsSha256'] != cfg['bindings']['gds']['sha256']
            or ev['extractedNetlistSha256'] != cfg['extractedNetlist']['sha256']):
        raise ValueError('9T extraction does not bind this latch')
    inv = {}
    models = [seven.direct.pinned(v, inv) for v in cfg['models']['files']]
    seven.direct.validate_closure(models, inv)
    for v in (cfg['extractedNetlist'],cfg['extractionEvidence'],cfg['bindings']['gds'],cfg['bindings']['physicalPv']):
        seven.direct.pinned(v,inv)
    sim = seven.direct.pinned(cfg['bindings']['simulator'],inv)
    startup = seven.direct.pinned(cfg['ngspiceStartup'],inv)
    out.mkdir()
    private = out/'private'
    private.mkdir()
    (private/'spinit').write_bytes(startup.read_bytes())
    os.environ.update(HOME=str(private),SPICE_SCRIPTS=str(private),NGSPICE_MEAS_PRECISION='17')
    refs = {p:v['sha256'] for p,v in inv.items()}
    refs.update({str(p):h for p,h in extra.items()})
    refs.update({str(p):seven.a.sha(p) for p in (Path(__file__).resolve(),seven.TEMPLATE)})
    return cfg,sim,Path(cfg['extractedNetlist']['path']),refs

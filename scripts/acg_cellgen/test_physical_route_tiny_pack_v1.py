import json
from pathlib import Path
from physical_route_tiny_pack_v1 import sha
P=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tiny-orfs-route-capability-v1')
def test_frozen_capability_is_real_bounded_source_and_fixture():
 q=json.loads((P/'request.json').read_text());assert q['eligibleForFlow'] is False and q['timeoutSeconds']==180
 assert all(sha(path)==digest for path,digest in q['bindings'].items())
 assert [Path(x).name for x in q['actions']]==['setup.tcl','global.tcl','detail.tcl']
 assert (P/'fixture.def').read_text().count('sky130_fd_sc_hd__inv_1 + PLACED')==10
 assert '[get_ports clk_i]' in (P/'fixture.sdc').read_text()
 for action in ('global','detail'):
  text=(P/(action+'.tcl')).read_text();assert 'source $::env(SCRIPTS_DIR)/load.tcl' in text and 'ACG_TINY_FIXTURE_RESTORED' not in text

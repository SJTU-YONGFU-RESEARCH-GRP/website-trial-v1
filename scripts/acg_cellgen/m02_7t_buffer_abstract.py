"""Create LEF and extract RC for the PV-verified M02 two-inverter buffer."""
import argparse
import json
from pathlib import Path
import dff_official_physical as kit
import m02_7t_latch_assembly_v1 as audit

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('work', type=Path)
parser.add_argument('out', type=Path)
args = parser.parse_args()
work, out = args.work.resolve(), args.out.resolve()
assembly = json.loads((work/'assembly.json').read_text())
gds, source = work/'candidate.gds', work/'reference.sp'
pv = work/'pv-output/pv_summary.json'
summary = json.loads(pv.read_text())
pins = {'A':'INPUT','Y':'OUTPUT','VDD':'POWER','VSS':'GROUND'}
master = assembly['master']
assert summary['pass'] and summary['drc']['marker_count'] == 0 and summary['lvs']['named_ports']['pass']
assert set(summary['lvs']['named_ports']['expected']) == set(pins)
assert summary['topcell'] == master and summary['gds_hash'] == 'sha256:'+audit.sha(gds)
assert summary['source_netlist_hash'] == 'sha256:'+audit.sha(source)
out.mkdir()
abstract = out/'abstract'
abstract.mkdir()
layer_map = json.loads(audit.MAP.read_text())
layer_map['boundaryPolicy'] = 'external-composite-v1'
audit.put(abstract/'map.json', layer_map)
audit.put(abstract/'boundary.json',dict(schemaVersion='acg.lef.composite-boundary.v1', sourceGdsSha256=audit.sha(gds),topcell=master,dbuUm='0.00025',sourceOriginDbu=[0,0],sizeDbu=[n*4 for n in assembly['frameNm']],provenance='Two 7T inverter cards with connected rails and routed internal signal.'))
audit.put(abstract/'manifest.json',dict(technology='sky130', schema_version=1, mode='routed',topcell=master,sourceGdsSha256=audit.sha(gds),terminals=[{'expected_net':pin} for pin in pins]))
lef, evidence = abstract/'buffer.lef', abstract/'lef-evidence.json'
req = dict(netlist=str(source),subckt=master,gds=str(gds),manifest=str(abstract/'manifest.json'),layerMap=str(abstract/'map.json'),lef=str(lef),evidence=str(evidence),siteWidthNm=30,siteHeightNm=2100,rowCount=1,pins=pins,compositeBoundary=str(abstract/'boundary.json'))
audit.put(abstract/'request.json',req)
audit.run(out,'lef',['/usr/bin/klayout','-b','-r',str(audit.HERE/'lef_writer.py'),'-rd','request='+str(abstract/'request.json')],30)
audit.check_refs({str(kit.PEX_DRIVER):kit.PEX_DRIVER_SHA,str(kit.PEX_TEMPLATE):kit.PEX_TEMPLATE_SHA})
request = dict(json.loads(kit.PEX_TEMPLATE.read_text()),gds=audit.ref(gds),cell=master,ports=list(pins),substrateNet='VSS')
audit.put(out/'request.json',request)
audit.run(out,'extraction',[kit.PEX_INTERPRETER,str(kit.PEX_DRIVER),'--input',str(out/'request.json'),'--output',str(out/'pex'),'--timeout','300'],330,16)
extraction = out/'pex/extraction-evidence.json'
assert json.loads(extraction.read_text())['status'] == 'PASS'
audit.put(out/'receipt.json',{k:audit.ref(p) for k,p in dict(pv=pv,gds=gds,schematic=source,lef=lef,lefEvidence=evidence,request=out/'request.json',extraction=extraction,netlist=out/'pex/extracted.rc.spice').items()})

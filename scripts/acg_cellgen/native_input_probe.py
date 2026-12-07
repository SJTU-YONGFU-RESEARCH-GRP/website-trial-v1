#!/usr/bin/env python3
"""Compare preliminary native placement and inverter geometry to bound input devices."""
import argparse
import hashlib
import json
from pathlib import Path
import re


def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def compare(manifest, cell, placement):
    rec=next(x for x in manifest['cells'] if x['sourceCell']==cell)
    expected={d['sourceInstance']:d for d in rec['devices']};found={}
    pattern=r'\b(NMOS|PMOS)\s*:\s*(X\w+)\((\d+)\)\s*\[([^\]]+)\]'
    for typ,name,count,nets in re.findall(pattern,placement):
        if name in found:raise ValueError('duplicate native instance')
        found[name]={'type':typ,'fingerCount':int(count),'nets':nets.split()}
    checks=[]
    for name,device in expected.items():
        actual=found.get(name);ds=sorted((device['generatorNodes'][0],device['generatorNodes'][2]));gate=device['generatorNodes'][1]
        good=bool(actual and len(actual['nets'])==3 and actual['type']==device['generatorModel'].upper() and actual['nets'][1]==gate and sorted((actual['nets'][0],actual['nets'][2]))==ds)
        checks.append({'instance':name,'match':good,'expectedNodes':device['generatorNodes'],'native':actual,'note':'D/S orientation treated as interchangeable; body not represented by native placement'})
    return {'deviceChecks':checks,'extraInstances':sorted(set(found)-set(expected)),'matchedCount':sum(c['match'] for c in checks),'expectedCount':len(expected)}

def inv_geometry(ascii_text):
    dbu=float(re.search(r'USERUNITS\s+([\d.eE+-]+)',ascii_text).group(1));rects={65:[],66:[]}
    for block in ascii_text.split('BOUNDARY;')[1:]:
        block=block.split('ENDEL;',1)[0];lm=re.search(r'LAYER\s+(\d+);\s*DATATYPE\s+(\d+);',block)
        if not lm or int(lm.group(1)) not in rects or int(lm.group(2))!=20:continue
        xy=[(int(a)*dbu,int(b)*dbu) for a,b in re.findall(r'X:\s*(-?\d+);\s*Y:\s*(-?\d+);',block)]
        if xy:rects[int(lm.group(1))].append([min(a for a,b in xy),min(b for a,b in xy),max(a for a,b in xy),max(b for a,b in xy)])
    if len(rects[65])!=2 or not rects[66]:raise ValueError('unexpected geometry')
    return {'dbuUm':dbu,'activeBboxesUm':rects[65],'polyBboxesUm':rects[66],'activeWidthsUm':sorted(round(r[3]-r[1],6) for r in rects[65]),'polyWidthsUm':sorted(set(round(r[2]-r[0],6) for r in rects[66]))}

def main():
    p=argparse.ArgumentParser();p.add_argument('manifest');p.add_argument('workspace');a=p.parse_args();m=json.loads(Path(a.manifest).read_text());root=Path(a.workspace)
    inv=root/'inv/route/sky130_fd_sc_hd__inv_1_w1_0.txt';ff=root/'ff/route/sky130_fd_sc_hd__dfrtp_1_w19_0.txt';geom=root/'inv/route/sky130_fd_sc_hd__inv_1_w1_0.ascii';terminal=root/'inv/route/sky130_fd_sc_hd__inv_1_w1_0.lvs1_manifest.json';route=root/'ff/route/sky130_fd_sc_hd__dfrtp_1_w19_0.routing.json'
    evidence={'schemaVersion':'acg.native-input-probe.v1','imageId':'sha256:df6f524afda1ae01bbea9011ad3ddcc53b89b08357f6d244db1f96d4a143ff96','manifestSha256':digest(a.manifest),'files':{str(f.relative_to(root)):digest(f) for f in (inv,ff,geom,terminal,route,root/'inv.log',root/'ff.log',root/'inputs/config.json',root/'inputs/rules_sky130.json')},'inverter':compare(m,'sky130_fd_sc_hd__inv_1',inv.read_text()),'flipFlop':compare(m,'sky130_fd_sc_hd__dfrtp_1',ff.read_text()),'inverterGeometry':inv_geometry(geom.read_text()),'nativeInverterTerminals':json.loads(terminal.read_text()),'flipFlopRoute':json.loads(route.read_text()),'limits':'preliminary placement comparison only; no native device dimensions/body records in placement, independent PV not run; inverter geometry interpretation assumes planar rectangles; FF failed routing and has no geometry','eligibleForFlow':False}
    (root/'parser-evidence.json').write_text(json.dumps(evidence,indent=2)+'\n');print(json.dumps({'invMatches':evidence['inverter']['matchedCount'],'ffMatches':evidence['flipFlop']['matchedCount'],'invGeometry':evidence['inverterGeometry'],'ffRouting':evidence['flipFlopRoute']['outcome']}))
if __name__=='__main__':main()

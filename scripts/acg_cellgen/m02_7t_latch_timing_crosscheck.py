"""Measure nominal extracted 7T latch timing with the platform's two timing histories."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

import m02_7t_latch_assembly_v1 as assembly
import m02_7t_latch_measure_v1 as functional
import m02_latch_measurement_context as context
from m02_7t_latch_physical_v1 import GDS_SHA
from m02_7t_latch_leakage import CHECKS
from sequential_bridge_contract import expected_metrics
from sequential_latch_capacitance_v1 import difference, require, window
from sequential_latch_promotion_v1 import timing_records
from dff_producer import crossings

KIT = functional.TEMPLATE.parents[1]/'timing-only-policy-v1'
ARCS = ('D_to_Q_rise','D_to_Q_fall','G_to_Q_rise','G_to_Q_fall')


def mapped(template, pex, independent, model=None):
    text = template.read_text()
    old = KIT.parent/'output/extracted.rc.spice'
    original = 'XU1 VSSREF Q GATE_N D VDD' if independent else 'Xcell sd_vss sd_q sd_g sd_d sd_vdd'
    target = 'XU1 VSSREF D GATE_N Q VDD' if independent else 'Xcell sd_vss sd_d sd_g sd_q sd_vdd'
    old_inst = original+' research_hierarchical_latch'
    require(text.count(str(old))==1 and text.count(old_inst)==1,'unexpected template')
    if model is not None:
        nominal=json.loads(functional.TEMPLATE.read_bytes())['models']['entry']['path']
        require(text.count('"'+nominal+'"')==1,'timing template model entry differs')
        text=text.replace('"'+nominal+'"','"'+str(model)+'"')
    if pex == old:
        return text
    return text.replace(str(old),str(pex)).replace(old_inst,target+' '+assembly.CELL)


def metrics(rows, plan, arc):
    gap = plan['maximumTimeStepSeconds']
    for phase in ('Before','After'):
        part = window(rows,*plan['expected'+phase+'WindowSeconds'],gap)
        for i,role in enumerate(('D','G','Q'),1):
            bit = plan['expected'+phase+'State'][role]
            require(all(r[i]>=1.44 if bit else r[i]<=.36 for r in part),'wrong '+phase+' '+role)
    selected = window(rows,plan['expectedBeforeWindowSeconds'][1],plan['expectedAfterWindowSeconds'][0],gap)
    rising = arc.endswith('rise')
    data = arc.startswith('D')
    def edges(column, up):
        levels = (.36,.9,1.44) if up else (1.44,.9,.36)
        result = []
        for level in levels:
            values = crossings(selected,column,level,up)
            require(len(values)==1,'ambiguous crossing')
            result.append(values[0])
        return result
    source = edges(1 if data else 2,rising if data else False)
    out = edges(3,rising)
    require(difference(source[2]-source[0],100e-12)<.001,'expected 100 ps input 20–80% slew')
    require(out[1]>source[1] and out[2]>out[0],'nonpositive timing')
    return dict(delaySeconds=out[1]-source[1],transitionSeconds=out[2]-out[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--measured-model',type=Path)
    args = parser.parse_args()
    out=args.out.resolve()
    cfg,sim,pex,refs = context.common(args.work.resolve(),out,args.measured_model)
    lock = KIT/'input-manifest.json'
    runtime = CHECKS/'lock.json'
    assembly.check_refs({lock:'8bdb05731e460ce27c436af6f57ab69c199b4e94b920ec6d343cf58bb497565d',
                         runtime:'54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed'})
    templates={r['path']:r['sha256'] for r in json.loads(lock.read_text())['files']}
    refs.update({p:h for p,h in json.loads(runtime.read_text())['files'].items() if '/runtime/libcharx/' in p})
    refs.update({str(lock):assembly.sha(lock),str(runtime):assembly.sha(runtime),str(Path(__file__).resolve()):assembly.sha(Path(__file__))})
    assembly.check_refs(refs)
    sys.path.insert(0,str(CHECKS/'runtime'))
    from libcharx.spice import SpiceSimulator
    os.environ.update(LIBCHARX_USE_CPP_WRDATA_PARSER='off',OMP_NUM_THREADS='1')
    results, runs = {}, []
    for arc in ARCS:
        for level in ('coarse','fine'):
            folder=out/(arc+'-'+level)
            folder.mkdir()
            prefix = KIT/(arc+'-'+level)
            planfile=Path(str(prefix)+'-plan.json')
            independent=Path(str(prefix)+'-bench.cir')
            direct=KIT/(arc+'-delaySeconds-'+level+'-direct-bench.cir')
            used={str(p):templates[str(p)] for p in (planfile,independent,direct)}
            assembly.check_refs(used)
            refs.update(used)
            plan=json.loads(planfile.read_text())
            deck=folder/'direct.cir'
            deck.write_text(mapped(direct,pex,False,cfg['models']['entry']['path']))
            assembly.run(folder,'ngspice',[str(sim),'-b',str(deck)],90)
            raw=folder/'waveform.dat'
            rows=[list(map(float,l.split()))[:4] for l in raw.read_text().splitlines()[1:]]
            values=metrics(rows,plan,arc)
            log=(folder/'ngspice.log').read_text()
            require(re.search(r'(?m)^\s*num_threads\s+1\s*$',log),'one-thread direct observation')
            for k,measure in [('delaySeconds','sd_delay'),('transitionSeconds','sd_transition')]:
                native,=re.findall(r'(?m)^'+measure+r'\s*=\s*([0-9.eE+-]+)',log)
                require(difference(float(native),values[k])<.001,'native timing disagrees')
            base=folder/'libcharx.cir'
            base.write_text(mapped(independent,pex,True,cfg['models']['entry']['path']))
            wave=folder/'independent.dat'
            step=plan['maximumTimeStepSeconds']
            engine=SpiceSimulator(simulator_path=str(sim),working_dir=str(folder),timeout=90,retries=0)
            result=engine.run_simulation(base.read_text(),raw_file=str(wave),tran_tstep_s=step,
                                         tran_tstop_s=plan['totalTransientSeconds'],tran_tmax_s=step)
            require(result.success,'LibCharX failed: '+str(result.error_message))
            vectors={k.lower().removeprefix('v(').removesuffix(')'):v for k,v in result.voltages.items()}
            observed=metrics(list(zip(result.time_points,vectors['d'],vectors['gate_n'],vectors['q'])),plan,arc)
            for k,v in values.items():
                err=difference(v,observed[k])
                require(err<=.05,'paths disagree')
                results.setdefault(arc+'/'+k,{})[level]=dict(direct=v,independent=observed[k],relativeDifference=err)
            runs.append({p.name:assembly.ref(p) for p in (raw,deck,base,wave,folder/'ngspice.log')})
            assembly.put(out/'progress.json',results)
    for cases in results.values():
        for kind in ('direct','independent'):
            require(difference(cases['coarse'][kind],cases['fine'][kind])<=.05,'step disagreement')
    assembly.check_refs(refs)
    assembly.put(out/'comparison.json',results)
    assembly.put(out/'result.json',dict(timingDomainComplete=True,finalInputRevalidation='passed',gdsSha256=cfg['bindings']['gds']['sha256'] if args.work.resolve()==context.NINE else GDS_SHA,
                 comparison=assembly.ref(out/'comparison.json'),runs=runs,inputs=refs,eligibleForFlow=False))
    records=timing_records(assembly.ref(out/'result.json'),expected_metrics(cfg['contract'],'timing_only'))
    assembly.put(out/'replay.json',records)


if __name__=='__main__':
    main()

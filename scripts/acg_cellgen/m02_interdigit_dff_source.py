"""Verify edge-triggered DFFs built from the sampled INV and NAND2 circuits."""
import argparse
import fcntl
from pathlib import Path

import dff_official_fallback as reset
import dff_official_fallback_set as preset
from m02_interdigit_latch_source import prepare, checked, load, read, ref, save, check_latch_function


def verify(campaign, point, function):
    latch_check=prepare(campaign,point)
    inputs=read(latch_check)['inputs']['schematic']
    sample=load(inputs)
    catalog=load(load(sample['design'])['catalog'])
    configs={c['function']:load(c['config'])['assets'] for c in catalog['cells']
             if c['height']==sample['variables']['cell_height_tracks'] and c['function'] in ('LATCH_N',function)}
    if any(configs[function][key]!=configs['LATCH_N'][key] for key in ('modelEntry','modelVariant','modelInventory')):
        raise ValueError('DFF catalog model differs from verified sample')
    primitives={}
    for kind,card in sample['parents'].items():
        lines=checked(card['netlist']).read_text().splitlines()
        header,=[line.split()[1:] for line in lines if line.lower().startswith('.subckt ')]
        devices=[line.split() for line in lines if line.startswith('X')]
        if len(devices)!=8 or any(len(d)!=8 or not d[6].startswith('w=') or not d[7].startswith('l=') for d in devices):
            raise ValueError('Expected eight sampled MOS devices with explicit width and length')
        primitives[kind]=dict(header=header,devices=devices)
    topology={'DFF_RESET':reset,'DFF_SET':preset}[function]
    gates,_,flat,_=topology.build_netlist(**primitives)
    master='m02_interdigit_'+function.lower()
    flat[0]=flat[0].replace(topology.CELL,master)
    flat[-1]='.ends '+master
    names=[line.split()[0] for line in flat if line.startswith('X')]
    if len(gates)!=21 or len(names)!=168 or len(set(names))!=168:
        raise ValueError('Unexpected sampled DFF topology')
    folder=checked(inputs).parent/function.lower()
    folder.mkdir(exist_ok=True)
    with (folder/'simulation.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for filename,data in [('cell.sp','\n'.join(flat)+'\n'),('simulation.sp',reset.spice_render(flat))]:
            file=folder/filename
            if file.exists() and file.read_text()!=data: raise ValueError('Archived DFF differs from sampled circuit')
            if not file.exists(): file.write_text(data)
        receipt=dict(point=point,function=function,source=inputs,topology=ref(Path(topology.__file__)),instances=gates,
                     model=sample['model'],modelManifest=sample['modelManifest'],mosCount=len(names),
                     master=master,ports=flat[0].split()[2:],reference=ref(folder/'cell.sp'),netlist=ref(folder/'simulation.sp'))
        save(folder/'schematic-dff.json',receipt)
        check_latch_function(folder,receipt,function,schematic=True)
    return folder/'functional.json'


def check_placement(work,recipe,sample):
    from m02_7t_latch_assembly_v1 import OR,run,checked_work
    plan=read(work/'plan.json')
    run(work,'preflight',[str(OR),'-no_init','-exit',str(work/'preflight.tcl')],90)
    script=work/'read-placed.tcl'
    script.write_text("""read_db {database}
set block [ord::get_db_block]
set stream [open {output} w]
foreach inst [$block getInsts] {{
    lassign [$inst getLocation] x y
    puts $stream [list INST [$inst getName] [[$inst getMaster] getName] $x $y [$inst getOrient] [$inst getPlacementStatus]]
    foreach term [$inst getITerms] {{
        puts $stream [list PIN [$inst getName] [[$term getMTerm] getName] [[$term getNet] getName]]
    }}
}}
foreach port [$block getBTerms] {{
    puts $stream [list PORT [$port getName] [[$port getNet] getName] [$port getIoType]]
}}
close $stream
""".format(database=work/'preflight.odb',output=work/'placed-pins.txt'))
    run(work,'read-placed',[str(OR),'-no_init','-exit',str(script)],60)
    checked_work(work)
    gates={g['name']:g for g in sample['instances']}
    expected=[]
    for inst in plan['instances']:
        name=inst['instance']
        expected.append(['INST',name,inst['master'],*map(str,inst['originNm']),'R0','PLACED'])
        expected.extend(['PIN',name,pin,net] for pin,net in gates[name]['ports'].items())
    expected.extend(['PORT',pin,pin,'OUTPUT' if pin=='Q' else 'INPUT'] for pin in sample['ports'] if pin not in ('VDD','VSS'))
    actual=[line.split() for line in (work/'placed-pins.txt').read_text().splitlines()]
    if sorted(expected)!=sorted(actual):
        raise ValueError('OpenROAD placement or pin connectivity differs from the verified DFF')
    receipt=work/'placement.json'
    save(receipt,dict(recipe=recipe,plan=ref(work/'plan.json'),database=ref(work/'preflight.odb'),
                      readback=ref(work/'placed-pins.txt'),instances=len(gates),terminalCount=sum(len(g['ports']) for g in gates.values()),
                      signalNets=plan['signalNetCount']))
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('function',choices=('DFF_RESET','DFF_SET'))
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--place',action='store_true')
    modes.add_argument('--route',action='store_true')
    args=parser.parse_args()
    if args.place or args.route:
        from m02_interdigit_latch_source import route_latch
        print(route_latch(args.campaign.resolve(),args.point,args.function,args.place))
    else:
        print(verify(args.campaign.resolve(),args.point,args.function))

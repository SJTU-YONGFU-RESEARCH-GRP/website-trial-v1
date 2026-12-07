"""Cross-check opposite-direction clock capture using LibCharX's clock-only initialization."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import sys
import fcntl
import os
import subprocess
from pathlib import Path

import m02_crosscheck_dff_clock_pulse as native
import m02_dff_reverse_capture as direct
from dff_producer import require, verify
from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save


def reverse_data(req,level,width,cap):
    deck=native.bench(req,level,width,cap)
    prefix='V'+req['pins']['D']+' '+req['pins']['D']+' 0 PWL('
    line,=[row for row in deck.splitlines() if row.startswith(prefix)]
    times=line[len(prefix):-1].split()
    require(len(times)%2==0 and set(map(float,times[1::2]))=={0.,1.8},'Unexpected native data stimulus')
    times[1::2]=['0' if float(v) else '1.8' for v in times[1::2]]
    return deck.replace(line,prefix+' '.join(times)+')')


def verify_trial(release,trial_path,out):
    trial=read(trial_path)
    bind=trial['inputs']
    req=load(bind['request'])
    delivery=read(release/'delivery.json')
    qual=load(delivery['qualification'])
    selected=load(qual['releaseReadback'])
    kind=req['asyncControl']['kind']
    require(bind['qualification']==delivery['qualification'] and delivery['candidate']==qual['candidate']
            and bind['request']==selected['cells'][req['master']]['template']
            and bind['library']==selected['liberty']==load(qual['plan'])['branches']['treatment']['liberty']
            and checked(bind['producer'])==Path(direct.__file__).resolve()
            and bind['capture']==('rise' if kind=='set' else 'fall'), 'Different reverse trial or candidate')
    checked(bind['library'])
    for key in ('ngspice','spinit','extractedNetlist','gds','modelEntry','models','timingEvidence'):
        verify(req[key])
    width=trial['widthPs']
    level=bind['level']
    cap=load(req['timingEvidence'])['conditions']['loadFarads']
    require(25<=width<=1600 and level in ('low','high') and
            checked(trial['deck']).read_text()==direct.challenge(req,level,width,cap)
            and direct.classify(checked(trial['waveform']),kind,level,width)==trial['state'],'Direct trial differs')
    checked(trial['log'])
    identity=dict(trial=ref(trial_path),engine=ref(Path(native.engine.__file__)),nativeBench=ref(Path(native.__file__)),
                  verifier=ref(Path(__file__).resolve()))
    out.mkdir(parents=True,exist_ok=True)
    with (out/'verify.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        deck,wave,log,receipt=(out/name for name in ('independent.cir','waveform.dat','ngspice.log','comparison.json'))
        expected=reverse_data(req,level,width,cap)
        if receipt.exists():
            prior=read(receipt)
            require(prior['inputs']==identity and checked(prior['deck'])==deck and deck.read_text()==expected
                    and checked(prior['waveform'])==wave and checked(prior['log'])==log,'Archived native trial differs')
        else:
            deck.write_text(expected)
            with log.open('w') as stream:
                subprocess.run([str(checked(req['ngspice'])),'-b',deck.name],cwd=out,stdout=stream,stderr=subprocess.STDOUT,
                               env=dict(os.environ,HOME=str(out),SPICE_SCRIPTS=str(checked(req['spinit']).parent),OMP_NUM_THREADS='1'),
                               check=True,timeout=150)
        # The native classifier selects its expected initial Q via this parameter.
        # No asynchronous pin is asserted in this fixture. Only D was inverted.
        initial_state_selector='reset' if kind=='set' else 'set'
        observed=native.classify(wave,initial_state_selector,level,width)
        result=dict(inputs=identity,request=bind['request'],widthPs=width,capture=bind['capture'],
                    deck=ref(deck),waveform=ref(wave),log=ref(log),direct=trial['state'],
                    independent=observed,agrees=observed==trial['state'])
        if receipt.exists(): require(read(receipt)==result,'Archived classification differs')
        else: save(receipt,result)
        return result


def verify_screen(release,source,root):
    screen=read(source)
    widths=screen['failPassBracketPs'] or [25,1600]
    results={}
    for width in widths:
        trial=checked(screen['trials'][str(width)])
        require(read(trial)['inputs']==screen['inputs'] and read(trial)['widthPs']==width,'Different direct screen endpoint')
        results[width]=verify_trial(release,trial,root/str(width))
    require(all(r['agrees'] for r in results.values()),'Independent endpoint differs')
    if screen['failPassBracketPs']:
        require(results[widths[0]]['independent']=='failed-state-sequence'
                and results[widths[1]]['independent']=='captured-held-recaptured' and 0<widths[1]-widths[0]<=10,
                'Independent fail/pass bracket differs')
    save(root/'endpoints.json',dict(screen=ref(source),failPassBracketPs=screen['failPassBracketPs'],
         endpoints=[ref(root/str(w)/'comparison.json') for w in widths]))

def paired(release,root,workers):
    delivery=read(release/'delivery.json')
    cells={}
    for name,pair in load(delivery['inputs'])['pair'].items():
        req=load(pair['template'])
        if req.get('function') in ('DFF_RESET','DFF_SET'):
            kind=req['asyncControl']['kind']
            require(kind not in cells and req['master']==name,'Ambiguous DFF selection')
            cells[kind]=name
    require(set(cells)=={'set','reset'},'Both selected DFFs are required')
    def run(pair):
        kind,level=pair
        folder=root/kind/level
        result=dict(master=cells[kind],level=level)
        try:
            subprocess.run([sys.executable,str(Path(direct.__file__).resolve()),str(release),cells[kind],level,str(folder)],check=True)
            result['screen']=ref(folder/'screen.json')
            verify_screen(release,folder/'screen.json',folder/'independent')
            result['verification']=ref(folder/'independent/endpoints.json')
            result['failPassBracketPs']=load(result['verification'])['failPassBracketPs']
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            result['error']=str(exc)
        return result
    with ThreadPoolExecutor(max_workers=workers) as pool:
        reports=list(pool.map(run,[(kind,level) for kind in sorted(cells) for level in ('high','low')]))
    save(root/'reverse-directions.json',dict(qualification=delivery['qualification'],cells=reports))
    require(all(item.get('failPassBracketPs') for item in reports),'Incomplete reverse-direction brackets')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('source',type=Path,nargs='?',help='Direct trial.json or completed screen.json')
    parser.add_argument('output',type=Path)
    parser.add_argument('--both-cells',action='store_true',help='Measure and independently verify both DFFs for both clock levels')
    parser.add_argument('--workers',type=int,choices=(1,2,4),default=2)
    args=parser.parse_args()
    source=args.source.resolve() if args.source else None
    root=args.output.resolve()
    if args.both_cells:
        if source is not None:
            parser.error('--both-cells takes a release and output directory')
        root.mkdir(parents=True,exist_ok=True)
        with (root/'pair.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            paired(args.release.resolve(),root,args.workers)
    elif source is None:
        parser.error('Supply a trial or screen, or use --both-cells')
    elif source.name=='screen.json':
        verify_screen(args.release.resolve(),source,root)
    elif not verify_trial(args.release.resolve(),source,root)['agrees']:
        parser.exit(1,'Independent trial differs\n')

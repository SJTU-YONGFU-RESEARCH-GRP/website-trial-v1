"""Measure and independently replay both reverse clock directions of a released DFF pair."""
import argparse
import fcntl
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import m02_resume_reverse_capture as acquisition
from m02_verify_reverse_capture import verify_screen
from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import save
from dff_producer import require


def campaign(release, root, timeout, workers, check_selected=False):
    delivery = read(release / 'delivery.json')
    selected = load(load(delivery['qualification'])['releaseReadback'])
    cells = {}
    for master, item in load(delivery['inputs'])['pair'].items():
        template = item['template']
        request = load(template)
        if request.get('function') in ('DFF_RESET', 'DFF_SET'):
            kind = request['asyncControl']['kind']
            require(kind in ('reset', 'set') and request['function']=='DFF_'+kind.upper()
                    and kind not in cells and request['master']==master
                    and template==selected['cells'][master]['template'], 'Different DFF selection')
            cells[kind] = master, template
    require(set(cells)=={'reset','set'}, 'Both selected DFFs are required')

    def run(task):
        kind, level = task
        master, template = cells[kind]
        folder = root / kind / level
        folder.mkdir(parents=True, exist_ok=True)
        result = dict(master=master, level=level)
        with (folder/'screen.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                acquisition.resume(release, master, level, folder, timeout)
                screen = folder/'screen.json'
                claim = read(screen)
                require(claim['inputs']['request']==template and claim['inputs']['level']==level,
                        'Different completed screen')
                result['screen'] = ref(screen)
                verify_screen(release, screen, folder/'independent')
                result['verification'] = ref(folder/'independent/endpoints.json')
                result['failPassBracketPs'] = load(result['verification'])['failPassBracketPs']
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                result['error'] = str(exc)
        return result

    tasks = [(kind,level) for kind in sorted(cells) for level in ('high','low')]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(run, tasks))
    save(root/'reverse-directions.json', dict(qualification=delivery['qualification'], cells=rows))
    require(all(row.get('failPassBracketPs') for row in rows),
            'Incomplete clock brackets; see reverse-directions.json for each screen')
    if check_selected:
        def check_width(task):
            kind, level = task
            folder = root/kind/level
            dest = folder/'selected-width'
            command = Path(__file__).with_name('m02_verify_selected_clock_width.py')
            proc = subprocess.run([sys.executable,str(command),str(release),str(folder/'screen.json'),
                                   str(dest),'--timeout',str(timeout)],capture_output=True,text=True)
            receipt = dest/'selected-width.json'
            row = dict(master=cells[kind][0],level=level,passed=False)
            if receipt.exists():
                record=read(receipt)
                require(record['candidate']==delivery['candidate'] and record['master']==row['master']
                        and record['level']==level,'Selected-width receipt differs')
                row.update(measurement=ref(receipt),testedWidthPs=record['selectedWidthPs'])
                row['passed']=proc.returncode==0 and record['passed'] is True
            if proc.returncode:
                row['error']=proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else str(proc.returncode)
            return row
        with ThreadPoolExecutor(max_workers=workers) as pool:
            tested=list(pool.map(check_width,tasks))
        passed=all(r['passed'] for r in tested)
        save(root/'selected-widths.json',dict(qualification=delivery['qualification'],cells=tested,passed=passed))
        require(passed,'Selected clock width did not pass; see selected-widths.json')



if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--timeout', type=int, default=300, help='Seconds per direct native simulation')
    parser.add_argument('--workers', type=int, choices=(1,2,4), default=2)
    parser.add_argument('--check-selected-widths',action='store_true',help='Also require reverse capture at each actual web-selected width')
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error('timeout must be positive')
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root/'pair.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            campaign(args.release.resolve(), root, args.timeout, args.workers,args.check_selected_widths)
        except ValueError as exc:
            sys.exit(str(exc))

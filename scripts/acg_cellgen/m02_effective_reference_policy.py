"""Read the SKY130HD use policy after Make expands the actual official branch settings."""
import argparse
import re
import os
from pathlib import Path
import subprocess
import tempfile

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save


def effective(command, audit=None, env=None):
    if command[1:3]!=['--no-print-directory','-C']:
        raise ValueError('Unexpected flow entry')
    flow=Path(command[3]).resolve(strict=True)
    assignments=[]
    for arg in command[4:]:
        if '=' not in arg: break
        assignments.append(arg)
    targets=command[4+len(assignments):]
    makefiles=['-f','Makefile']
    if targets[-1:] == ['m02-resume-global-route']:
        rules = Path(__file__).with_name('m02_resume_global_route.mk').resolve()
        if (len(targets)!=6 or targets[:4]!=['-f','Makefile','-f',str(rules)]
                or not targets[4].startswith('M02_RESUME_SCRIPT_STEM=')):
            raise ValueError('Unexpected global routing resume launcher')
        makefiles.extend(['-f',str(rules)])
        assignments.append(targets[4])
    elif not targets or any(not re.fullmatch(r'(run|do-[A-Za-z0-9_.-]+)',v) for v in targets):
        raise ValueError('Expected native physical stage targets')
    with tempfile.TemporaryDirectory() as temp:
        path=Path(temp)/'policy.mk'
        path.write_text('m02_read_policy:\n\t@$(info M02_PLATFORM=$(PLATFORM_DIR))$(info M02_EXCLUDED=$(DONT_USE_CELLS))true\n')
        probe=[*command[:4],*makefiles,'-f',str(path),*assignments,'m02_read_policy']
        result=subprocess.run(probe,check=True,capture_output=True,text=True,timeout=60,env=env)
    lines=result.stdout.splitlines()
    directory,=[s.removeprefix('M02_PLATFORM=') for s in lines if s.startswith('M02_PLATFORM=')]
    value,=[s.removeprefix('M02_EXCLUDED=') for s in lines if s.startswith('M02_EXCLUDED=')]
    config=ref(Path(directory)/'config.mk')
    # SKY130HD config.mk at the same ORFS revision used for the official library provenance.
    if config['sha256']!='1a36b8fbd58ee4b6b961bc14f3ca44e7b44a4ea47faf6f116f827eb5177509d5':
        raise ValueError('Unrecognized SKY130HD platform configuration')
    if audit and checked(audit['config']).read_bytes()!=checked(config).read_bytes():
        raise ValueError('Flow uses a different platform configuration')
    names=set(value.split())
    config_text=checked(config).read_text().replace(chr(92)+chr(10),' ')
    declaration,=re.findall(r'(?m)^export DONT_USE_CELLS \+= (.+)$',config_text)
    expected=set(declaration.split())
    if audit and expected!=set(audit['excludedByDistributor'])|set(audit['policyNamesOutsideCatalog']):
        raise ValueError('Candidate fixture exclusions differ from platform configuration')
    if names!=expected:
        raise ValueError('Effective DONT_USE_CELLS differs from the pinned platform policy')
    return dict(flowMakefile=ref(flow/'Makefile'),platformConfig=config,excluded=sorted(names))


def verify_stage(command, database, out, env=None):
    policy=effective(command,env=env)
    exe,=[arg.split('=',1)[1] for arg in command if arg.startswith('OPENROAD_EXE=')]
    checker=Path(__file__).with_name('m02_read_placed_masters.tcl').resolve()
    binding=ref(database)
    raw=subprocess.run([exe,'-no_init','-exit','-threads','1',str(checker)],
        env=dict(os.environ if env is None else env,M02_POLICY_DATABASE=str(database)),check=True,
        capture_output=True,text=True,timeout=180).stdout
    counts={}
    for name,count in re.findall(r'^M02_PLACED (\S+) ([0-9]+)$',raw,re.M):
        if name in counts or int(count)<=0: raise ValueError('Invalid placed master inventory')
        counts[name]=int(count)
    total,=re.findall(r'^M02_TOTAL ([0-9]+)$',raw,re.M)
    if not counts or sum(counts.values())!=int(total) or ref(database)!=binding:
        raise ValueError('Incomplete placed master inventory')
    used=sorted(set(counts)&set(policy['excluded']))
    if used: raise ValueError('Official placement uses excluded masters: '+', '.join(used))
    save(out,dict(database=binding,checker=ref(checker),effective=policy,counts=counts,instances=int(total)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('cts','comparison','out'): parser.add_argument(name,type=Path)
    args=parser.parse_args()
    placed=read(args.cts)
    comparison=read(args.comparison)
    if placed['output']!=comparison['database']:
        raise ValueError('Official CTS database differs from candidate fixture comparison')
    proof=effective(placed['command'],load(comparison['policy']))
    save(args.out,dict(candidate=comparison['candidate'],database=comparison['database'],cts=ref(args.cts),
                       fixture=ref(args.comparison),policy=comparison['policy'],effective=proof))

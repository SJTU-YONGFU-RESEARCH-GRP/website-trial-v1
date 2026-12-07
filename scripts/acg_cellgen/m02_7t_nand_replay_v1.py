#!/usr/bin/env python3
"""Prepare/replay the source-bound 7T NAND repair, outside production.
The reviewed capsule retains native source/binary/PDK hashes and no-retry bounds.
Preparation alone starts no EDA. --execute runs its bound single-core supervisor.
"""
import argparse,hashlib,json,os,pathlib,shutil
P=pathlib.Path

def digest(path):
 with P(path).open('rb') as f:
  h=hashlib.sha256()
  for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
 return h.hexdigest()

def prepare(source,expected_plan_sha256,destination):
 source=P(source).resolve(strict=True);destination=P(destination).absolute()
 if destination.exists():raise ValueError('destination already exists')
 if destination.parent.resolve()!=destination.parent:raise ValueError('destination parent must be canonical')
 plan_path=source/'plan.json'
 if digest(plan_path)!=expected_plan_sha256:raise ValueError('source plan digest mismatch')
 plan=json.loads(plan_path.read_text())
 if plan['schemaVersion']!='acg.m02.7t-repair.v1' or plan['noRetry'] is not True:raise ValueError('unsupported repair capsule')
 if plan['cpu']!=41 or plan['nativeTimeoutSeconds']!=240 or plan['pvTimeoutSeconds']!=120 or plan['totalTimeoutSeconds']!=390:raise ValueError('reviewed resource bounds differ')
 for name,key in [('run.py','controllerSha256'),('watchdog.py','supervisorSha256')]:
  if digest(source/name)!=plan[key]:raise ValueError('capsule controller digest mismatch')
 for filename,sha in plan['refs'].items():
  if digest(filename)!=sha:raise ValueError('source input drift: '+filename)
 if digest(plan['argv'][0])!=plan['sourceBinarySha256']:raise ValueError('native identity mismatch')
 if destination==source or source in destination.parents:raise ValueError('destination must be separate from source')
 java=(source/'runtime/bin/java').resolve(strict=True)
 jar=source/'runtime/bin/ascii2gdsii.jar'
 if str(java) not in plan['refs'] or digest(java)!=plan['refs'][str(java)]:raise ValueError('Java is not bound')
 if digest(jar) not in plan['refs'].values():raise ValueError('converter is not bound')
 destination.mkdir();(destination/'runtime/bin').mkdir(parents=True)
 shutil.copyfile(jar,destination/'runtime/bin/ascii2gdsii.jar');(destination/'runtime/bin/java').symlink_to(java)
 shutil.copyfile(source/'run.py',destination/'run.py')
 watchdog=(source/'watchdog.py').read_text()
 watchdog=watchdog.replace('start=time.monotonic(); seen=set();', 'os.nice(19)\nstart=time.monotonic(); seen=set();').replace('time.sleep(.02)','time.sleep(.2)')
 watchdog+='\nsys.exit(0 if result.get("status")=="TERMINAL" and result.get("controllerExit")==0 and result.get("groupsAbsent") is True else 1)\n'
 (destination/'watchdog.py').write_text(watchdog)
 plan['sourceSupervisorSha256']=plan['supervisorSha256'];plan['supervisorSha256']=digest(destination/'watchdog.py')
 (destination/'pv-inputs').mkdir();(destination/'pv-output').mkdir()
 shutil.copyfile(source/'pv-inputs/nand.sp',destination/'pv-inputs/nand.sp')
 if digest(destination/'pv-inputs/nand.sp') not in plan['refs'].values():raise ValueError('PV reference is not bound')
 def relocate(value):
  if isinstance(value,str):return value.replace(str(source)+'/',str(destination)+'/')
  if isinstance(value,list):return [relocate(x) for x in value]
  return value
 for key in ['argv','pvArgv','cwd']:plan[key]=relocate(plan[key])
 plan['parentReplay']={'path':str(source),'planSha256':expected_plan_sha256}
 (destination/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
 return plan

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--source-capsule',required=True);parser.add_argument('--source-plan-sha256',required=True)
 parser.add_argument('--run-root',required=True);parser.add_argument('--execute',action='store_true')
 a=parser.parse_args();plan=prepare(a.source_capsule,a.source_plan_sha256,a.run_root)
 root=P(a.run_root).absolute()
 print(json.dumps({'prepared':True,'runRoot':str(root),'planSha256':digest(root/'plan.json'),'nativeStarted':bool(a.execute),'scope':plan['scope']}),flush=True)
 if a.execute:os.execv('/usr/bin/taskset',['taskset','-c','41','/usr/bin/python3',str(root/'watchdog.py')])
 return 0
if __name__=='__main__':raise SystemExit(main())

"""Find a contiguous interval sufficient for infeasibility, keeping global symbols."""
from pathlib import Path
import re
from m02_interdigit_boolean_replay import NAME,boolean_query,solve,checked,read,ref,save
import argparse
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('capture',type=Path)
parser.add_argument('output',type=Path)
parser.add_argument('--nets',nargs='+',help='Retain only constraints involving the selected nets')
args=parser.parse_args()
source=args.capture.resolve()
formula=checked(read(source)['formula']).read_text()
symbols,body,original=boolean_query(formula)
commands=re.split(r'(?=^\(assert )',body,flags=re.M)
decl=commands[0]
assertions=commands[1:]
if args.nets:
    selected=set(args.nets)
    owners={b:n[1:].split('_',1)[0] for n,b in symbols.items()}
    if not selected.issubset(set(owners.values())):
        parser.error('Requested net missing from native formula')
    assertions=[clause for clause in assertions
                if all(owners[b] in selected for b in re.findall(r'\bb\d+\b',clause))]
position={}
for n,b in symbols.items():
    m=re.search(r'\((\d+), \d+(?:, \d+)?\)\|$',n)
    position[b]=int(m[1]) if m else None
extents=[]
for clause in assertions:
    xs=[position[b] for b in re.findall(r'\bb\d+\b',clause) if position[b] is not None]
    extents.append((min(xs),max(xs)) if xs else (10000,-1))
assert len(commands)-1==original.count('(assert ')
observations={}
def check(left,right):
    key=f'{left}-{right}'
    if key not in observations:
        subset=[c for c,(a,b) in zip(assertions,extents) if left<=a and b<=right]
        query='(set-option :timeout 15000)\n'+decl+''.join(subset)+'\n(check-sat-using (then simplify propagate-values solve-eqs card2bv bit-blast sat))'
        status=solve(query)
        if status not in ('sat','unsat'):
            raise RuntimeError((key,status))
        observations[key]=dict(status=status,assertions=len(subset))
        print(key,status,flush=True)
    return observations[key]['status']
start,end=0,max(x for x in position.values() if x is not None)
def publish(status,left,right):
    save(args.output.resolve(),dict(source=ref(source),formula=read(source)['formula'],script=ref(Path(__file__).resolve()),
         translator=ref(Path(boolean_query.__code__.co_filename).resolve()),left=left,right=right,
         status=status,windows=observations,selectedNets=args.nets))

if check(start,end)=='sat':
    publish('sat',None,None)
    raise SystemExit(0)
lo,hi=start,end
while lo<hi:
    mid=(lo+hi)//2
    if check(start,mid)=='unsat': hi=mid
    else: lo=mid+1
right=lo
lo,hi=start,right
while lo<hi:
    mid=(lo+hi+1)//2
    if check(mid,right)=='unsat': lo=mid
    else: hi=mid-1
left=lo
assert check(left,right)=='unsat'
assert left==right or (check(left+1,right)=='sat' and check(left,right-1)=='sat')
publish('unsat',left,right)

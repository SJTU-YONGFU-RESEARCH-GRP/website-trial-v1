"""Deterministic local Python import closure for isolated continuation tools."""
import ast,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent

def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def closure(roots):
 pending=[Path(x).resolve() for x in roots];done=set()
 while pending:
  p=pending.pop()
  if p in done:continue
  if p.parent!=HERE or not p.is_file() or p.suffix!='.py':raise ValueError('invalid local helper '+str(p))
  done.add(p)
  for node in ast.walk(ast.parse(p.read_text(),filename=str(p))):
   names=[]
   if isinstance(node,ast.Import):names=[a.name for a in node.names]
   elif isinstance(node,ast.ImportFrom) and node.level==0 and node.module:names=[node.module]
   for name in names:
    candidate=HERE/(name.split('.')[0]+'.py')
    if candidate.is_file():pending.append(candidate.resolve())
 return {str(p):digest(p) for p in sorted(done)}
def require(bindings,roots):
 for p,h in closure(roots).items():
  if bindings.get(p)!=h:raise ValueError('missing transitive local helper '+p)

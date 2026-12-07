import itertools,json,subprocess,tempfile,unittest
from pathlib import Path
class ExactCutwidthTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory();cls.exe=Path(cls.tmp.name)/'cutwidth';source=Path(__file__).with_name('m02_7t_cutwidth_v1.cpp')
  subprocess.run(['/usr/bin/g++','-O2','-std=c++17',str(source),'-o',str(cls.exe)],check=True,timeout=20,capture_output=True)
 @classmethod
 def tearDownClass(cls):cls.tmp.cleanup()
 def run_graph(self,n,edges):
  masks=[sum(1<<i for i in edge) for edge in edges];data=f'{n} {len(edges)}\n'+' '.join(['100']*n)+'\n'+' '.join(map(str,masks))+'\n';p=subprocess.run([str(self.exe)],input=data,text=True,capture_output=True,check=True,timeout=3);r=json.loads(p.stdout)
  def peak(order):
   left=set();worst=0
   for i in order[:-1]:
    left.add(i);worst=max(worst,sum(bool(set(e)&left) and bool(set(e)-left) for e in edges))
   return worst
  expected=min(peak(order) for order in itertools.permutations(range(n)));self.assertEqual(r['minimumPeakCutwidth'],expected);self.assertEqual(peak(r['orderIndices']),expected);self.assertEqual(sorted(r['orderIndices']),list(range(n)))
 def test_path(self):self.run_graph(5,[(0,1),(1,2),(2,3),(3,4)])
 def test_cycle_and_shared_control(self):self.run_graph(5,[(0,1),(1,2),(2,0),(2,3),(3,4),(4,2),(0,3,4)])
 def test_full_hyperedges_and_singleton(self):self.run_graph(5,[(0,1,2,3,4),(0,2,4),(1,3),(2,)])
 def test_rejects_excess_nodes(self):
  p=subprocess.run([str(self.exe)],input='22 0\n',text=True,capture_output=True,timeout=3);self.assertEqual(p.returncode,2)
if __name__=='__main__':unittest.main()

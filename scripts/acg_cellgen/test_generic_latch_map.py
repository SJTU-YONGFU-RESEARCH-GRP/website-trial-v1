import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from generic_latch_map import build_map, _latch
from support_role_resolver import lef_blocks, lib_groups

ROOT = Path('/home/duhaochen/dtco-m0-inputs/sky130-bundle/physical')
P = 'sky130_fd_sc_hd__dlxtp_1'
N = 'sky130_fd_sc_hd__dlxtn_1'

def fixture(rename=False):
    cells = lib_groups((ROOT/'orfs_sky130_fd_sc_hd__tt_025C_1v80.lib').read_text(), 'cell')
    macros = lef_blocks((ROOT/'sky130_fd_sc_hd_merged.lef').read_text(), 'MACRO')
    lib = ''.join('cell ("'+n+'") {\n'+cells[n]+'\n}\n' for n in (P,N))
    lef = ''.join('MACRO '+n+'\n'+macros[n]+'\nEND '+n+'\n' for n in (P,N))
    p, n = P, N
    if rename:
        p, n = 'research_plain_p', 'research_plain_n'
        lef, lib = lef.replace(P,p).replace(N,n), lib.replace(P,p).replace(N,n)
    m = {'schemaVersion':'acg.common-role-manifest.v1', 'support':{'schemaVersion':'acg.support-role-manifest.v1','candidates':[]}, 'latchCandidates':[
        {'cell':p,'data':'D','enable':'GATE','output':'Q','polarity':'P'},
        {'cell':n,'data':'D','enable':'GATE_N','output':'Q','polarity':'N'}]}
    return lef,lib,json.dumps(m),p,n

class LatchMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.official = fixture()
        cls.alternate = fixture(True)

    def test_official_and_other_namespace_yosys_and_simulation(self):
        for lef,lib,m,p,n in (self.official,self.alternate):
            with self.subTest(p=p), tempfile.TemporaryDirectory() as tmp:
                t=Path(tmp)
                mapping,report=build_map('',lef,lib,m)
                self.assertFalse(report['eligibleForFlow'])
                self.assertEqual(mapping,build_map('',lef,lib,m)[0])
                (t/'map.v').write_text(mapping)
                (t/'input.v').write_text('module top(input e,d, output reg p,n); always @* if(e) p=d; always @* if(!e) n=d; endmodule\n')
                (t/'models.v').write_text(f'module {p}(input D,GATE, output reg Q); always @* if(GATE) Q=D; endmodule\nmodule {n}(input D,GATE_N, output reg Q); always @* if(!GATE_N) Q=D; endmodule\n')
                subprocess.run(['yosys','-Q','-T','-p',f'read_verilog {t}/input.v; hierarchy -top top; proc; techmap; techmap -map {t}/map.v; write_verilog -noattr {t}/mapped.v'],check=True,capture_output=True,text=True)
                output=(t/'mapped.v').read_text()
                self.assertIn(p,output); self.assertIn(n,output)
                (t/'tb.v').write_text('module tb; reg e=0,d=0; wire p,n; reg rp,rn; top dut(e,d,p,n); always @* if(e) rp=d; always @* if(!e) rn=d; integer i; initial begin for(i=0;i<16;i=i+1) begin e=i[1]; d=i[0]; #1; if(i>3 && (p !== rp || n !== rn)) $fatal(1,"mismatch"); end $finish; end endmodule\n')
                subprocess.run(['iverilog','-g2012','-s','tb','-o',str(t/'sim'),str(t/'mapped.v'),str(t/'models.v'),str(t/'tb.v')],check=True,capture_output=True,text=True)
                subprocess.run(['vvp',str(t/'sim')],check=True,capture_output=True,text=True)

    def test_compact_and_conflicting_sequential_groups(self):
        valid = 'latch("IQ","IQ_N") { data_in:"D"; enable:"GATE"; }'
        self.assertEqual(_latch(valid)[1]['enable'], 'GATE')
        for suffix in (' ff("S","SN") { next_state:"D"; }',
                       '\nff_bank("S","SN") { next_state:"D"; }',
                       ' latch("OTHER","OTHER_N") { data_in:"D"; enable:"!GATE"; }',
                       '\nlatch_bank("S","SN") { data_in:"D"; enable:"GATE"; }'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                _latch(valid + suffix)
        with self.assertRaises(ValueError):
            _latch('latch("IQ","IQ_N") { data_in:"D"; enable:"GATE"; clear:"CLR"; }')

    def test_wrong_polarity_missing_pin_and_async_fail(self):
        lef,lib,m,_,_=self.official
        with self.assertRaisesRegex(ValueError,'polarity mismatch'):
            build_map('',lef,lib.replace('enable : "!GATE_N"','enable : "GATE_N"',1),m)
        with self.assertRaisesRegex(ValueError,'missing pin|signal pins|polarity mismatch'):
            obj=json.loads(m); obj['latchCandidates'][0]['data']='MISSING'; build_map('',lef,lib,json.dumps(obj))
        with self.assertRaisesRegex(ValueError, 'duplicate Liberty pin|unexpected or missing Liberty signal pins'):
            build_map('', lef, lib.replace('cell (\"'+P+'\") {', 'cell (\"'+P+'\") { pin (\"EXTRA\") { direction : input; }', 1), m)
        with self.assertRaisesRegex(ValueError, 'duplicate Liberty cell'):
            build_map('', lef, lib.rstrip() + ' cell (\"extra\") {}', m)
        with self.assertRaisesRegex(ValueError,'unsupported latch'):
            build_map('',lef,lib.replace('data_in : "D";', 'data_in : "D";\n clear : "!D";',1),m)

if __name__=='__main__': unittest.main()

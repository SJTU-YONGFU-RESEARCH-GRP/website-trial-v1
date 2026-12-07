import unittest
import test_research_buffer_supply_binding_v1 as base
import research_selected_supply_binding_v2 as s

def data():
    circuits=dict(base.C);lib=base.library();lef=base.lef()
    for m,names in s.FF.items():
        ports=' '.join(names)+' VDD VSS';circuits[m]='.SUBCKT '+m+' '+ports+'\nM1 VDD CLK Q VDD sky130_fd_pr__pfet_01v8_hvt L=1\nM2 VSS CLK Q VSS sky130_fd_pr__nfet_01v8 L=1\n.ENDS '+m
        pins=''.join('pin ('+n+') { direction : '+('output' if n=='Q' else 'input')+'; }\n' for n in names)
        lib=lib[:-1]+'cell ('+m+') { ff (IQ, IQN) { clocked_on : "CLK"; next_state : "D"; }\n'+pins+'}\n}'
        physical=[]
        for n in (*names,'VDD','VSS'):
            d='INOUT' if n in ('VDD','VSS') else ('OUTPUT' if n=='Q' else 'INPUT');u={'VDD':'POWER','VSS':'GROUND'}.get(n,'SIGNAL')
            physical.append('PIN '+n+'\n DIRECTION '+d+' ;\n USE '+u+' ;\nEND '+n+'\n')
        lef+='MACRO '+m+'\n'+''.join(physical)+'END '+m+'\n'
    return lib,lef,circuits
class BindingTest(unittest.TestCase):
    def test_all_five_preserve_sequential(self):
        lib,lef,c=data();out=s.derive(lib,lef,c)
        self.assertEqual(out.count('pg_type : primary_power'),5)
        self.assertEqual(out.count('related_power_pin : "VDD"'),15)
        self.assertEqual(out.count('ff (IQ, IQN) { clocked_on : "CLK"; next_state : "D"; }'),2)
    def test_reject_incorrect_sequential_body_and_lef(self):
        lib,lef,c=data();m='research_composed_dff_reset';c[m]=c[m].replace('VDD CLK Q VDD','VDD CLK Q VSS')
        with self.assertRaises(ValueError):s.derive(lib,lef,c)
        lib,lef,c=data()
        with self.assertRaises(ValueError):s.derive(lib,lef.replace('USE POWER','USE GROUND'),c)
    def test_reject_missing_or_changed_comb(self):
        lib,lef,c=data();del c[base.N]
        with self.assertRaises(ValueError):s.derive(lib,lef,c)
        lib,lef,c=data();c[base.B]=c[base.B].replace('n A VDD VDD','n A VSS VDD')
        with self.assertRaises(ValueError):s.derive(lib,lef,c)
if __name__=='__main__':unittest.main()

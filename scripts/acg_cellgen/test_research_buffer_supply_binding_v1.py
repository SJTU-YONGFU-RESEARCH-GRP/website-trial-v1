import unittest
import research_buffer_supply_binding_v1 as s

N='sky130_fd_sc_hd__nand2_1_w3_0_disp1'; I='sky130_inverter_w1_0'; B=s.MASTER
C={B:'.SUBCKT '+B+' VSS A Y VDD\nM1 n A VDD VDD sky130_fd_pr__pfet_01v8_hvt L=1\nM2 Y n VDD VDD sky130_fd_pr__pfet_01v8_hvt L=1\nM3 VSS A n VSS sky130_fd_pr__nfet_01v8 L=1\nM4 VSS n Y VSS sky130_fd_pr__nfet_01v8 L=1\n.ENDS '+B,
I:'.SUBCKT '+I+' VDD Y VSS A\nM1 VDD A Y VDD sky130_fd_pr__pfet_01v8_hvt L=1\nM2 VSS A Y VSS sky130_fd_pr__nfet_01v8 L=1\n.ENDS '+I,
N:'.SUBCKT '+N+' VSS A B Y VDD\nM1 Y B VDD VDD sky130_fd_pr__pfet_01v8_hvt L=1\nM2 VDD A Y VDD sky130_fd_pr__pfet_01v8_hvt L=1\nM3 n B VSS VSS sky130_fd_pr__nfet_01v8 L=1\nM4 Y A n VSS sky130_fd_pr__nfet_01v8 L=1\n.ENDS '+N}
def library():
    cells=[]
    for master,inputs,func in [(B,['A'],'A'),(I,['A'],'!A'),(N,['A','B'],'!(A & B)')]:
        pins=''.join('pin ('+n+') { direction : input; }\n' for n in inputs)
        cells.append('cell ('+master+') { area : 1;\n'+pins+'pin (Y) { direction : output; function : "'+func+'"; }\n}')
    return 'library (x) {\n'+'\n'.join(cells)+'\n}'
def lef():
    out=[]
    for master,names in s.MASTERS.items():
        p=[]
        for n in (*names,'VDD','VSS'):
            d='INOUT' if n in ('VDD','VSS') else ('OUTPUT' if n=='Y' else 'INPUT');u={'VDD':'POWER','VSS':'GROUND'}.get(n,'SIGNAL')
            p.append('PIN '+n+'\n DIRECTION '+d+' ;\n USE '+u+' ;\nEND '+n+'\n')
        out.append('MACRO '+master+'\n'+''.join(p)+'END '+master+'\n')
    return ''.join(out)
class BindingTest(unittest.TestCase):
    def test_all_three_supply_declarations(self):
        output=s.derive(library(),lef(),C)
        self.assertEqual(output.count('pg_type : primary_power'),3)
        self.assertEqual(output.count('related_power_pin : "VDD"'),7)
        self.assertIn('function : "!(A & B)"',output)
    def test_reject_wrong_extracted_supply(self):
        data=dict(C);data[B]=data[B].replace('n A VDD VDD','n A VSS VDD')
        with self.assertRaises(ValueError):s.derive(library(),lef(),data)
    def test_reject_crossed_lef_and_changed_function(self):
        with self.assertRaises(ValueError):s.derive(library(),lef().replace('USE POWER','USE GROUND',1),C)
        with self.assertRaises(ValueError):s.derive(library().replace('function : "A"','function : "!A"',1),lef(),C)
    def test_reject_missing_circuit(self):
        with self.assertRaises(ValueError):s.derive(library(),lef(),{B:C[B]})
if __name__=='__main__':unittest.main()

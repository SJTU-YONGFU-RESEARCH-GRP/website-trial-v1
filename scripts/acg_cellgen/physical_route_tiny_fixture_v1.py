"""Deterministic fixture-only DEF and SDC for pinned ORFS route capability.

No Ibex scope/lineage or physical qualification is claimed.
"""
from pathlib import Path

def render():
 lines=['VERSION 5.8 ;','DIVIDERCHAR "/" ;','BUSBITCHARS "[]" ;','DESIGN acg_route_tiny ;','UNITS DISTANCE MICRONS 1000 ;','DIEAREA ( 0 0 ) ( 92000 27200 ) ;','ROW row0 unithd 0 5440 N DO 200 BY 1 STEP 460 0 ;','COMPONENTS 10 ;']
 for i in range(10):lines.append(f'- u{i} sky130_fd_sc_hd__inv_1 + PLACED ( {4600+4600*i} 5440 ) N ;')
 lines += ['END COMPONENTS','PINS 4 ;','- clk_i + NET clk0 + DIRECTION INPUT + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( 2300 3400 ) N ;','- data_i + NET data0 + DIRECTION INPUT + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( 2300 17000 ) N ;','- clk_o + NET clk5 + DIRECTION OUTPUT + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( 60000 3400 ) N ;','- data_o + NET data5 + DIRECTION OUTPUT + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( 60000 17000 ) N ;','END PINS','NETS 12 ;']
 for prefix,base in [('clk',0),('data',5)]:
  for j in range(6):
   src=f'( PIN {prefix}_i )' if j==0 else f'( u{base+j-1} Y )'
   dst=f'( PIN {prefix}_o )' if j==5 else f'( u{base+j} A )'
   lines.append(f'- {prefix}{j} {src} {dst} ;')
 lines += ['END NETS','END DESIGN']
 sdc='create_clock -name core_clk -period 100 [get_ports clk_i]\nset_input_transition 0.1 [all_inputs]\nset_clock_transition 0.1 [all_clocks]\nset_propagated_clock [all_clocks]\n'
 return '\n'.join(lines)+'\n',sdc

def write(out):
 root=Path(out)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute output required')
 root.mkdir(parents=True);d,s=render();(root/'fixture.def').write_text(d);(root/'fixture.sdc').write_text(s)
if __name__=='__main__':
 import sys;write(sys.argv[1])

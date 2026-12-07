.subckt sky130_fd_sc_hd__nor2_1 A B VSS VDD Y
*.PININFO A:I B:I VSS:B VDD:B Y:O
X0 net_1 A VDD VDD pmos w=1u l=0.15u
X1 Y A VSS VSS nmos w=0.65u l=0.15u
X2 VSS B Y VSS nmos w=0.65u l=0.15u
X3 Y B net_1 VDD pmos w=1u l=0.15u
.ends sky130_fd_sc_hd__nor2_1

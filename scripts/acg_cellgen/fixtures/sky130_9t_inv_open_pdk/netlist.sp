.subckt sky130_inverter A Y VDD VSS
*.PININFO A:I Y:O VDD:B VSS:B
XMP0 Y A VDD VDD sky130_fd_pr__pfet_01v8_hvt w=1u l=0.15u
XMN0 Y A VSS VSS sky130_fd_pr__nfet_01v8 w=0.65u l=0.15u
.ends sky130_inverter

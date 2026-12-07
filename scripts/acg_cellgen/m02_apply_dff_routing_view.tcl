read_db $::env(M02_SOURCE_DB)
write_def $::env(M02_SOURCE_DEF)
read_lef -library $::env(M02_VIEW_LEF)

set db [ord::get_db]
set block [ord::get_db_block]
set target research_nand_dff_reset_v1
set src [[$db findLib merged] findMaster $target]
set dst [[$db findLib diagnostic-reset] findMaster $target]
set replaced 0
foreach inst [$block getInsts] {
 if {[[$inst getMaster] getName] ne $target} {continue}
 if {[[$inst getMaster] getId] != [$src getId] || [[[$inst getMaster] getLib] getName] ne "merged"} {error "Unexpected source master"}
 foreach it [$inst getITerms] {$it clearPrefAccessPoints}
 if {![$inst swapMaster $dst]} {error "Master substitution failed"}
 incr replaced
}
puts "Substituted $replaced instances"
if {$replaced < 1} {error "Unexpected instance count"}
odb::dbMaster_destroy $src
write_db $::env(M02_VIEW_DB)

read_liberty $::env(CORNER_LIB)
read_db $::env(PHYS)/6_final.odb
read_sdc $::env(PHYS)/6_final.sdc
read_spef $::env(PHYS)/6_final.spef
if {$::env(MODE) eq "flags"} {set_case_analysis 1 [get_ports {ui_in[7]}]} else {set_case_analysis 0 [get_ports {ui_in[7]}]}
if {$::env(MODE) eq "shift"} {set_case_analysis 1 [get_ports {ui_in[6]}]} else {set_case_analysis 0 [get_ports {ui_in[6]}]}
report_parasitic_annotation
report_checks -path_delay min_max -digits 6
report_worst_slack -max -digits 6
report_worst_slack -min -digits 6

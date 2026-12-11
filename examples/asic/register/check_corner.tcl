read_liberty $::env(CORNER_LIB)
read_db $::env(PHYS)/6_final.odb
read_sdc $::env(PHYS)/6_final.sdc
read_spef $::env(PHYS)/6_final.spef
report_parasitic_annotation
report_checks -path_delay min_max -digits 6
report_worst_slack -max -digits 6
report_worst_slack -min -digits 6

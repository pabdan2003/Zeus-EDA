set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE -pins Metal4
add_pdn_stripe -grid grid -layer Metal1 -width 0.44 -pitch 7.56 -offset 0 -followpins
add_pdn_stripe -grid grid -layer Metal4 -width 1.6 -pitch 38.88 -offset 5
add_pdn_connect -grid grid -layers {Metal1 Metal4}

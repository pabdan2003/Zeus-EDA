create_clock -name clk -period 20 [get_ports clk]
set_input_delay 2 -clock clk [get_ports {ui_in* uio_in* ena rst_n}]
set_output_delay 2 -clock clk [all_outputs]

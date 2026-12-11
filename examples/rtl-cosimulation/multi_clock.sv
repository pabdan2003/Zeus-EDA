module multi_clock (
    input logic fast_clk,
    input logic slow_clk,
    input logic data_in,
    output logic fast_q,
    output logic slow_q
);
    always_ff @(posedge fast_clk)
        fast_q <= data_in;
    always_ff @(posedge slow_clk)
        slow_q <= data_in;
endmodule

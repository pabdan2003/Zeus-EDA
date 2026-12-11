module nodalab_register (
    input logic clk,
    input logic data_in,
    output logic data_out
);
    always_ff @(posedge clk)
        data_out <= data_in;
endmodule

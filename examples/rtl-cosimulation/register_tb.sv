`timescale 1ns/1ps

module register_tb;
    logic clk = 0;
    logic data_in = 0;
    wire data_out;

    nodalab_register dut(.*);
    always #5 clk = ~clk;

    initial begin
        $dumpfile("register.vcd");
        $dumpvars(0, register_tb);
        @(negedge clk);
        if (data_out !== 1'b0) $fatal(1, "Failed to capture zero");
        data_in = 1;
        @(negedge clk);
        if (data_out !== 1'b1) $fatal(1, "Failed to capture one");
        data_in = 1'bx;
        @(negedge clk);
        if (data_out !== 1'bx) $fatal(1, "Failed to propagate X");
        $display("Register test passed");
        $finish;
    end
endmodule

`timescale 1ns/1ps
module coverage_tb;
  logic clk=0, d=0, q;
  int seed;
  always #5 clk = ~clk;
  always_ff @(posedge clk) q <= d;
  assert property (@(posedge clk) d |=> q);
  initial begin
    if (!$value$plusargs("seed=%d", seed)) seed=1;
    repeat (4) begin
      @(negedge clk);
      d = ~d;
      #1;
      if (seed == 7) $display("seed-seven coverage point");
    end
    assert (q == 1) else $fatal(1, "regression assertion");
    assert (!$test$plusargs("fail")) else $fatal(1, "intentional assertion");
    $finish;
  end
endmodule

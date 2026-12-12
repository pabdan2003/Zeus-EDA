`timescale 1ns/1ps
module core_tb;
 reg [7:0] a,b;
 reg [2:0] op;
 wire [7:0] y;
 wire z,n,c,v;
 alu_core dut(a,b,op,y,z,n,c,v);
 integer x,k,bad,errors;
 reg [8:0] expected;
 reg ov;
 initial begin
   errors=0;
   for(k=0;k<8;k=k+1) begin
     bad=0; op=k;
     for(x=0;x<65536;x=x+1) begin
       {a,b}=x;
       case(op)
         0: expected={1'b0,a}+b;
         1: expected=9'd256+a-b;
         2: expected=a&b;
         3: expected=a|b;
         4: expected={1'b0,a[6:0],1'b0};
         5: expected=a>>1;
         default: expected=0;
       endcase
       ov=(op==0)&&(a[7]==b[7])&&(expected[7]!=a[7]);
       #1;
       if ({c,y,z,n,v} !== {expected,expected[7:0]==0,expected[7],ov}) begin
         if(!bad) $display("op=%d A=%d B=%d got=%d expected=%d",op,a,b,y,expected[7:0]);
         bad=bad+1;
       end
     end
     $display("op=%d failures=%d",op,bad);
     errors=errors+bad;
   end
   $display("vectors=524288 failures=%d",errors);
   if(errors) $fatal(1,"ALU mismatch");
   $finish;
 end
endmodule

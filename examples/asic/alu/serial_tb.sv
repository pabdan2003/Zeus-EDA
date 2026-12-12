`timescale 1ns/1ps
module serial_tb;
 reg clk=0,rst=1;
 reg [7:0] ui=0;
 wire [7:0] y,io,oe;
 tt_um_alu_dgarciag44 dut(.ui_in(ui),.uo_out(y),.uio_in(8'b0),.uio_out(io),.uio_oe(oe),.ena(1'b1),.clk(clk),.rst_n(rst));
 always #10 clk=~clk;
 task load_byte(input sel,input [7:0] value);
   integer j;
   for(j=7;j>=0;j=j-1) begin
     @(negedge clk); ui={5'b0,1'b1,sel,value[j]};
   end
 endtask
 integer x,k;
 reg [7:0] a,b;
 reg [8:0] r;
 reg ov;
 initial begin
  #1 rst=0; #35 rst=1;
  for(x=0;x<256;x=x+1) begin
   a=x; b=(x==170)?85:(x*73+19);
   load_byte(0,a); load_byte(1,b);
   @(negedge clk);
   for(k=0;k<8;k=k+1) begin
    ui=k<<3;
    case(k)
     0:r={1'b0,a}+b;
     1:r=9'd256+a-b;
     2:r=a&b;
     3:r=a|b;
     4:r={1'b0,a[6:0],1'b0};
     5:r=a>>1;
     default:r=0;
    endcase
    ov=(k==0)&&(a[7]==b[7])&&(a[7]!=r[7]);
    #10;
    if({y,io,oe}!=={r[7:0],16'b0}) $fatal(1,"A=%d B=%d op=%d got=%d expected=%d",a,b,k,y,r[7:0]);
    ui[7]=1; #10;
    if(y!=={4'b0,ov,r[8],r[7],r[7:0]==0}) $fatal(1,"flags");
    ui[7:6]=2'b01; #10;
    if(y!==(k[0]?a>>1:a<<1)) $fatal(1,"shift");
   end
  end
  $display("Serial checks passed: 6144");
  $finish;
 end
endmodule

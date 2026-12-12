module check(input [7:0] a,b,input [2:0] op,output ok);
 wire [7:0] y;
 wire z,n,c,v;
 alu_core dut(a,b,op,y,z,n,c,v);
 wire [8:0] r = op==0 ? {1'b0,a}+b :
                op==1 ? 9'd256+a-b :
                op==2 ? {1'b0,a&b} :
                op==3 ? {1'b0,a|b} :
                op==4 ? {1'b0,a[6:0],1'b0} :
                op==5 ? {2'b0,a[7:1]} : 9'b0;
 wire ov=(op==0)&&(a[7]==b[7])&&(a[7]!=r[7]);
 assign ok={c,y,z,n,v}=={r,r[7:0]==0,r[7],ov};
endmodule

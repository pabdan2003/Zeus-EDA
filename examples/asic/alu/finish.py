"""Replace only ORFS dummy Metal2/3 tiles on the SG13G2 ALU."""
import sys
from pathlib import Path
import klayout.db as db

layout=db.Layout()
layout.read(sys.argv[1])
top=layout.top_cell()
if top.name!='tt_um_alu_dgarciag44' or layout.dbu!=0.001 or top.bbox()!=db.Box(0,0,202080,154980):
    raise ValueError('Unexpected ALU layout or units')
if Path(sys.argv[2]).exists():
    raise FileExistsError(sys.argv[2])
for m in (10,30):
    fill=layout.layer(m,22)
    layout.cell(top.name+'_DEF_FILL').shapes(fill).clear()
    avoid=db.Region()
    for layer,purpose in [(m,0),(m,2),(m,22),(m,23),(m,24),(26,0),(160,0)]:
        avoid+=db.Region(top.begin_shapes_rec(layout.layer(layer,purpose)))
    avoid=avoid.merged().sized(460)
    tiles=db.Region()
    for x in range(600,199480,2550):
        for y in range(600,152380,2550):
            tiles.insert(db.Box(x,y,x+2000,y+2000))
    top.shapes(fill).insert(tiles.not_interacting(avoid))
    coverage=sum(db.Region(top.begin_shapes_rec(layout.layer(m,p))).area() for p in (0,22))/top.bbox().area()
    print(m,coverage)
layout.write(sys.argv[2])

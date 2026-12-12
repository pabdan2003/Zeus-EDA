"""Compare standard-cell placement areas in flat SG13G2 top cells."""
import sys
import klayout.db as db

for filename in sys.argv[1:]:
    layout = db.Layout()
    layout.read(filename)
    top = layout.top_cell()
    cells = [i.cell for i in top.each_inst() if i.cell.name.startswith('sg13g2_')
             and not i.cell.name.startswith(('sg13g2_fill','sg13g2_decap','sg13g2_tap'))]
    boundary = layout.find_layer(189,4)
    if not cells or boundary is None:
        raise ValueError('Expected SG13G2 standard cells and prBoundary')
    area = sum(c.bbox(boundary).area() for c in cells) * layout.dbu**2
    print(filename, top.bbox(), len(cells), sum(c.name.startswith('sg13g2_df') for c in cells), area)

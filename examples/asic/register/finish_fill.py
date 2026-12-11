"""Finish the 100 × 100 µm SG13G2 register using KLayout's geometry engine."""

import argparse
from pathlib import Path

import klayout.db as db


def finish(source, output):
    layout = db.Layout()
    layout.read(str(source))
    top = layout.top_cell()
    if top is None or top.name != 'nodalab_register' or top.dbbox() != db.DBox(0, 0, 100, 100):
        raise ValueError('Expected the 100 × 100 µm nodalab_register layout.')
    if output.exists():
        raise FileExistsError(output)

    def units(value):
        return round(value / layout.dbu)

    def exclusions(layers, gap):
        region = db.Region()
        for layer, datatype in layers:
            region += db.Region(top.begin_shapes_rec(layout.layer(layer, datatype)))
        return region.merged().sized(units(gap))

    def fill(layer, size, pitch, forbidden, area):
        shapes = top.shapes(layout.layer(layer, 22))
        forbidden.merge()
        width, height = size
        x0, y0, x1, y1 = area
        for x in range(units(x0), units(x1 - width) + 1, units(pitch[0])):
            for y in range(units(y0), units(y1 - height) + 1, units(pitch[1])):
                tile = db.Box(x, y, x + units(width), y + units(height))
                if (db.Region(tile) & forbidden).is_empty():
                    shapes.insert(tile)

    # Keep active fill clear of wells and leave a separate band for poly fill.
    active = exclusions([(1, 0), (5, 0), (6, 0), (26, 0), (31, 0), (32, 0), (46, 21), (1, 23)], 1.5)
    fill(1, (3.4, 3.4), (4.45, 4.45), active, (1, 1, 99, 91))
    poly = exclusions([(1, 0), (1, 22), (5, 0), (5, 22), (6, 0), (14, 0), (26, 0),
                       (28, 0), (31, 0), (32, 21), (5, 23)], 1.15)
    fill(5, (5, 1.4), (5.9, 2.6), poly, (1, 91, 99, 99))

    keepout = exclusions([(26, 0), (160, 0)], 1.05)
    for metal in (8, 10, 30, 50, 67):
        existing = exclusions([(metal, purpose) for purpose in (0, 2, 22, 23, 24)], .45)
        fill(metal, (2, 2), (2.55, 2.55), existing + keepout, (1, 1, 99, 99))

    layout.write(str(output))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    finish(args.source, args.output)

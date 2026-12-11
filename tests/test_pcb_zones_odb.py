from io import BytesIO
from pathlib import Path
import tarfile
from zipfile import ZipFile

from PyQt6.QtCore import QPointF

from nodalab.pcb import PcbBoard, PcbFootprint, PcbPad, PcbTrack, PcbVia
from nodalab.pcb_fabrication import manufacturing_archive, odb_archive
from nodalab.pcb_zones import PcbZone
from tests.test_pcb_fabrication import _APP  # Ensure Qt font geometry is available.


def _fill_board():
    ground = [PcbFootprint(name, 'R', '', '', x, 5, 0, 2, 2,
                           [PcbPad(1, 0, 0, 'GND')])
              for name, x in (('J1', 5), ('J2', 15))]
    return PcbBoard(outline=(0, 0, 20, 15), footprints=ground,
                    zones=[PcbZone('GND', 'F.Cu', ((0, 0), (20, 0), (20, 15), (0, 15)))])


def test_zone_reliefs_clearance_ratsnest_and_regeneration():
    board = _fill_board()
    board.vias.append(PcbVia(10, 9, 'VCC'))
    island, = board.zone_islands()
    path = island.path()
    assert path.contains(QPointF(5.0, 6.1))  # Thermal spoke.
    assert not path.contains(QPointF(5.82, 5.82))  # Thermal cutout.
    assert not path.contains(QPointF(10.0, 9.0))
    assert not path.contains(QPointF(.1, .1))
    assert not board.unrouted_connections()
    assert not board.check_drc()
    snapshot = board.to_dict()
    assert PcbBoard.from_dict(snapshot).zones == board.zones

    obstacle = PcbTrack('VCC', 'F.Cu', .4, [(10, 0.6), (10, 14.4)])
    assert board.routing_error(obstacle) is None  # The plane moves aside for a new trace.
    board.tracks.append(obstacle)
    assert not board.zone_islands()[0].path().contains(QPointF(10, 5))


def test_zone_priority_and_island_connectivity():
    board = _fill_board()
    board.zones.append(PcbZone('VCC', 'F.Cu', ((9, 0), (11, 0), (11, 15), (9, 15)),
                               gap=.5, priority=10))
    high, left, right = board.zone_islands()
    assert high.net == 'VCC'
    assert {left.net, right.net} == {'GND'}
    assert len(board.unrouted_connections()) == 1  # Two islands of the same polygon stay separate.
    assert not left.path().intersects(high.path())
    assert not right.path().intersects(high.path())
    assert not [violation for violation in board.check_drc() if violation.severity == 'error']


def test_odb_records_refer_to_the_same_nets_and_features():
    board = _fill_board()
    board.vias.append(PcbVia(10, 9, 'GND'))
    board.footprints.append(PcbFootprint('H1', 'H', '', '', 13, 11, 0, 2, 2,
        [PcbPad(1, 0, 0, '?', width_mm=2, height_mm=2, drill_mm=1, pad_type='npth')]))
    data = odb_archive(board)
    assert data == odb_archive(board)
    with tarfile.open(fileobj=BytesIO(data), mode='r:gz') as archive:
        def read(name):
            return archive.extractfile('nodalab/' + name).read().decode()

        assert 'ODB_VERSION_MAJOR=8' in read('misc/info')
        assert 'TYPE=SOLDER_MASK' in read('matrix/matrix')
        assert 'TYPE=NON_PLATED' in read('steps/pcb/layers/non_plated/tools')
        assert 'P 13.000000 4.000000' in read('steps/pcb/layers/non_plated/features')
        assert 'P 10.000000 6.000000' in read('steps/pcb/layers/plated/features')
        assert 'TOP 0 5.000000 10.000000' in read('steps/pcb/layers/comp_+_top/components')
        eda = read('steps/pcb/eda/data')
        assert 'NET GND' in eda
        assert 'SNT PLN S E 0' in eda
        assert 'SNT VIA' in eda
        assert 'FID H 11' in eda
        assert '$1 GND' in read('steps/pcb/netlists/cadnet/netlist')
        top = read('steps/pcb/layers/top/features')
        assert 'OB ' in top and ' H\n' in top
    with ZipFile(BytesIO(manufacturing_archive(board))) as archive:
        assert archive.read('F.Cu.gbr').count(b'G36*') > archive.read('B.Cu.gbr').count(b'G36*')


def test_keepouts_split_pours_and_prevent_new_copper():
    board = _fill_board()
    board.zones.append(PcbZone('?', 'F.Cu', ((9, 0), (11, 0), (11, 15), (9, 15)),
                               keepout=True))
    left, right = board.zone_islands()
    assert all(not island.path().contains(QPointF(8.9, 5)) for island in (left, right))
    track = PcbTrack('GND', 'F.Cu', .4, [(5, 5), (15, 5)])
    assert 'keepout' in board.routing_error(track)
    board.tracks.append(track)
    assert any(item.code == 'keepout' for item in board.check_drc())


def test_detached_copper_is_preserved_only_when_requested():
    from dataclasses import replace

    board = _fill_board()
    board.footprints.pop()
    board.zones.append(PcbZone('?', 'F.Cu', ((9, 0), (11, 0), (11, 15), (9, 15)),
                               keepout=True))
    assert len(board.zone_islands()) == 2
    board.zones[0] = replace(board.zones[0], remove_islands=True)
    island, = board.zone_islands()
    assert island.path().contains(QPointF(5, 6))
    assert not island.path().contains(QPointF(15, 6))


def test_mechanical_dxf_uses_millimetres_and_the_fabrication_origin():
    from nodalab.pcb_fabrication import mechanical_dxf

    board = PcbBoard(outline=(20, 30, 15, 10), vias=[PcbVia(24, 33, 'GND')])
    board.footprints.append(PcbFootprint('H1', 'H', '', '', 27, 32, 0, 2, 2,
        [PcbPad(1, 0, 0, '?', drill_mm=1, pad_type='npth')]))
    drawing = mechanical_dxf(board)
    assert b'$INSUNITS\n70\n4\n' in drawing
    assert b'90\n4\n70\n1\n' in drawing
    assert b'8\nPTH\n100\nAcDbCircle\n10\n4.000000\n20\n7.000000\n30\n0\n40\n0.150000' in drawing
    assert b'8\nNPTH\n100\nAcDbCircle\n10\n7.000000\n20\n8.000000\n30\n0\n40\n0.500000' in drawing

from dataclasses import replace
from io import BytesIO
import tarfile
from zipfile import ZipFile

import pytest
from PyQt6.QtCore import QPointF

from nodalab.pcb import PcbBoard, PcbFootprint, PcbPad, PcbTrack
from nodalab.pcb_fabrication import (cnc_archive, electrical_test_netlist, fabrication_geometry,
                                     manufacturing_archive, mechanical_dxf, odb_archive, step_assembly)
from nodalab.pcb_high_speed import impedance, tuned_points
from nodalab.pcb_pair import track_lengths
from nodalab.pcb_stack import default_stack
from nodalab.ui.pcb_impedance import PcbImpedanceDialog
from nodalab.ui.pcb_preview import PcbPreview
from tests.test_pcb_fabrication import _APP


def multilayer_vias():
    board = PcbBoard(outline=(0, 0, 24, 16))
    board.set_stackup(default_stack(6))
    for x, a, b in [(5, 'F.Cu', 'In1.Cu'), (10, 'In2.Cu', 'In3.Cu'), (15, 'In4.Cu', 'B.Cu')]:
        via = board.new_via(x, 7, 'A', (a, b))
        assert board.routing_error(via) is None
        board.vias.append(via)
    return board


def test_partial_vias_change_connectivity_without_touching_other_layers():
    board = multilayer_vias()
    assert [board.via_extent(via)[1] for via in board.vias] == ['blind', 'buried', 'blind']
    top = PcbTrack('B', 'F.Cu', .3, [(8, 7), (12, 7)])
    assert board.routing_error(top) is None
    assert 'clearance' in board.routing_error(replace(top, layer='In2.Cu'))
    same_xy = board.new_via(5, 7, 'B', ('In3.Cu', 'B.Cu'))
    assert board.routing_error(same_xy) is None
    same_xy.layers = ('In1.Cu', 'In2.Cu')
    assert 'drill clearance' in board.routing_error(same_xy)
    same_xy.layers = ('F.Cu', 'B.Cu')
    assert 'all copper layers' in board.routing_error(same_xy)

    pads = [PcbPad(1, 0, 0, 'A', pad_type='smd', drill_mm=0, layers=(layer,))
            for layer in ('F.Cu', 'In1.Cu', 'In2.Cu')]
    board.footprints = [
        PcbFootprint(f'J{i}', 'R', '', '', x, 7, 0, 2, 2, [pad])
        for i, (x, pad) in enumerate(zip((3, 6, 9), pads), 1)]
    board.tracks.append(PcbTrack('A', 'F.Cu', .25, [(3, 7), (5, 7)]))
    assert sorted(map(len, board._routing_groups('A'))) == [1, 2]
    persisted = PcbBoard.from_dict(board.to_dict())
    assert persisted.vias[1].layers == ('In2.Cu', 'In3.Cu')
    with pytest.raises(ValueError, match='Move or remove vias'):
        board.set_stackup(default_stack(4))


def test_exporters_carry_the_real_drill_span_and_preview_shows_only_opening_side():
    board = multilayer_vias()
    expected = {'Blind-L1-L2.drl', 'Buried-L3-L4.drl', 'Blind-L5-L6.drl'}
    with ZipFile(BytesIO(manufacturing_archive(board))) as out:
        assert set(name for name in out.namelist() if name.endswith('.drl')) == expected
        assert b'FileFunction,Plated,3,4,Buried' in out.read('Buried-L3-L4.drl')
    with tarfile.open(fileobj=BytesIO(odb_archive(board))) as out:
        matrix = out.extractfile('nodalab/matrix/matrix').read()
        assert b'NAME=DRILL_L3_L4\nPOLARITY=POSITIVE\nSTART_NAME=INNER2\nEND_NAME=INNER3' in matrix
        eda = out.extractfile('nodalab/steps/pcb/eda/data').read()
        assert b' drill_l3_l4' in eda and b'FID H ' in eda
    testpoints = electrical_test_netlist(board).splitlines()
    assert [line[74:80] for line in testpoints if line[:3] == b'307'] == [b'L01L02', b'L03L04', b'L05L06']
    assert b'8\nPTH_L3_L4\n100\nAcDbCircle' in mechanical_dxf(board)
    assert step_assembly(board).count(b'MANIFOLD_SOLID_BREP') == 5
    with pytest.raises(ValueError, match='through holes'):
        cnc_archive(fabrication_geometry(board))
    preview = PcbPreview(board)
    top, bottom = preview._surfaces['F.Cu'], preview._surfaces['B.Cu']
    assert not top.contains(QPointF(5, 7)) and bottom.contains(QPointF(5, 7))
    assert top.contains(QPointF(10, 7)) and bottom.contains(QPointF(10, 7))
    assert top.contains(QPointF(15, 7)) and not bottom.contains(QPointF(15, 7))


def test_tune_hits_target_preserves_endpoints_and_can_work_around_obstacles():
    board = PcbBoard(outline=(0, 0, 30, 20))
    track = PcbTrack('A', 'F.Cu', .25, [(3, 10), (27, 10)])
    obstacle = PcbTrack('B', 'F.Cu', .4, [(2, 11), (28, 11)])
    board.tracks = [track, obstacle]
    points = tuned_points(board, track, 28.0, 3.0)
    assert points[0] == track.points[0] and points[-1] == track.points[-1]
    assert min(y for _, y in points) < 8
    candidate = replace(track, points=points)
    assert track_lengths([candidate]) == pytest.approx([28.0], abs=1e-8)
    assert board.routing_error(candidate) is None
    assert track.points == [(3, 10), (27, 10)]
    with pytest.raises(ValueError, match='No legal meander'):
        tuned_points(board, track, 28.0, .1)


def test_impedance_for_microstrip_and_symmetric_stripline():
    board = PcbBoard()
    board.set_stackup(tuple(replace(layer, relative_permittivity=4.3)
                            if i % 2 else layer for i, layer in enumerate(default_stack(4))))
    top = impedance(board, 'F.Cu', ['In1.Cu'], .6, .5)
    h = board.stackup[1].thickness
    assert top['height_mm'] == pytest.approx(h)
    assert top['single_ohms'] == pytest.approx(63.0316654, rel=.005)
    assert top['differential_ohms'] < 2 * top['single_ohms']
    inner = impedance(board, 'In1.Cu', ['F.Cu', 'In2.Cu'], .35, .3)
    assert inner['differential_ohms'] == pytest.approx(87.9945627, rel=.01)
    with pytest.raises(ValueError, match='asymmetric'):
        impedance(board, 'In1.Cu', ['F.Cu', 'B.Cu'], .35)
    with pytest.raises(ValueError, match='permittivity'):
        impedance(PcbBoard(), 'F.Cu', ['B.Cu'], .8)
    dialog = PcbImpedanceDialog(board, 'In1.Cu', .35)
    dialog.calculate()
    assert 'Ω' in dialog.result.text()


def test_autorouter_can_use_an_explicit_blind_span():
    from nodalab.pcb_autoroute import route_path
    from nodalab.pcb_zones import PcbZone

    board = PcbBoard(outline=(0, 0, 20, 12))
    board.set_stackup(default_stack(4))
    board.zones.append(PcbZone('?', 'B.Cu', ((0, 0), (20, 0), (20, 12), (0, 12)), keepout=True))
    args = (board, .25, (3, 6), (16, 6), ('F.Cu',), ('In1.Cu',),
            'A', board.copper_layers, False)
    assert route_path(*args) is None
    route = route_path(*args, ('F.Cu', 'In1.Cu'))
    assert route is not None
    assert {point[2] for point in route} == {'F.Cu', 'In1.Cu'}

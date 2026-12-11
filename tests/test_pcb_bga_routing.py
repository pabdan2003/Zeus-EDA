from dataclasses import replace
from io import BytesIO, StringIO
import tarfile
from zipfile import ZipFile

from PyQt6.QtCore import QPointF

from nodalab.pcb import PcbBoard, PcbFootprint, PcbPad, PcbRule, PcbTrack
from nodalab.pcb_fabrication import electrical_test_netlist, manufacturing_archive, odb_archive
from nodalab.pcb_routing import bga_escape, import_bga, shove_tracks
from nodalab.pcb_stack import default_stack
from nodalab.ui.pcb_editor import PcbEditorWidget
from tests.test_pcb_fabrication import _APP


def test_microvia_rule_checks_depth_and_adjacency_and_preserves_technology():
    board = PcbBoard(outline=(0, 0, 20, 20))
    board.set_stackup(default_stack(4))
    laser = board.new_via(4, 6, 'A', ('F.Cu', 'In1.Cu'), 'laser')
    assert 'depth' in board.routing_error(laser)
    board.set_stackup(tuple(replace(layer, thickness=.08) if i == 1 else layer
                            for i, layer in enumerate(board.stackup)))
    assert board.routing_error(laser) is None
    assert 'adjacent' in board.routing_error(replace(laser, layers=('F.Cu', 'In1.Cu', 'In2.Cu')))
    assert 'annular ring' in board.routing_error(replace(laser, diameter_mm=.16))
    board.vias.append(laser)
    assert PcbBoard.from_dict(board.to_dict()).vias == [laser]
    with ZipFile(BytesIO(manufacturing_archive(board))) as output:
        assert b'PROCESS=LASER' in output.read('Laser-L1-L2.drl')
    with tarfile.open(fileobj=BytesIO(odb_archive(board))) as output:
        assert b'TYPE=VIA\nTYPE2=LASER' in output.extractfile('nodalab/steps/pcb/layers/laser_l1_l2/tools').read()


def test_full_bga_dogbone_escape_preserves_ball_names_on_the_board_and_in_exports():
    board = PcbBoard(outline=(0, 0, 30, 24), rules=PcbRule(.10, .10, .20, .20))
    board.set_stackup(tuple(replace(layer, thickness=.08) if i == 1 else layer
                            for i, layer in enumerate(default_stack(4))))
    grid = 'ball,x_mm,y_mm,net\n' + ''.join(
        f'{chr(65 + i)}{j + 1},{j * .8},{i * .8},N{i}{j}\n' for i in range(4) for j in range(4))
    fp = import_bga(StringIO(grid), 'U1', .32, QPointF(15, 12))
    board.footprints.append(fp)
    tracks, vias, failed = bga_escape(board, fp, 'In1.Cu', 'laser', .125)
    assert len(vias) == 16 and len(tracks) == 32 and not failed
    assert not board.tracks
    board.tracks.extend(tracks)
    board.vias.extend(vias)
    assert not [v for v in board.check_drc() if v.severity == 'error']
    assert bga_escape(board, fp, 'In1.Cu', 'laser', .125) == ([], [], [])
    assert PcbBoard.from_dict(board.to_dict()).footprints[0].pads[-1].label == 'D4'
    line = next(line for line in electrical_test_netlist(board).splitlines() if b'U1    -D4' in line)
    assert line[:3] == b'327'


def trace_case():
    board = PcbBoard(width_mm=25, height_mm=15, outline=(0, 0, 25, 15))
    board.footprints = [PcbFootprint(f'J{i}', 'R', '', '', x, y, 0, .4, .4,
                        [PcbPad(1, 0, 0, net, .25, .25, drill_mm=0, pad_type='smd', layers=('F.Cu',))])
                        for i, (net, x, y) in enumerate((('A', 4, 5), ('A', 21, 5),
                                                       ('B', 2, 5.4), ('B', 23, 5.4),
                                                       ('C', 2, 5.95), ('C', 23, 5.95)), 1)]
    board.tracks = [PcbTrack('B', 'F.Cu', .25, [(2, 5.4), (23, 5.4)]),
                    PcbTrack('C', 'F.Cu', .25, [(2, 5.95), (23, 5.95)])]
    return board


def test_shove_commits_multiple_traces_atomically_and_undo_or_cancel_restores_them():
    board = trace_case()
    before = board.to_dict()
    route = PcbTrack('A', 'F.Cu', .25, [(4, 5), (21, 5)])
    moves = shove_tracks(board, route)
    assert set(moves) == {0, 1}
    assert board.to_dict() == before
    assert all(track.points[0] == board.tracks[i].points[0]
               and track.points[-1] == board.tracks[i].points[-1] for i, track in moves.items())
    editor = PcbEditorWidget(board=board)
    editor.shove_enabled.setChecked(True)
    editor.set_route_mode(True)
    editor._route_click(QPointF(4, 5))
    editor._update_route_preview(QPointF(21, 5))
    assert len(editor._shove_preview) == 2
    editor.cancel_route()
    assert not editor._shove_preview and board.to_dict() == before
    editor._route_click(QPointF(4, 5))
    editor._route_click(QPointF(21, 5))
    assert len(editor.board.tracks) == 3
    assert not [violation for violation in editor.board.check_drc() if violation.severity == 'error']
    assert editor.undo()
    assert editor.board.to_dict() == before
    editor.close()


def test_shove_a_via_moves_its_attached_tracks_on_both_layers():
    board = PcbBoard(outline=(0, 0, 24, 16))
    board.vias.append(board.new_via(12, 6.4, 'B'))
    board.tracks = [PcbTrack('B', 'F.Cu', .25, [(12, 11), (12, 6.4)]),
                    PcbTrack('B', 'B.Cu', .25, [(12, 6.4), (19, 9)])]
    route = PcbTrack('A', 'F.Cu', .25, [(4, 6), (20, 6)])
    moved = shove_tracks(board, route)
    assert set(moved) == {0, 1, 2}
    new_via = moved[2]
    center = (new_via.x_mm, new_via.y_mm)
    assert center == moved[0].points[-1] == moved[1].points[0]
    assert moved[0].points[0] == (12, 11) and moved[1].points[-1] == (19, 9)
    after = replace(board, tracks=[moved[0], moved[1], route], vias=[new_via])
    assert not [v for v in after.check_drc() if v.severity == 'error']

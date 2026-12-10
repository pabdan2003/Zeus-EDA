import pytest

from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication
from nodalab.pcb import PcbBoard, PcbFootprint, PcbPad, PcbTrack
from nodalab.pcb_model import PcbModel
from nodalab.pcb_pair import differential_tracks
from nodalab.ui.pcb_editor import PcbEditorWidget
from nodalab.ui.pcb_preview import PcbPreview

_APP = QApplication.instance() or QApplication([])


def _board():
    return PcbBoard(outline=(0, 0, 40, 30), footprints=[
        PcbFootprint(ref, 'test', '', '', x, 10, 0, 2, 4, [
            PcbPad(1, 0, -1, 'P', .65, .65, drill_mm=.2),
            PcbPad(2, 0, 1, 'N', .65, .65, drill_mm=.2)])
        for ref, x in [('A', 4), ('B', 36)]
    ])


def test_route_differential_pair_validates_both_and_undoes_together():
    editor = PcbEditorWidget(board=_board())
    try:
        editor.set_pair_gap(.25)
        for x, y in ((4, 9), (4, 11), (36, 9), (36, 11)):
            editor._pair_click(QPointF(x, y))
        assert [(track.net, track.layer) for track in editor.board.tracks] == [
            ('P', 'F.Cu'), ('N', 'F.Cu')]
        first, second = editor.board.tracks
        assert second.points[1][1] - first.points[1][1] == pytest.approx(.5)
        assert editor.pair_gap is None
        assert editor.undo()
        assert not editor.board.tracks
    finally:
        editor.close()


def test_pair_rejects_obstacles_and_swapped_targets():
    board = _board()
    source = [(net, QPointF(4, y)) for net, y in [('P', 9), ('N', 11)]]
    swap = [(net, QPointF(36, y)) for net, y in [('P', 11), ('N', 9)]]
    with pytest.raises(ValueError, match='crosses'):
        differential_tracks(board, 'F.Cu', .25, .25, source, swap)
    target = [(net, QPointF(36, y)) for net, y in [('P', 9), ('N', 11)]]
    obstacle = PcbTrack('OTHER', 'F.Cu', .25, [(20, 4), (20, 17)])
    board.tracks.append(obstacle)
    with pytest.raises(ValueError, match='OTHER'):
        differential_tracks(board, 'F.Cu', .25, .25, source, target)
    assert board.tracks == [obstacle]


def test_component_mesh_is_portable_and_rendered_in_preview():
    board = _board()
    board.footprints[0].model_3d = PcbModel.from_dict({
        'name': 'part.step',
        'vertices': [[0, 0, 0], [3, 0, 1], [0, 3, 1]],
        'faces': [[0, 1, 2]],
        'colors': [[200, 80, 50]],
        'offset': [2, -1, 0],
        'rotation': [0, 0, 90],
    })
    restored = PcbBoard.from_dict(board.to_dict())
    assert restored.footprints[0].model_3d == board.footprints[0].model_3d
    preview = PcbPreview(restored)
    assert preview._models['F.Cu']
    assert not preview.grab().isNull()
    assert restored.footprints[1].model_3d is None

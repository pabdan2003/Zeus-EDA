import pytest

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QColor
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


def test_footprint_move_defers_scene_refresh_until_positions_are_set(monkeypatch):
    editor = PcbEditorWidget(board=_board())
    try:
        moved = editor._footprint_items['A']
        prior = editor.scene.sceneRect()
        refreshed = []
        original = editor.refresh_ratsnest

        def record_refresh():
            refreshed.append(moved.pos())
            original()

        monkeypatch.setattr(editor, 'refresh_ratsnest', record_refresh)
        moved.setPos(QPointF(24, 20))
        moved.setPos(QPointF(45, 18))
        assert moved.footprint.x_mm == 45
        assert moved.footprint.y_mm == 18
        assert editor.scene.sceneRect() == prior and not refreshed
        _APP.processEvents()
        assert refreshed == [QPointF(45, 18)]
        assert editor.scene.sceneRect().contains(QPointF(65, 18))
    finally:
        editor.close()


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
    assert len(preview._faces) == 1
    assert not preview.grab().isNull()
    assert restored.footprints[1].model_3d is None


def test_board_occludes_step_mesh_by_depth_on_both_sides():
    board = PcbBoard(outline=(0, 0, 20, 20), footprints=[
        PcbFootprint('R1', 'R', '', '', 10, 10, 0, 8, 6, silkscreen=[]),
    ])
    board.footprints[0].model_3d = PcbModel(
        'two faces.step',
        ((-4, -4, 2), (4, -4, 2), (0, 4, 2),
         (-4, -4, -4), (4, -4, -4), (0, 4, -4)),
        ((0, 1, 2), (3, 4, 5)), ((255, 0, 0), (0, 0, 255)),
    )
    for layer in board.layers:
        if layer.name == 'F.Mask':
            layer.color = '#765086'
        elif layer.name == 'B.Mask':
            layer.color = '#b5763e'
    preview = PcbPreview(board)
    preview.resize(520, 400)
    for back, expected_mask in ((False, '#765086'), (True, '#b5763e')):
        preview.view_side(back)
        image = preview.grab().toImage()
        center = image.pixelColor(image.width() // 2, image.height() // 2)
        if back:
            assert center.blue() > 200 and center.red() == 0
        else:
            assert center.red() > 200 and center.blue() == 0
        edge = image.pixelColor(image.width() // 2 + image.height() // 5,
                                image.height() // 2)
        assert edge == QColor(expected_mask)

import os
from io import BytesIO
from zipfile import ZipFile

import pytest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication

from nodalab.pcb import PcbBoard, PcbFootprint, PcbPad, PcbTrack, PcbVia
from nodalab.pcb_fabrication import cnc_archive, fabrication_geometry, paint_transfer


_APP = QApplication.instance() or QApplication([])


def sample_board():
    return PcbBoard(
        outline=(10, 20, 30, 18),
        footprints=[PcbFootprint('J1', 'R', '', '', 15, 25, 90, 3, 3,
                                 [PcbPad(1, 2, 0, 'VCC', drill_mm=.8)])],
        tracks=[PcbTrack('VCC', 'F.Cu', 1, [(15, 27), (22, 27)]),
                PcbTrack('SIG', 'B.Cu', .5, [(22, 33), (31, 33)])],
        vias=[PcbVia(22, 27, 'VCC', drill_mm=.6, diameter_mm=1.6)],
    )


def test_pcb_transfer_mirrors_copper_and_drills_at_physical_scale():
    geometry = fabrication_geometry(sample_board())
    for mirror in (False, True):
        image = QImage(300, 180, QImage.Format.Format_RGB32)
        image.fill(0xffffffff)
        painter = QPainter(image)
        try:
            painter.scale(10, 10)
            painter.translate(-10, -20)
            paint_transfer(painter, geometry, 'F.Cu', mirror, False)
        finally:
            painter.end()

        def color(x, y):
            return image.pixelColor(299 - x if mirror else x, y).name()

        assert color(50, 70) == '#ffffff'  # Drilled pad
        assert color(57, 70) == '#000000'  # Pad and track copper
        assert color(80, 65) == '#000000'  # 1 mm track at 10 px/mm
        assert color(80, 64) == '#ffffff'
        assert color(150, 130) == '#ffffff'  # Back copper
        assert color(120, 70) == '#ffffff'  # Via drill


def test_cnc_archive_uses_one_board_origin_for_vectors_and_drill_tools():
    geometry = fabrication_geometry(sample_board())
    with ZipFile(BytesIO(cnc_archive(geometry))) as archive:
        assert set(archive.namelist()) == {
            'front-copper.svg', 'back-copper.svg', 'outline.svg', 'drills.drl'}
        front = archive.read('front-copper.svg').decode()
        back = archive.read('back-copper.svg').decode()
        edge = archive.read('outline.svg').decode()
        for svg in (front, back, edge):
            assert 'width="30mm" height="18mm" viewBox="0 0 30 18"' in svg
        assert front != back
        # The routed pad and overlapping trace export as a single outline.
        assert front.count('d="M') == 1 and front.count(' M') == 0
        drill = archive.read('drills.drl').decode()
        assert 'T01C0.600000\nT02C0.800000' in drill
        assert 'T01\nX12.000000Y11.000000\nT02\nX5.000000Y11.000000' in drill


def test_cnc_requires_outline_and_rejects_uncontained_copper():
    with pytest.raises(ValueError, match='Define the PCB area'):
        fabrication_geometry(PcbBoard())
    board = sample_board()
    board.outline = (10, 20, 10, 18)
    with pytest.raises(ValueError, match='inside the PCB area'):
        cnc_archive(fabrication_geometry(board))


def test_print_and_export_commands_are_in_file_menu_when_pcb_is_active(monkeypatch):
    from PyQt6.QtWidgets import QApplication, QPushButton

    from main import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    try:
        print_action = window._shared_actions['print']
        assert not print_action.shortcut().isEmpty()
        assert all(not action.isVisible() for action in window._pcb_file_actions)
        window._open_pcb_editor()
        app.processEvents()
        editor = window._active_pcb_editor()
        invoked = []
        monkeypatch.setattr(editor, 'print_copper', lambda: invoked.append('print'))
        monkeypatch.setattr(editor, 'export_gerber', lambda: invoked.append('gerber'))
        monkeypatch.setattr(editor, 'export_odb', lambda: invoked.append('odb'))
        monkeypatch.setattr(editor, 'export_ipc356', lambda: invoked.append('ipc356'))
        monkeypatch.setattr(editor, 'export_step', lambda: invoked.append('step'))
        monkeypatch.setattr(editor, 'export_dxf', lambda: invoked.append('dxf'))
        monkeypatch.setattr(editor, 'export_cnc', lambda: invoked.append('cnc'))
        monkeypatch.setattr(editor, 'export_bom', lambda: invoked.append('bom'))
        assert print_action.isEnabled()
        print_action.trigger()
        for action in window._pcb_file_actions:
            assert action.isVisible()
            action.trigger()
        assert invoked == ['print', 'gerber', 'odb', 'ipc356', 'dxf', 'step', 'cnc', 'bom']
        assert all(not button.text().startswith(('Print', 'Export'))
                   for button in editor.board_page.findChildren(QPushButton))
    finally:
        window.close()


def test_gerber_and_excellon_export_share_origin_and_separate_plating():
    from nodalab.pcb import PcbText
    from nodalab.pcb_fabrication import manufacturing_archive

    board = sample_board()
    board.footprints.append(PcbFootprint(
        'H1', 'H', '', '', 13, 34, 0, 4, 4,
        [PcbPad(1, 0, 0, '?', width_mm=3, height_mm=3, drill_mm=2, pad_type='npth')]))
    board.footprints.append(PcbFootprint(
        'U1', 'R', '', '', 30, 27, 0, 2, 2,
        [PcbPad(1, 0, 0, 'OUT', width_mm=1.6, height_mm=1.2, drill_mm=0,
                pad_type='smd', layers=('F.Cu',))]))
    board.texts.append(PcbText('TOP', 29, 35))
    data = manufacturing_archive(board)
    assert data == manufacturing_archive(board)
    with ZipFile(BytesIO(data)) as archive:
        assert len(archive.namelist()) == 11
        front = archive.read('F.Cu.gbr').decode()
        edge = archive.read('Edge.Cuts.gbr').decode()
        assert '%TF.FileFunction,Copper,L1,Top*%' in front
        assert '%FSLAX46Y46*%' in front
        assert 'X5000000Y11000000D02*' in front
        assert 'X12000000Y11000000D01*' in front
        assert 'X0Y0D01*' in edge and 'X30000000Y18000000D01*' in edge
        assert 'G36*' in archive.read('F.Paste.gbr').decode()
        assert 'G36*' not in archive.read('B.Paste.gbr').decode()
        assert '%TF.FilePolarity,Negative*%' in archive.read('F.Mask.gbr').decode()
        pth = archive.read('PTH.drl').decode()
        npth = archive.read('NPTH.drl').decode()
        assert 'X5.000000Y11.000000' in pth and 'X12.000000Y11.000000' in pth
        assert 'T01C2.000000' in npth and 'X3.000000Y4.000000' in npth
        assert 'X3.000000Y4.000000' not in pth


def test_net_rules_round_trip_and_apply_symmetric_clearance():
    from nodalab.pcb import PcbNetRule, PcbVia

    board = sample_board()
    board.rules.net_rules['VCC'] = PcbNetRule(.8, .65, .9)
    restored = PcbBoard.from_dict(board.to_dict())
    assert restored.rules.net_rules == board.rules.net_rules
    assert restored.rules.for_net('VCC') == (.8, .65, .9)
    assert restored.rules.for_net('SIGNAL') == (.2, .2, .3)
    board.rules.net_rules['SIG'] = PcbNetRule(.01, .01, .01)
    assert board.rules.for_net('SIG') == (.2, .2, .3)
    assert board.new_via(35, 30, 'VCC').drill_mm == .9
    assert board.routing_error(PcbVia(35, 30, 'VCC'))
    trial = PcbTrack('OTHER', 'F.Cu', .25, [(18, 28.3), (21, 28.3)])
    assert board.routing_error(trial) == 'Copper clearance to net VCC'
    board.tracks.append(trial)
    assert any(violation.code == 'clearance' for violation in board.check_drc())


def test_autoroute_increases_width_for_a_net_rule():
    from nodalab.pcb import PcbNetRule
    from nodalab.ui.pcb_editor import PcbEditorWidget

    board = sample_board()
    board.footprints.append(PcbFootprint(
        'U2', 'R', '', '', 28, 25, 0, 2, 2,
        [PcbPad(1, 0, 0, 'VCC', drill_mm=0, pad_type='smd', layers=('F.Cu',))]))
    board.rules.net_rules['VCC'] = PcbNetRule(.45, .65, .3)
    editor = PcbEditorWidget(board=board)
    try:
        assert editor.track_width_mm == .25
        before = len(board.tracks)
        assert editor.autoroute()
        assert len(board.tracks) > before
        assert all(track.width_mm == .65 for track in board.tracks[before:])
        assert not board.unrouted_connections()
    finally:
        editor.close()

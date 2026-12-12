import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox
from main import MainWindow
from nodalab.engine.native_exchange import inspect_exchange, write_layout
from nodalab.ui.silicon import Change

APP = QApplication.instance() or QApplication([])


def test_gds_preserves_and_edits_hierarchy(tmp_path):
    cell = {'shapes': [{'layer': [8,0], 'xy': [[0,0],[20,0],[20,10],[0,0]]}]}
    parent = {'shapes': [{'ref':'PART', 'xy':[[100,200]]},
                         {'layer':[10,0], 'xy':[[0,0],[10,10]], 'width':5}]}
    raw = write_layout(b'', {'PART':cell, 'TOP':parent})
    design = inspect_exchange(raw, 'layout')
    assert design['top'] == ['TOP']
    assert design['dbu_m'] == 1e-9
    cells = {c['name']: c for c in design['cells']}
    for c in cells.values():
        for i,shape in enumerate(c['shapes']):
            shape['original'] = i
    assert write_layout(raw, cells) == raw
    cells['TOP']['shapes'][0]['xy'] = [[310,220]]
    cells['TOP']['shapes'][1].update(width=42, layer=[7,3])
    cells['PART']['shapes'].clear()
    changed = inspect_exchange(write_layout(raw,cells), 'layout')
    part, top = changed['cells']
    assert not part['shapes']
    assert top['shapes'][0]['xy'] == [[310,220]]
    assert top['shapes'][1]['layer'] == [7,3]
    assert top['shapes'][1]['width'] == 42


def test_layout_gestures_and_save(tmp_path, monkeypatch):
    w = MainWindow(launch=True)
    w.show()
    w.activateWindow()
    try:
        for key, kind in [('E','schematic'),('P','pcb'),('I','silicon')]:
            APP.processEvents()
            QTest.keySequence(APP.focusWidget() or w, QKeySequence('Ctrl+Shift+'+key))
            assert w._active_tab()['kind'] == kind
        s = w._silicon
        c = s.canvas
        view = c.viewport()
        s.modes.buttons()[1].click()
        QTest.mousePress(view,Qt.MouseButton.LeftButton,pos=QPoint(80,80))
        QTest.mouseRelease(view,Qt.MouseButton.LeftButton,pos=QPoint(230,170))
        assert not s.history.isClean()
        s.select_btn.click()
        QTest.mousePress(view,Qt.MouseButton.LeftButton,pos=QPoint(130,110))
        QTest.mouseRelease(view,Qt.MouseButton.LeftButton,pos=QPoint(160,110))
        assert s.history.index() == 2
        s.history.undo()
        s.history.redo()
        s.history.push(Change(s,'CHILD',None,[]))
        s.add({'layer':[8,0],'xy':[[0,0],[10,10]],'width':4,'cap':0})
        s.cells.setCurrentText('TOP')
        s.add(dict(ref='CHILD',xy=[[0,0]],scale=1,angle=0,mirror=False,rows=1,cols=1))
        s.file = tmp_path / 'layout.gds'
        assert w._save_circuit()
        assert s.history.isClean()
        s.load(s.file)
        assert len(s.library['TOP']['shapes']) == 2
        assert s.library['CHILD']['shapes'][0]['width'] == 4
        s.add({'layer':[8,0],'xy':[[0,0],[20,20]],'width':1,'cap':0})
        monkeypatch.setattr(QMessageBox,'question',lambda *a: QMessageBox.StandardButton.Cancel)
        w._close_sheet(w.tab_widget.currentIndex())
        assert w._is_silicon_tab()
        s.history.undo()
        w._close_sheet(w.tab_widget.currentIndex())
        assert w.tab_widget.count() == 2
    finally:
        if hasattr(w,'_silicon'):
            w._silicon.history.setClean()
        w.close()


def test_silicon_trackpad_pan_and_mouse_zoom():
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QTabBar
    w = MainWindow(launch=True)
    w.show()
    try:
        w._start_route('schematic')
        w._open_silicon()
        APP.processEvents()
        canvas = w._silicon.canvas
        pos = QPoint(140, 120)

        def wheel(pixels, angle):
            event = QWheelEvent(QPointF(pos), QPointF(canvas.viewport().mapToGlobal(pos)),
                                pixels, angle, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            APP.sendEvent(canvas.viewport(), event)
            assert event.isAccepted()

        scale = canvas.transform().m11()
        origin = canvas.mapToScene(pos)
        wheel(QPoint(25, -40), QPoint(5, -10))
        assert canvas.transform().m11() == scale
        assert canvas.mapFromScene(origin) == pos + QPoint(25, -40)
        anchor = canvas.mapToScene(pos)
        wheel(QPoint(), QPoint(0, 120))
        assert canvas.transform().m11() > scale
        assert (canvas.mapFromScene(anchor) - pos).manhattanLength() <= 2
        tabs = w.tab_widget.tabBar()
        tabs.moveTab(1, 0)
        tabs.tabButton(0, QTabBar.ButtonPosition.RightSide).click()
        assert w.tab_widget.count() == 1
        assert w.scene is not None
    finally:
        w.close()

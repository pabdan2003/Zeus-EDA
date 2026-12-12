"""Navigation must not replace a project when switching contexts."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication, QPushButton
from main import MainWindow

APP = QApplication.instance() or QApplication([])


def test_home_linked_project_and_silicon():
    w = MainWindow(launch=True)
    try:
        assert w._pages.currentWidget() is w._home
        assert not w.scene.components
        assert w._component_toolbar.isHidden()
        buttons = w._home.findChildren(QPushButton, 'route')
        buttons[0].click()
        assert w._pages.currentWidget() is w._editor
        assert w._shared_actions['asic_route'] not in w._tools_menu.actions()
        assert w._shared_actions['bode'] in w._tools_menu.actions()
        schematic = w.scene
        schematic.place_component('R', QPointF(), name='R1')
        w._flow_button.click()
        board = w._active_pcb_editor()
        assert board.source_scene is schematic and board.board.footprints
        assert w._shared_actions['bode'] not in w._tools_menu.actions()
        assert w._pcb_autoroute_action in w._tools_menu.actions()
        w._shared_actions['silicon'].trigger()
        assert w.tab_widget.currentWidget() is w._silicon
        assert w.tab_widget.count() == 3
        assert not w._silicon.isWindow()
        assert w._pcb_toolbar.isHidden()
        assert w._shared_actions['asic_route'] in w._silicon_menu.actions()
        w._show_home()
        w._home.resume.click()
        assert w._is_silicon_tab()
        w._navigate("pcb")
        assert w._active_pcb_editor() is board
        w._navigate('schematic')
        assert w.scene is schematic and w.scene.components[0].name == 'R1'
        w._add_sheet()
        assert w.tab_widget.tabText(3) == 'Sheet 2'
    finally:
        w.close()


def test_standalone_pcb_launch():
    w = MainWindow(launch=True)
    try:
        w._home.findChildren(QPushButton, 'workspaceCard')[1].click()
        assert w._is_pcb_tab() and not w._schematic_sheets()
        assert w._active_pcb_editor().source_scene is None
        assert not w._active_pcb_editor().board.footprints
    finally:
        w.close()


def test_rtl_route(monkeypatch):
    w = MainWindow(launch=True)
    try:
        jobs = []
        monkeypatch.setattr(w, '_open_eda_job', jobs.append)
        w._start_route('rtl')
        w._flow_button.click()
        assert jobs == ['rtl']
    finally:
        w.close()

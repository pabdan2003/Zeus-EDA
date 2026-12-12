"""Project launcher and workspace navigation."""
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, Qt, QPointF, QSettings
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QScrollArea, QStackedWidget, QVBoxLayout, QWidget)
from nodalab.paths import ASSETS
from nodalab.pcb import PcbBoard
from .style import COLORS
from .monochrome_icons import line_icon


def recent_files(path=None):
    if QCoreApplication.applicationName() != 'NODALAB':
        return []
    settings = QSettings('NODALAB', 'NODALAB')
    files = settings.value('recentDesigns', [], type=list)
    if path:
        name = str(Path(path).absolute())
        files = [name] + [p for p in files if p != name]
        settings.setValue('recentDesigns', files[:10])
    return [Path(p) for p in files if Path(p).is_file()]


class Diagram(QWidget):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        self.setFixedHeight(96)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(self.width()/2 - 84, 4)
        p.setPen(QPen(QColor(COLORS['panel_brd']), 1.5))
        for x in range(-60, 230, 12):
            for y in range(8, 90, 12):
                p.drawPoint(x, y)

        def pen(key='component', width=2):
            p.setPen(QPen(QColor(COLORS[key]), width, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

        def trace(*points):
            p.drawPolyline(QPolygonF([QPointF(*pair) for pair in points]))

        pen()
        if self.kind == 'schematic':
            trace((10,32),(58,32),(58,16),(114,44),(58,72),(58,32))
            p.drawLine(10,56,58,56)
            trace((114,44),(158,44))
            trace((26,32),(26,8),(60,8))
            trace((98,8),(132,8),(132,44))
            p.drawLine(66,36,74,36)
            p.drawLine(66,52,74,52)
            p.drawLine(70,48,70,56)
            pen('comp_sel', 3)
            trace((60,8),(65,2),(72,14),(79,2),(86,14),(93,2),(98,8))
            for x,y in ((10,32),(10,56),(26,32),(132,44),(158,44)):
                p.drawEllipse(QPointF(x,y),3,3)
        elif self.kind == 'pcb':
            p.drawRoundedRect(16,6,136,72,6,6)
            p.drawRect(69,24,30,36)
            for y in (30,42,54):
                for x in (64,104):
                    p.drawLine(x-3,y,x+3,y)
            pen('comp_sel', 3)
            for y,shift in [(30,-10),(42,0),(54,10)]:
                for x,d in [(60,-1),(108,1)]:
                    trace((x,y),(x+d*10,y),(x+d*20,y+shift))
                    p.drawEllipse(QPointF(x+d*25,y+shift),4,4)
        else:
            p.drawRect(47,6,74,74)
            for x in range(55,115,12):
                for y in (10,72):
                    p.drawRect(x,y,4,4)
                for y in (51,113):
                    p.drawRect(y,x-41,4,4)
            pen('comp_sel', 2)
            for x,y,w,h in [(61,20,21,28),(87,20,20,12),(87,37,20,11),
                            (61,53,46,13)]:
                p.drawRect(x,y,w,h)
        p.end()


class StartPage(QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setWidgetResizable(True)
        self.setObjectName('startPage')
        page = QWidget()
        page.setObjectName('startSurface')
        self.setWidget(page)
        shell = QVBoxLayout(page)
        shell.setContentsMargins(32, 30, 32, 30)
        body = QWidget()
        body.setMaximumWidth(1000)
        body.setMinimumWidth(730)
        shell.addStretch()
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(body, 100)
        center.addStretch(1)
        shell.addLayout(center)
        shell.addStretch()
        stack = QVBoxLayout(body)
        stack.setSpacing(16)
        header = QHBoxLayout()
        logo = QLabel()
        logo.setAccessibleName('Cooper')
        logo.setPixmap(QPixmap(str(ASSETS/'nodalab.png')).scaled(
            144, 144, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        logo.setFixedSize(72,72)
        logo.setScaledContents(True)
        header.addWidget(logo)
        header.addWidget(QLabel('NODALAB', objectName='brand'))
        header.addStretch()
        self.resume = QPushButton(self.tr('Resume project'))
        self.resume.clicked.connect(lambda: window._switch_page(window._editor))
        header.addWidget(self.resume)
        for icon, title, slot in [('folder', self.tr('Open project…'), self.open_design),
                                  ('settings', self.tr('Settings'), window._open_settings_dialog)]:
            btn = QPushButton(line_icon(icon), title)
            btn.clicked.connect(slot)
            header.addWidget(btn)
        stack.addLayout(header)
        stack.addSpacing(8)
        stack.addWidget(QLabel(self.tr('Choose a workspace'), objectName='heading'))
        cards = QHBoxLayout()
        cards.setSpacing(14)
        stack.addLayout(cards)
        for kind, title, caption in [
                ('schematic', self.tr('Schematic'), self.tr('Draw circuits and simulate signals.')),
                ('pcb', 'PCB', self.tr('Lay out a standalone board in 2D and inspect it in 3D.')),
                ('silicon', self.tr('Silicon'), self.tr('Inspect GDSII layers and run the RTL and ASIC flow.'))]:
            card = QPushButton(objectName='workspaceCard')
            card.setAccessibleName(title)
            card.setToolTip(caption)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setMinimumHeight(208)
            column = QVBoxLayout(card)
            column.setContentsMargins(18,12,18,16)
            column.addWidget(Diagram(kind))
            name = QLabel(title + '  →', objectName='workspaceName')
            desc = QLabel(caption, objectName='description')
            desc.setWordWrap(True)
            desc.setFixedHeight(58)
            desc.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            for label in (name, desc):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                column.addWidget(label)
            cards.addWidget(card, 1)
            card.clicked.connect(lambda _, route=kind: window._start_route(route))
        row = QHBoxLayout()
        row.setSpacing(24)
        stack.addLayout(row)
        flows = QVBoxLayout()
        flows.setSpacing(8)
        row.addLayout(flows, 1)
        flows.addWidget(QLabel(self.tr('Linked workflows'), objectName='section'))
        for title, kind in [(self.tr('Schematic  →  PCB'), 'linked'),
                            (self.tr('Schematic  +  RTL co-simulation'), 'rtl')]:
            btn = QPushButton(title, objectName='route')
            btn.clicked.connect(lambda _, route=kind: window._start_route(route))
            flows.addWidget(btn)
        flows.addStretch()
        right = QVBoxLayout()
        right.setSpacing(8)
        row.addLayout(right, 1)
        right.addWidget(QLabel(self.tr('Recent projects'), objectName='section'))
        self.recent = QVBoxLayout()
        right.addLayout(self.recent)
        right.addStretch()
        self.theme()

    def open_design(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, self.tr('Open project…'), '',
                                                 'NODALAB (*.csin *.kpcb *.gds *.gdsii *.strm)')
        if not path:
            return
        if Path(path).suffix.lower() in ('.gds', '.gdsii', '.strm'):
            self.window._open_silicon()
            self.window._silicon.choose(path)
        elif self.window._confirm_replace():
            self.window._open_circuit(path)

    def refresh(self):
        self.resume.setVisible(self.window._project_started)
        while self.recent.count():
            self.recent.takeAt(0).widget().deleteLater()
        files = recent_files()[:4]
        if not files:
            self.recent.addWidget(QLabel(self.tr('Opened and saved projects will appear here.'),
                                         objectName='description'))
        for file in files:
            btn = QPushButton(self.fontMetrics().elidedText(file.name, Qt.TextElideMode.ElideMiddle, 300),
                              objectName='route')
            btn.setToolTip(str(file))
            btn.clicked.connect(lambda _, path=str(file): self.open_design(path))
            self.recent.addWidget(btn)

    def theme(self):
        c = COLORS
        self.setStyleSheet(f"""
        QScrollArea#startPage, QWidget#startSurface {{ background: {c['bg']}; border: none; }}
        QWidget#startSurface QWidget {{ background: transparent; color: {c['text']}; }}
        QWidget#startSurface QLabel {{ border: none; padding: 0; }}
        QLabel#brand {{ font-size: 27px; font-weight: bold; letter-spacing: 3px; }}
        QLabel#heading {{ font-size: 23px; font-weight: bold; }}
        QLabel#workspaceName {{ font-size: 18px; font-weight: bold; }}
        QLabel#section {{ font-size: 15px; font-weight: bold; min-height: 32px; }}
        QWidget#startSurface QLabel#description {{ color: {c['text_dim']}; font-size: 13px; }}
        QWidget#startSurface QPushButton {{ background: {c['panel']}; padding: 9px 14px;
            border: 1px solid {c['panel_brd']}; border-radius: 7px; font-size: 13px; }}
        QWidget#startSurface QPushButton#workspaceCard {{ border-radius: 12px; padding: 0; }}
        QWidget#startSurface QPushButton#route {{ text-align: left; min-height: 22px; }}
        QWidget#startSurface QPushButton:hover, QWidget#startSurface QPushButton:focus {{
            border-color: {c['comp_sel']}; background: {c['comp_body']}; }}
        """)


class WorkspaceNavigation:
    def _init_workspaces(self, launch):
        self._editor = self.takeCentralWidget()
        self._pages = QStackedWidget()
        self._pages.addWidget(self._editor)
        self._home = StartPage(self)
        self._pages.addWidget(self._home)
        self.setCentralWidget(self._pages)
        self._project_started = not launch
        self._route = None
        self._flow_button = QPushButton()
        self._flow_button.clicked.connect(self._advance_flow)
        self.tab_widget.setCornerWidget(self._flow_button)
        self._sync_flow()
        if launch:
            self._show_home()

    def _sync_flow(self):
        if not hasattr(self, '_flow_button'):
            return
        self._flow_button.setVisible(bool(self._route) and self.scene is not None)
        self._flow_button.setText(self.tr('RTL co-simulation…') if self._route == 'rtl'
                                  else self.tr('Open PCB →') if any(s.get('kind') == 'pcb' for s in self._sheets)
                                  else self.tr('Generate PCB →'))

    def _advance_flow(self):
        if self._route == 'rtl':
            self._open_eda_job('rtl')
        else:
            self._open_pcb_editor()

    def _confirm_replace(self):
        if not self._project_started:
            return True
        answer = QMessageBox.question(self, self.tr('Replace project'),
            self.tr('Discard the current project? Unsaved changes will be lost.'),
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        return (answer == QMessageBox.StandardButton.Discard and
                (not hasattr(self, '_silicon') or self._silicon.confirm_close()))

    def _start_route(self, route):
        if route == 'silicon':
            self._open_silicon()
            return
        if not self._confirm_replace():
            return
        self._stop_simulation()
        self._route = route if route in ('linked', 'rtl') else None
        self._clear_all_sheets(create_sheet=route != 'pcb')
        if route == 'pcb':
            self._open_pcb_editor(PcbBoard())
            self.setWindowTitle("NODALAB — PCB")
        self._project_started = True
        self._design_title = self.windowTitle()
        self._switch_page(self._editor)

    def _project_opened(self, path):
        recent_files(path)
        self._project_started = True
        self._route = None
        self._design_title = self.windowTitle()
        self._switch_page(self._editor)

    def _show_home(self):
        self._home.refresh()
        self._switch_page(self._home)

    def _is_silicon_tab(self):
        return (self._active_tab() or {}).get('kind') == 'silicon'

    def _open_silicon(self):
        from .silicon import SiliconWorkspace
        if not self._project_started:
            self._clear_all_sheets(create_sheet=False)
            self._project_started = True
        if not hasattr(self, '_silicon'):
            self._silicon = SiliconWorkspace(self)
            name = self.tr('Silicon')
            self._sheets.append(dict(kind='silicon', scene=None, name=name,
                                     view=self._silicon.canvas, widget=self._silicon))
            self.tab_widget.addTab(self._silicon, name)
        self.tab_widget.setCurrentWidget(self._silicon)
        self._switch_page(self._editor)

    def _update_layout_controls(self):
        silicon = self._is_silicon_tab()
        self._silicon_menu.menuAction().setVisible(silicon)
        self._silicon_menu.setEnabled(silicon)
        for menu in self._editor_menus:
            menu.menuAction().setVisible(not silicon)
            menu.setEnabled(not silicon)
        for shortcut in self._editor_shortcuts:
            shortcut.setEnabled(not silicon)
        self._main_toolbar.setVisible(self._show_main_toolbar and not silicon)
        for action in self._file_editor_actions:
            action.setVisible(not silicon or action in [self._shared_actions[k] for k in ('save','save_as','add_sheet')])
        if silicon:
            self.right_panel.hide()
            for bar in (self._component_toolbar, self._pcb_toolbar, self._touch_toolbar):
                bar.hide()
        return silicon

    def _switch_page(self, page):
        editor = page is self._editor
        if self._pages.currentWidget() is self._editor:
            self._design_title = self.windowTitle()
        self._pages.setCurrentWidget(page)
        self._editor.setEnabled(editor)
        self._shared_actions["new"].setVisible(page is not self._home)
        self.setWindowTitle(self._design_title if editor else 'NODALAB')
        for shortcut in self._editor_shortcuts:
            shortcut.setEnabled(editor)
        for menu in self._editor_menus:
            menu.menuAction().setVisible(editor)
            menu.setEnabled(editor)
        for action in self._file_editor_actions:
            action.setVisible(editor)
        self._silicon_menu.menuAction().setVisible(False)
        self._silicon_menu.setEnabled(False)
        self._resume_action.setVisible(self._project_started and not editor)
        self._shared_actions['open_pcb'].setEnabled(True)
        self.statusBar().setVisible(editor)
        self._main_toolbar.setVisible(editor and self._show_main_toolbar)
        self._update_tab_mode()

    def _workspace_menu(self, bar):
        menu = bar.addMenu(self.tr('Workspaces'))
        menu.addAction(self.tr('Home'), 'Ctrl+Shift+H', self._show_home)
        self._resume_action = menu.addAction(self.tr('Resume project'), lambda: self._switch_page(self._editor))
        self._resume_action.setVisible(False)
        menu.addSeparator()
        menu.addAction(self.tr('Schematic'), 'Ctrl+Shift+E', lambda: self._navigate('schematic'))
        menu.addAction(self._shared_actions['open_pcb'])
        menu.addAction(self._shared_actions['silicon'])

    def _navigate(self, kind):
        if not self._project_started:
            self._start_route(kind)
            return
        self._switch_page(self._editor)
        if kind == 'pcb':
            self._open_pcb_editor()
        elif self.scene is None:
            for index, sheet in enumerate(self._sheets):
                if sheet.get('kind') == 'schematic':
                    self.tab_widget.setCurrentIndex(index)
                    break
            else:
                self._add_sheet()

    def _context_tools(self, pcb):
        if getattr(self, '_tools_pcb', None) == pcb:
            return
        self._tools_pcb = pcb
        for menu in (self._tools_menu, self._tools_button.menu()):
            menu.clear()
            if pcb:
                for action in (self._shared_actions['pcb_route'], self._pcb_autoroute_action,
                               self._pcb_pair_action, self._pcb_via_action):
                    menu.addAction(action)
                menu.addSeparator()
                menu.addAction(self.tr('Design rule check'), lambda: self._touch_edit('run_drc'))
                menu.addAction(self._pcb_preview_action)
            else:
                for key in ('clk_frequency', 'analyze', 'bode', 'dc_sweep', 'erc'):
                    menu.addAction(self._shared_actions[key])
                menu.addSeparator()
                for key in ('rtl_schematic', 'vcd_trace', 'resistor_calc'):
                    menu.addAction(self._shared_actions[key])

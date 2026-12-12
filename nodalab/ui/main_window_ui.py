"""Construcción de la interfaz principal de NODALAB."""

import sys
from typing import Dict, List

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTableWidget, QTextEdit, QComboBox,
    QApplication, QPushButton, QSplitter, QStackedWidget, QTabBar, QTabWidget,
    QToolBar, QToolButton, QCheckBox, QDoubleSpinBox, QMenu,
)
from PyQt6.QtGui import QAction, QFont, QKeySequence
from PyQt6.QtCore import QSettings, QSize, Qt

from nodalab.analog_parts import (
    ANALOG_PARTS, DIODE_MODELS, FIXED_REGULATORS, NTC_MODELS, OP_AMPS,
    RTD_RESISTANCES, VOLTAGE_SENSORS,
)
from .start import WorkspaceNavigation
from nodalab.ui.monochrome_icons import line_icon
from nodalab.ui.scene import PAPER_FORMATS
from nodalab.pcb import LAYER_COLORS
from nodalab.ui.style import (
    COLORS, THEME_MANAGER, apply_theme_to_colors, _qfont,
)


_EDITOR_CONTROL_HEIGHT = 28


class WorkspaceTabs(QTabBar):
    def tabInserted(self, index):
        super().tabInserted(index)
        close = QToolButton(self)
        close.setObjectName("close_tab")
        close.setIcon(line_icon('close'))
        close.setIconSize(QSize(13, 13))
        close.setFixedSize(18, 18)
        close.setToolTip(QApplication.translate('MainWindow', 'Close tab'))
        close.setAccessibleName(close.toolTip())
        side = self.ButtonPosition.RightSide
        self.setTabButton(index, side, close)
        def request_close():
            for i in range(self.count()):
                if self.tabButton(i, side) is close:
                    self.tabCloseRequested.emit(i)
                    break
        close.clicked.connect(request_close)


class MainWindowUI(WorkspaceNavigation):
    """Métodos de construcción visual usados por MainWindow."""

    def _build_tools_button(self):
        """Construye el QToolButton 'Herramientas' con menú desplegable.
        Aparece justo después del botón '+ Hoja' en la toolbar principal.
        """
        from PyQt6.QtWidgets import QToolButton, QMenu
        btn = QToolButton(self)
        btn.setText(self.tr("Tools"))
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        menu = QMenu(btn)
        btn.setMenu(menu)
        # Mostrar el menú también al pasar el cursor (hover)
        btn.installEventFilter(self)
        self._tools_button = btn
        return btn

    # ── Construcción UI ──────────────────────────

    def _build_ui(self):
        # Sistema de hojas (tabs) — cada hoja tiene su propia escena y vista
        self._sheets: List[Dict] = []  # [{kind, scene, view, name, widget}]
        self.tab_widget = QTabWidget()
        self.tab_widget.setObjectName('workspaces')
        self.tab_widget.setTabBar(WorkspaceTabs())
        self.tab_widget.setMovable(True)
        self.tab_widget.tabBar().tabCloseRequested.connect(self._close_sheet)
        self.tab_widget.currentChanged.connect(self._on_sheet_changed)
        self.tab_widget.tabBar().tabMoved.connect(self._on_tab_moved)

        # El botón para agregar hojas vive en la toolbar principal (+ Hoja)
        # Doble-click en la pestaña para renombrar
        self.tab_widget.tabBarDoubleClicked.connect(self._rename_sheet)

        # Crear la primera hoja
        self._add_sheet(name=self.tr("Sheet 1"))

        # Panel derecho (propiedades + resultados)
        self._build_right_panel()

        # Layout central: tabs + panel derecho
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.tab_widget)
        splitter.addWidget(self.right_panel)
        splitter.setSizes([1000, 280])

        self.setCentralWidget(splitter)

        # En macOS Qt la muestra en la barra global; en Windows y Linux
        # permanece integrada en la ventana.
        self._build_shared_actions()
        self._build_menu_bar()

        # ── Toolbar PRINCIPAL (fila 1: archivo, zoom, etc.) ──────────────
        self._build_main_toolbar()

        # ── Toolbar SECUNDARIA (fila 2: categorías, herramientas, simulación)
        self._build_component_toolbar()
        self._build_pcb_toolbar()
        self._build_touch_toolbar()
        self._update_tab_mode()

        # Status bar
        self.statusBar().showMessage(self.tr("Ready — Choose a category to place components"))

    def _build_right_panel(self):
        self.right_panel = QWidget()
        self.right_panel.setMinimumWidth(260)
        self.right_panel.setMaximumWidth(360)
        layout = QVBoxLayout(self.right_panel)
        layout.setContentsMargins(8, 8, 8, 8)

        # Propiedades del componente seleccionado
        self.prop_label = QLabel(self.tr("PROPERTIES"))
        self.prop_label.setFont(_qfont('Menlo', 9, QFont.Weight.Bold))
        layout.addWidget(self.prop_label)

        self.footprint_label = QLabel(self.tr("PCB FOOTPRINT"))
        self.footprint_label.setFont(_qfont('Menlo', 8, QFont.Weight.Bold))
        self.footprint_label.setVisible(False)
        layout.addWidget(self.footprint_label)

        self.footprint_combo = QComboBox()
        self.footprint_combo.setToolTip(
            self.tr("Select the package used when generating the PCB"))
        self.footprint_combo.currentTextChanged.connect(
            self._on_footprint_changed)
        self.footprint_combo.setVisible(False)
        layout.addWidget(self.footprint_combo)
        self._selected_component = None

        self.prop_table = QTableWidget(0, 2)
        self.prop_table.setHorizontalHeaderLabels([self.tr("Field"), self.tr("Value")])
        self.prop_table.horizontalHeader().setStretchLastSection(True)
        self.prop_table.setMaximumHeight(200)
        layout.addWidget(self.prop_table)

        # Los backends externos pueden publicar su propio panel. NODALAB solo
        # ofrece el contenedor y no necesita conocer el tipo del componente.
        self.external_component_panel = QWidget()
        self.external_component_panel_layout = QVBoxLayout(
            self.external_component_panel)
        self.external_component_panel_layout.setContentsMargins(0, 4, 0, 4)
        self.external_component_panel.setVisible(False)
        layout.addWidget(self.external_component_panel)
        self._external_component_controller = None

        # ── Slider de potenciómetro (visible sólo cuando hay un POT seleccionado) ──
        from PyQt6.QtWidgets import QSlider
        self.pot_panel = QWidget()
        pot_layout = QVBoxLayout(self.pot_panel)
        pot_layout.setContentsMargins(0, 4, 0, 4)
        self.pot_label = QLabel(self.tr("POTENTIOMETER WIPER"))
        self.pot_label.setFont(_qfont('Menlo', 8, QFont.Weight.Bold))
        pot_layout.addWidget(self.pot_label)

        self.pot_slider = QSlider(Qt.Orientation.Horizontal)
        self.pot_slider.setRange(0, 1000)        # resolución 0.1%
        self.pot_slider.setValue(500)
        self.pot_slider.setToolTip(
            self.tr("Move the potentiometer wiper in real time.\n"
                    "When simulation is active, the effect is immediate."))
        self.pot_slider.valueChanged.connect(self._on_pot_slider)
        pot_layout.addWidget(self.pot_slider)

        self.pot_value_label = QLabel("50.0% — R = ----")
        self.pot_value_label.setFont(_qfont('Menlo', 8))
        pot_layout.addWidget(self.pot_value_label)

        self.pot_panel.setVisible(False)
        layout.addWidget(self.pot_panel)
        self._selected_pot = None   # ComponentItem actualmente seleccionado (POT)

        # Resultados de simulación
        self.inspector_pages = QStackedWidget()
        layout.addWidget(self.inspector_pages, 1)
        self.simulation_results_page = QWidget()
        self.inspector_pages.addWidget(self.simulation_results_page)
        layout = QVBoxLayout(self.simulation_results_page)
        layout.setContentsMargins(0, 0, 0, 0)
        self._pcb_sidebar_editor = None
        res_label = QLabel(self.tr("RESULTS"))
        res_label.setFont(_qfont('Menlo', 9, QFont.Weight.Bold))
        layout.addWidget(res_label)

        self.results_text = QTextEdit()
        self.results_text.setReadOnly(True)
        self.results_text.setFont(_qfont('Menlo', 9))
        layout.addWidget(self.results_text)

        # Botón triángulo de potencia (visible solo tras análisis AC)
        self.btn_power_triangle = QPushButton(line_icon("power"), self.tr("View Power Triangle"))
        self.btn_power_triangle.setFont(_qfont('Menlo', 9))
        self.btn_power_triangle.setVisible(False)
        self.btn_power_triangle.clicked.connect(self._show_power_triangle)
        layout.addWidget(self.btn_power_triangle)
        self._last_ac_result = None   # guardamos el resultado AC para el popup


    def _build_shared_actions(self):
        self._shared_actions = {}
        specs = [
            ('new', 'New', self._new_circuit, 'Ctrl+N'),
            ('open', 'Open', lambda: self._home.open_design(), 'Ctrl+O'),
            ('import_spice', 'Import SPICE', self._import_spice, None),
            ('save', 'Save', self._save_circuit, 'Ctrl+S'),
            ('save_as', 'Save As…', self._save_circuit_as, 'Ctrl+Shift+S'),
            ('print', 'Print…', self._print_sheet, None),
            ('export_spice', 'Export SPICE', self._export_spice, 'Ctrl+E'),
            ('open_pcb', 'PCB', lambda checked=False: self._navigate('pcb'), 'Ctrl+Shift+P'),
            ('add_sheet', '+ Sheet', lambda: self._add_sheet(), 'Ctrl+T'),
            ('clear', 'Clear', self._clear_circuit, 'Ctrl+L'),
            ('zoom_in', 'Zoom +', lambda: self.view and self.view.zoom_center(1.2), None),
            ('zoom_out', 'Zoom −', lambda: self.view and self.view.zoom_center(1 / 1.2), None),
            ('reset', 'Reset', self._reset_zoom, 'Ctrl+0'),
            ('settings', 'Settings', self._open_settings_dialog, 'Ctrl+,'),
            ('undo', 'Undo', self._undo_active_sheet, None),
            ('redo', 'Redo', self._redo_active_sheet, None),
            ('copy', 'Copy', self._copy_active_selection, None),
            ('cut', 'Cut', self._cut_active_selection, None),
            ('paste', 'Paste', self._paste_active_selection, None),
            ('duplicate', 'Duplicate', self._duplicate_active_selection, None),
            ('select', 'Select', self._set_select_mode, None),
            ('wire', 'Wire', self._set_wire_mode, 'W'),
            ('align_left', 'Left', lambda: self._align_selection('left'), None),
            ('align_right', 'Right', lambda: self._align_selection('right'), None),
            ('align_top', 'Top', lambda: self._align_selection('top'), None),
            ('align_bottom', 'Bottom', lambda: self._align_selection('bottom'), None),
            ('distribute_horizontal', 'Horizontally', lambda: self._distribute_selection('x'), None),
            ('distribute_vertical', 'Vertically', lambda: self._distribute_selection('y'), None),
            ('clk_frequency', 'CLK Frequency…', self._set_clk_frequency, None),
            ('analyze', 'Analyze Circuit…', self._open_circuit_analyzer, None),
            ('bode', 'Bode / Transfer Analysis…', self._open_bode_analyzer, None),
            ('dc_sweep', 'DC source sweep…', self._open_dc_sweep, None),
            ('silicon', 'Silicon', self._open_silicon, 'Ctrl+Shift+I'),
            ('rtl_testbench', 'Run SystemVerilog testbench…', lambda: self._open_eda_job('testbench'), None),
            ('rtl_schematic', 'RTL schematic co-simulation…', lambda: self._open_eda_job('rtl'), None),
            ('rtl_synth', 'Run RTL synthesis…', lambda: self._open_eda_job('synthesis'), None),
            ('asic_route', 'Run ASIC placement and routing…', lambda: self._open_eda_job('physical'), None),
            ('asic_power', 'Analyze power-grid reliability…', lambda: self._open_eda_job('power'), None),
            ('asic_verify', 'Run ASIC verification…', lambda: self._open_eda_job('asic'), None),
            ('vcd_trace', 'Open VCD trace…', lambda: self._inspect_exchange('vcd'), None),
            ('gds_inspect', 'Inspect GDSII hierarchy…', lambda: self._inspect_exchange('gds'), None),
            ('resistor_calc', 'Resistor Color Code…', self._open_resistor_calculator, None),
            ('erc', 'Check Circuit (ERC)', self._run_erc, None),
            ('about', 'About NODALAB', self._show_about, None),
            ('quit', 'Quit NODALAB', self.close, None),
        ]
        for key, text, slot, shortcut in specs:
            action = QAction(self.tr(text), self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(slot)
            self._shared_actions[key] = action

        self._shared_actions['settings'].setIcon(line_icon('settings'))
        self._shared_actions['print'].setShortcut(
            QKeySequence(QKeySequence.StandardKey.Print))

        self._snap_action = QAction(self.tr('Snap to Grid'), self)
        self._snap_action.setCheckable(True)
        self._snap_action.setChecked(self.scene.snap_enabled)
        self._snap_action.toggled.connect(self._toggle_snap)
        self._shared_actions['snap'] = self._snap_action

        route_action = QAction(line_icon("route"), self.tr("Route Track"), self)
        route_action.setCheckable(True)
        route_action.setToolTip(
            self.tr('Click pads to route; press V to place a via and change layer'))
        route_action.toggled.connect(self._toggle_pcb_route)
        self._shared_actions['pcb_route'] = route_action

        clk_action = QAction(self.tr('Toggle CLK'), self)
        clk_action.setShortcut('Ctrl+K')
        clk_action.triggered.connect(self._toggle_clk_running)
        self.addAction(clk_action)
        self._editor_shortcuts = [clk_action]


    def _build_main_toolbar(self):
        """Barra superior (fila 1): archivo, zoom, etc."""
        tb = self.addToolBar("Principal")
        tb.setMovable(False)
        tb.setObjectName("main_toolbar")
        self._main_toolbar = tb
        self._show_main_toolbar = sys.platform != 'darwin'
        tb.setVisible(self._show_main_toolbar)

        actions = [
            'new', 'open', 'import_spice', 'save', 'save_as', 'export_spice',
            '|', 'add_sheet', '__TOOLS__', 'clear',
            'zoom_in', 'zoom_out', 'reset',
        ]
        for key in actions:
            if key == '|':
                tb.addSeparator()
                continue
            if key == '__TOOLS__':
                tb.addWidget(self._build_tools_button())
                continue
            tb.addAction(self._shared_actions[key])

        # ── Botón Configuración (alineado a la derecha) ──────────────────
        tb.addSeparator()
        from PyQt6.QtWidgets import QSizePolicy
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        act_settings = self._shared_actions['settings']
        act_settings.setToolTip(
            self.tr("Open settings window (themes, preferences…)") )
        tb.addAction(act_settings)
        tb.widgetForAction(act_settings).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        self._current_file: Optional[str] = None
        self._pcb_file: Optional[str] = None
        self._legacy_pcb_data = None


    def _build_menu_bar(self):
        """Menús nativos que exponen las mismas acciones de la barra de herramientas."""
        menu_bar = self.menuBar()
        menu_bar.setNativeMenuBar(sys.platform == 'darwin')

        app_menu = menu_bar.addMenu("NODALAB")
        app_menu.addAction(self._shared_actions['settings'])
        app_menu.addAction(self._shared_actions['about'])
        app_menu.addSeparator()
        app_menu.addAction(self._shared_actions['quit'])

        file_menu = menu_bar.addMenu(self.tr("File"))
        for key in ('new', 'open', 'import_spice', 'save', 'save_as', 'print'):
            file_menu.addAction(self._shared_actions[key])
        file_menu.addSeparator()
        for key in ('export_spice', 'add_sheet'):
            file_menu.addAction(self._shared_actions[key])
        self._pcb_file_actions = []
        for title, operation in (('Export Gerber and Excellon…', 'export_gerber'),
                                 ('Export ODB++…', 'export_odb'), ('Export IPC-D-356A…', 'export_ipc356'),
                                 ('Export mechanical DXF…', 'export_dxf'),
                                 ('Export STEP assembly…', 'export_step'),
                                 ('Export for CNC…', 'export_cnc'),
                                 ('Export BOM…', 'export_bom')):
            action = file_menu.addAction(self.tr(title))
            action.triggered.connect(
                lambda checked=False, method=operation: self._touch_edit(method))
            self._pcb_file_actions.append(action)

        self._file_editor_actions = file_menu.actions()[2:]
        self._workspace_menu(menu_bar)
        edit_menu = menu_bar.addMenu(self.tr("Edit"))
        for key in ('undo', 'redo'):
            edit_menu.addAction(self._shared_actions[key])
        edit_menu.addSeparator()
        for key in ('copy', 'cut', 'paste', 'duplicate'):
            edit_menu.addAction(self._shared_actions[key])
        edit_menu.addSeparator()
        for key in ('select', 'wire'):
            edit_menu.addAction(self._shared_actions[key])
        self._pcb_edit_actions = []
        for title, operation in (('Rotate', 'rotate_selected'), ('Flip side', 'flip_selected'),
                                 ('Delete', 'delete_selected'), ('3D model…', 'edit_model_3d')):
            action = edit_menu.addAction(self.tr(title))
            action.triggered.connect(
                lambda checked=False, method=operation: self._touch_edit(method))
            self._pcb_edit_actions.append(action)
        align_menu = edit_menu.addMenu(self.tr("Align"))
        for key in ('align_left', 'align_right', 'align_top', 'align_bottom'):
            align_menu.addAction(self._shared_actions[key])
        distribute_menu = edit_menu.addMenu(self.tr("Distribute"))
        for key in ('distribute_horizontal', 'distribute_vertical'):
            distribute_menu.addAction(self._shared_actions[key])
        edit_menu.addSeparator()
        edit_menu.addAction(self._shared_actions['clear'])

        view_menu = menu_bar.addMenu(self.tr("View"))
        for key in ('zoom_in', 'zoom_out', 'reset', 'snap'):
            view_menu.addAction(self._shared_actions[key])

        self._touch_settings = QSettings('NODALAB', 'NODALAB')
        self._touch_mode_action = view_menu.addAction(self.tr("Touch Mode"))
        self._touch_mode_action.setCheckable(True)
        self._touch_mode_action.setChecked(
            self._touch_settings.value('touchMode', False, type=bool))
        self._touch_mode_action.toggled.connect(self._set_touch_mode)

        self._paper_visibility_action = view_menu.addAction(
            self.tr("Show Paper Frame"))
        self._paper_visibility_action.setCheckable(True)
        self._paper_visibility_action.setChecked(self.scene.paper_visible)
        self._paper_visibility_action.toggled.connect(self._toggle_paper_frame)

        self._title_block_visibility_action = view_menu.addAction(
            self.tr("Show Title Block"))
        self._title_block_visibility_action.setCheckable(True)
        self._title_block_visibility_action.setChecked(
            self.scene.title_block_visible)
        self._title_block_visibility_action.toggled.connect(
            self._toggle_title_block)
        view_menu.addAction(self.tr("Edit Title Block…"), self._edit_title_block)
        view_menu.addAction(
            self.tr("Paper line width…"), self._set_paper_line_width)

        paper_menu = view_menu.addMenu(self.tr("Paper Size"))
        self._paper_actions = {}
        for paper_id, (label, width_mm, height_mm) in PAPER_FORMATS.items():
            width_mm, height_mm = max(width_mm, height_mm), min(width_mm, height_mm)
            action = paper_menu.addAction(
                self.tr(f"{label} ({width_mm} × {height_mm} mm)"))
            action.setCheckable(True)
            action.triggered.connect(
                lambda checked, paper_id=paper_id: self._set_paper_format(paper_id))
            self._paper_actions[paper_id] = action
        self._update_paper_actions()

        self._tools_menu = menu_bar.addMenu(self.tr("Tools"))
        self._editor_menus = (edit_menu, view_menu, self._tools_menu)
        self._silicon_menu = menu_bar.addMenu(self.tr('Silicon'))
        self._silicon_menu.addAction(self.tr('Open GDSII…'), lambda: self._silicon.choose())
        for key in ('gds_inspect', 'vcd_trace', 'rtl_testbench', 'rtl_synth',
                    'asic_route', 'asic_verify', 'asic_power'):
            self._silicon_menu.addAction(self._shared_actions[key])
        self._silicon_menu.menuAction().setVisible(False)

    def _build_component_toolbar(self):
        """Barra secundaria (fila 2): categorías de componentes, herramientas y simulación."""
        # ── FORZAR SALTO DE LÍNEA antes de esta toolbar ──────────────────
        self.addToolBarBreak()

        tb = QToolBar("Components", self)
        tb.setMovable(False)
        tb.setObjectName("component_toolbar")
        self.addToolBar(tb)
        self._component_toolbar = tb

        # ── Categorías de componentes ────────────────────────────────────
        categories = [
            (self.tr("Passive"), [
                ('R',    'Resistor',      '━┤ZZZ├━'),
                ('POT',  'Potentiometer', '━┤Z⇗├━'),
                ('C',    'Capacitor',     '━┤  ├━'),
                ('C_ELECTROLYTIC', 'Electrolytic capacitor', '━┤+ )━'),
                ('C_CERAMIC', 'Ceramic capacitor', '━┤  ├━'),
                ('L',    'Inductor',      '━⌒⌒⌒━'),
                ('Z',    'Impedance',     '━┤▭├━'),
                ('XFMR', 'Transformer',   '⌇⌇'),
                ('XFMR_CT', 'Center-tapped transformer', '⌇⌇'),
            ]),
            (self.tr("Sources"), [
                ('V',   'DC Voltage Source',  '━(+)━'),
                ('VAC', 'AC Voltage Source',  '━(~)━'),
                ('I',   'Current Source',     '━(→)━'),
            ]),
            (self.tr("Semiconductors"), [
                ('D',       'Diode',                 '━|▷|━'),
                *((part_id, part_id, '━|▷|━') for part_id in DIODE_MODELS),
                ('LED',     'LED',                   '━|▷|★'),
                ('BRIDGE',  'Bridge rectifier',      '◇'),
                *((part_id, part_id, '━[▭]━') for part_id in FIXED_REGULATORS),
                ('BJT_NPN', 'BJT NPN',               '━(NPN)'),
                ('BJT_PNP', 'BJT PNP',               '━(PNP)'),
                ('NMOS',    'MOSFET N',              '━[N]━'),
                ('PMOS',    'MOSFET P',              '━[P]━'),
                ('OPAMP',   'Op-Amp (ideal)',         '━[▷]━'),
                ('TL082',   'TL082 (op-amp dual)',   '━[▷²]━'),
                *((part_id, part_id, '━[▷]━') for part_id in OP_AMPS),
                *((part_id, part_id, {'BJT_NPN': '━(NPN)', 'BJT_PNP': '━(PNP)',
                                      'NMOS': '━[N]━'}[part.symbol])
                  for part_id, part in ANALOG_PARTS.items() if part.reference == 'Q'),
            ]),
            (self.tr("Sensors"), [
                *((part_id, part_id, '━┤RTD├━') for part_id in RTD_RESISTANCES),
                *((part_id, part_id, '━┤NTC├━') for part_id in NTC_MODELS),
                *((part_id, part_id, '━[°C]━') for part_id in VOLTAGE_SENSORS),
            ]),
            (self.tr("Miscellaneous"), [
                ('SPST', 'SPST switch',   '━o/ o━'),
                ('SPDT', 'SPDT switch',   '━o/ o━'),
                ('SPDT3', 'ON-OFF-ON switch', '━o/ o/ o━'),
                ('DPDT', 'DPDT switch',   '━o/ o━\n━o/ o━'),
                ('RELAY','Relay',         '⌁'),
                ('LAMP', 'Bulb', '(*)'),
                ('KEYPAD4X4', '4x4 Keypad', ''),
            ]),
            (self.tr("Reference"), [
                ('GND',          'Ground',          '⏚'),
                ('NODE',         'Node',            '•'),
                ('NET_LABEL_IN',  'Input Net Label', '→▷'),
                ('NET_LABEL_OUT', 'Output Net Label', '◁→'),
            ]),
            (self.tr("Instruments"), [
                ('FGEN', 'Function generator', '⎍'),
                ('OSC',  'Oscilloscope (2 channels)', '∿▥'),
                ('MULTIMETER', 'Multimeter', '[V/A]'),
            ]),
            (self.tr("Digital"), [
                ('AND',       'AND Gate',       '&'),
                ('OR',        'OR Gate',        '≥1'),
                ('NOT',       'NOT Gate',       '○'),
                ('NAND',      'NAND Gate',      '&̄'),
                ('NOR',       'NOR Gate',       '≥1̄'),
                ('XOR',       'XOR Gate',       '=1'),
                ('DFF',       'Flip-flop D',    '▣D'),
                ('JKFF',      'Flip-flop JK',   '▣JK'),
                ('TFF',       'Flip-flop T',    '▣T'),
                ('SRFF',      'Flip-flop SR',   '▣SR'),
                ('COUNTER',   'Binary counter', '#'),
                ('MUX2',      'Multiplexer 2:1','⊞'),
                ('IC555',     'NE555 Timer',    '▣555'),
                ('LOGIC_STATE','Logic State',   '0/1'),
                ('CLK',       'Clock (CLK)',    '⏲'),
            ]),
        ]

        external_items = [
            (component['type'], component['label'],
             component.get('symbol', '▣'),
             component.get('board_definition'),
             component.get('backend', ''))
            for component in getattr(self, '_external_schematic_components', [])
            if component.get('type') and component.get('label')
        ]
        if external_items:
            categories.append((self.tr('External boards'), external_items))

        self._component_categories = categories
        # ── Herramientas ─────────────────────────────────────────────────
        self.btn_select = QPushButton(line_icon("select"), self.tr("Select"))
        self.btn_select.setFont(_qfont('Menlo', 9))
        self.btn_select.setFixedHeight(_EDITOR_CONTROL_HEIGHT)
        self.btn_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select.setCheckable(True)
        self.btn_select.setChecked(True)
        self.btn_select.clicked.connect(self._set_select_mode)
        tb.addWidget(self.btn_select)

        self.btn_wire = QPushButton(line_icon("wire"), self.tr("Wire"))
        self.btn_wire.setFont(_qfont('Menlo', 9))
        self.btn_wire.setFixedHeight(_EDITOR_CONTROL_HEIGHT)
        self.btn_wire.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_wire.setCheckable(True)
        self.btn_wire.clicked.connect(self._set_wire_mode)
        tb.addWidget(self.btn_wire)

        tb.addSeparator()

        # ── Simulación ─────────────────────────────────────────────────────
        # Estándar lógico fijo: CMOS 5 V (no expuesto en la UI)
        self.run_btn = QPushButton(line_icon("play"), self.tr("SIMULATE"))
        self.run_btn.setObjectName("run")
        self.run_btn.setFont(_qfont('Menlo', 10, QFont.Weight.Bold))
        self.run_btn.setFixedHeight(_EDITOR_CONTROL_HEIGHT)
        self.run_btn.setCheckable(True)
        self.run_btn.setToolTip(self.tr("Automatically detects: DC · AC · Digital · Mixed"))
        self.run_btn.clicked.connect(self._toggle_simulation)
        self.run_btn.toggled.connect(self._sync_simulation_buttons)
        tb.addWidget(self.run_btn)

        tb.addSeparator()
        for cat_name, items in categories:
            btn = QPushButton(self.tr(cat_name))
            btn.setFont(_qfont('Menlo', 9))
            btn.setFixedHeight(_EDITOR_CONTROL_HEIGHT)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked, c=cat_name, it=items: self._show_picker(c, it))
            tb.addWidget(btn)

        tb.addSeparator()

        # ── Subcircuitos ─────────────────────────────────────────────────
        btn_sub = QPushButton(line_icon("block"), self.tr("Subcircuits"))
        btn_sub.setFont(_qfont('Menlo', 9))
        btn_sub.setFixedHeight(_EDITOR_CONTROL_HEIGHT)
        btn_sub.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_sub.clicked.connect(self._show_subcircuit_picker)
        tb.addWidget(btn_sub)

        btn_mksub = QPushButton(line_icon("plus"), self.tr("Create subcircuit"))
        btn_mksub.setFont(_qfont('Menlo', 9))
        btn_mksub.setFixedHeight(_EDITOR_CONTROL_HEIGHT)
        btn_mksub.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_mksub.setToolTip(self.tr("Create a reusable subcircuit from the selection, "
                                     "or from the whole sheet if nothing is selected."))
        btn_mksub.clicked.connect(self._create_subcircuit)
        tb.addWidget(btn_mksub)


    def _build_pcb_toolbar(self):
        """Barra secundaria visible sólo cuando la pestaña PCB está activa."""
        tb = QToolBar("PCB", self)
        tb.setMovable(False)
        tb.setObjectName("pcb_toolbar")
        tb.setIconSize(QSize(16, 16))
        tb.setVisible(False)
        self.addToolBar(tb)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._pcb_select_button = QToolButton(tb)
        self._pcb_select_button.setObjectName('pcb_select')
        self._pcb_select_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._pcb_select_slot = tb.addWidget(self._pcb_select_button)
        route = self._shared_actions['pcb_route']
        tb.addAction(route)
        self._pcb_route_button = tb.widgetForAction(route)
        self._pcb_autoroute_action = tb.addAction(line_icon('auto'), self.tr('Autoroute'))
        self._pcb_autoroute_action.triggered.connect(
            lambda: self._touch_edit('autoroute_from_toolbar'))
        self._pcb_pair_action = tb.addAction(line_icon('pair'), self.tr('Pair'))
        self._pcb_pair_action.setCheckable(True)
        self._pcb_pair_action.setToolTip(self.tr('Route a differential pair'))
        self._pcb_pair_action.triggered.connect(lambda: self._touch_edit('start_pair'))
        self._pcb_via_action = tb.addAction(line_icon('via'), self.tr('Place Via'))
        self._pcb_via_action.setToolTip(self.tr('Place Via (V)'))
        self._pcb_via_action.triggered.connect(lambda: self._touch_edit('via_tool'))
        tb.widgetForAction(self._pcb_via_action).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)

        tb.addSeparator()
        layer_label = QLabel(self.tr('Layer'))
        tb.addWidget(layer_label)
        self._pcb_layer_combo = QComboBox()
        self._pcb_layer_combo.addItems(list(LAYER_COLORS))
        self._pcb_layer_combo.currentTextChanged.connect(self._set_pcb_layer)
        layer_label.setBuddy(self._pcb_layer_combo)
        tb.addWidget(self._pcb_layer_combo)
        width_label = QLabel(self.tr('Width'))
        tb.addWidget(width_label)
        self._pcb_width_field = QDoubleSpinBox()
        width_label.setBuddy(self._pcb_width_field)
        self._pcb_width_field.setAccessibleName(self.tr('Track width'))
        self._pcb_width_field.setDecimals(4)
        self._pcb_width_field.setRange(0.0001, 100000)
        self._pcb_width_field.setSingleStep(0.05)
        self._pcb_width_field.setSuffix(' mm')
        self._pcb_width_field.setKeyboardTracking(False)
        self._pcb_width_field.setFixedWidth(100)
        self._pcb_width_field.valueChanged.connect(self._set_pcb_track_width)
        tb.addWidget(self._pcb_width_field)
        tb.addSeparator()

        self._pcb_fit_action = QAction(line_icon('fit'), self.tr('Fit board'), self)
        self._pcb_fit_action.triggered.connect(lambda: self._active_pcb_editor().fit_board())
        self._pcb_preview_action = QAction(line_icon('cube'), self.tr('3D View'), self)
        self._pcb_preview_action.setToolTip(self.tr('3D View (3)'))
        self._pcb_preview_action.triggered.connect(lambda: self._active_pcb_editor().show_3d())
        tb.addAction(self._pcb_fit_action)
        tb.addAction(self._pcb_preview_action)

        self._pcb_toolbar = tb

    def _build_touch_toolbar(self):
        toolbar = self._touch_toolbar = QToolBar(self.tr("Touch Mode"), self)
        toolbar.setObjectName("touch_toolbar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, toolbar)

        self._touch_components = self._touch_menu(toolbar, self.tr("Components"))
        for category, items in self._component_categories:
            self._touch_components.menu().addAction(
                category, lambda c=category, i=items: self._show_picker(c, i))
        self._touch_components.menu().addSeparator()
        self._touch_components.menu().addAction(line_icon("block"), self.tr("Subcircuits"),
                                                self._show_subcircuit_picker)
        self._touch_components.menu().addAction(line_icon("plus"), self.tr("Create subcircuit"),
                                                self._create_subcircuit)

        self._touch_select = toolbar.addAction(self.tr("Select"), self._touch_select_mode)
        self._touch_wire = toolbar.addAction(self.tr("Wire"), self._set_wire_mode)
        self._touch_wire.setCheckable(True)
        self._touch_route = toolbar.addAction(
            self.tr("Route"), self._shared_actions['pcb_route'].trigger)
        self._touch_route.setCheckable(True)
        self._touch_autoroute = toolbar.addAction(
            self.tr('Autoroute'), lambda: self._touch_edit('autoroute_from_toolbar'))
        self._touch_pair = toolbar.addAction(self.tr('Pair'), lambda: self._touch_edit('start_pair'))
        self._touch_pair.setCheckable(True)
        self._touch_pan_action = toolbar.addAction(self.tr("Pan"))
        self._touch_pan_action.setCheckable(True)
        self._touch_pan_action.toggled.connect(self._set_touch_pan)
        toolbar.addAction(self._shared_actions['zoom_out'])
        toolbar.addAction(self._shared_actions['zoom_in'])

        tools = self._touch_menu(toolbar, self.tr("Edit")).menu()
        tools.addAction(self.tr("Properties…"), self._touch_edit_properties)
        tools.addAction(self.tr("Rotate"), lambda: self._touch_edit('rotate_selected'))
        tools.addAction(self.tr("Delete"), lambda: self._touch_edit('delete_selected'))
        tools.addSeparator()
        tools.addActions([self._shared_actions[key]
                          for key in ('undo', 'redo', 'copy', 'paste', 'duplicate')])
        tools.addAction(self._shared_actions['reset'])

        self._touch_run = toolbar.addAction(self.tr("SIMULATE"), self.run_btn.click)
        toolbar.widgetForAction(self._touch_run).setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._sync_simulation_buttons(self.run_btn.isChecked())
        self._touch_inspector = toolbar.addAction(self.tr("Inspector"))
        self._touch_inspector.setCheckable(True)
        self._touch_inspector.toggled.connect(self.right_panel.setVisible)

    def _sync_simulation_buttons(self, running):
        text = self.tr("STOP") if running else self.tr("SIMULATE")
        icon = line_icon("stop" if running else "play")
        self.run_btn.setText(text)
        self.run_btn.setIcon(icon)
        if hasattr(self, '_touch_run'):
            self._touch_run.setText(text)
            self._touch_run.setIcon(icon)

    def _touch_menu(self, toolbar, text):
        action = toolbar.addAction(text)
        menu = QMenu(toolbar)
        menu.setStyleSheet('QMenu::item { min-height: 30px; padding: 6px 22px; }')
        action.setMenu(menu)
        toolbar.widgetForAction(action).setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return action

    def _set_touch_mode(self, enabled):
        self._touch_settings.setValue('touchMode', enabled)
        if not enabled:
            self._set_touch_pan(False)
        self._update_tab_mode()

    def _set_touch_pan(self, enabled):
        if self.view is not None:
            self.view.set_touch_pan(enabled)
        self._sync_touch_pan()

    def _sync_touch_pan(self):
        if hasattr(self, '_touch_pan_action'):
            action = self._touch_pan_action
            was_blocked = action.blockSignals(True)
            action.setChecked(bool(self.view and self.view.touch_pan))
            action.blockSignals(was_blocked)

    def _touch_select_mode(self):
        self._set_touch_pan(False)
        pcb = self._active_pcb_editor()
        if pcb is not None:
            pcb.select_action.trigger()
        elif self.scene is not None:
            self._set_select_mode()

    def _touch_edit(self, operation):
        target = self._active_pcb_editor() or self.scene
        if target is not None:
            getattr(target, operation)()

    def _touch_edit_properties(self):
        pcb = self._active_pcb_editor()
        if pcb is not None:
            pcb.edit_properties()
        elif self.scene is not None:
            items = self.scene.selectedItems()
            if len(items) == 1 and items[0] in self.scene.components:
                self.scene._edit_component(items[0])

    def _update_tab_mode(self):
        """Cambia los controles superiores según la pestaña activa."""
        if not hasattr(self, '_component_toolbar'):
            return
        pcb_active = self._is_pcb_tab()
        if hasattr(self, '_pages') and self._pages.currentWidget() is not self._editor:
            for bar in (self._component_toolbar, self._pcb_toolbar, self._touch_toolbar):
                bar.hide()
            return
        self._sync_flow()
        if hasattr(self, '_pages') and self._update_layout_controls():
            return
        self._context_tools(pcb_active)
        self.prop_table.setMaximumHeight(300 if pcb_active else 200)
        touch = self._touch_mode_action.isChecked()
        self._touch_toolbar.setVisible(touch)
        self._component_toolbar.setVisible(not pcb_active and not touch)
        self._pcb_toolbar.setVisible(pcb_active)
        self.right_panel.setVisible(not touch or self._touch_inspector.isChecked())
        self._touch_components.setVisible(not pcb_active)
        self._touch_wire.setVisible(not pcb_active)
        self._touch_wire.setChecked(bool(self.scene and self.scene._mode == 'wire'))
        self._touch_route.setVisible(pcb_active)
        self._pcb_select_slot.setVisible(not touch)
        self._pcb_autoroute_action.setVisible(not touch)
        self._pcb_pair_action.setVisible(not touch)
        self._touch_pair.setVisible(pcb_active)
        self._touch_autoroute.setVisible(pcb_active)
        self._shared_actions['pcb_route'].setVisible(not touch)
        for control in self._pcb_toolbar.findChildren(QWidget):
            if isinstance(control, (QComboBox, QDoubleSpinBox, QToolButton)):
                control.setFixedHeight(44 if touch else _EDITOR_CONTROL_HEIGHT)
        self._touch_run.setVisible(not pcb_active)
        if self.view is not None:
            self.view.touch_mode = touch
            if not touch:
                self.view.set_touch_pan(False)
        self._sync_touch_pan()
        for action in (*self._pcb_edit_actions, *self._pcb_file_actions):
            action.setVisible(pcb_active)

        schematic_only = (
            'import_spice', 'export_spice', 'clear', 'select', 'wire',
            'align_left', 'align_right', 'align_top', 'align_bottom',
            'distribute_horizontal', 'distribute_vertical', 'clk_frequency',
            'analyze', 'bode', 'dc_sweep', 'erc',
        )
        for key in schematic_only:
            action = self._shared_actions.get(key)
            if action is not None:
                action.setEnabled(not pcb_active)
                action.setVisible(not pcb_active)
        active = self._active_tab()
        editor = active['widget'] if pcb_active and active else None
        if editor is not self._pcb_sidebar_editor:
            previous = self._pcb_sidebar_editor
            if previous is not None:
                previous.layer_combo.show()
                previous.layer_selector_label.show()
                self.inspector_pages.removeWidget(previous.sidebar)
                previous.canvas_layout.addWidget(previous.sidebar)
                previous.sidebar.show()
            self._pcb_sidebar_editor = editor
            if editor is not None:
                self._pcb_select_button.setDefaultAction(editor.select_action)
                editor.layer_combo.hide()
                editor.layer_selector_label.hide()
                self.inspector_pages.addWidget(editor.sidebar)
                self.inspector_pages.setCurrentWidget(editor.sidebar)
            else:
                self.prop_table.show()
                self.prop_label.show()
                self.inspector_pages.setCurrentWidget(self.simulation_results_page)
        route_action = self._shared_actions['pcb_route']
        route_action.setEnabled(pcb_active)
        route_action.blockSignals(True)
        route_action.setChecked(
            active['widget'].route_mode if pcb_active and active else False)
        route_action.blockSignals(False)
        self._pcb_route_button.setChecked(route_action.isChecked())
        self._touch_route.setChecked(route_action.isChecked())
        pair_active = editor is not None and editor.pair_gap is not None
        self._pcb_pair_action.setChecked(pair_active)
        self._touch_pair.setChecked(pair_active)
        if pcb_active and active is not None:
            self._pcb_layer_combo.blockSignals(True)
            combo = self._pcb_layer_combo
            names = [layer.name for layer in active['widget'].board.layers]
            if names != [combo.itemText(i) for i in range(combo.count())]:
                combo.clear()
                combo.addItems(names)
            combo.setCurrentText(active['widget'].active_layer)
            self._pcb_layer_combo.blockSignals(False)
            self._sync_pcb_track_width()

        if hasattr(self, '_snap_action'):
            self._snap_action.setVisible(True)
            self._snap_action.blockSignals(True)
            self._snap_action.setChecked(
                active['widget'].snap_enabled if pcb_active and active
                else self.scene.snap_enabled if self.scene is not None
                else False)
            self._snap_action.blockSignals(False)
        for action in (
            getattr(self, '_paper_visibility_action', None),
            getattr(self, '_title_block_visibility_action', None),
        ):
            if action is not None:
                action.setVisible(not pcb_active)
        for action in getattr(self, '_paper_actions', {}).values():
            action.setVisible(not pcb_active)

    # ── Estilo ───────────────────────────────────

    def _apply_style(self):
        system_font = QApplication.font().family()
        self.setStyleSheet(f"""
            QMainWindow, QWidget {{
                background-color: {COLORS['bg']};
                color: {COLORS['text']};
                font-family: '{system_font}';
            }}
            QToolBar {{
                background: {COLORS['toolbar']};
                border-bottom: 1px solid {COLORS['panel_brd']};
                padding: 4px;
                spacing: 3px;
            }}
            QToolBar#component_toolbar, QToolBar#pcb_toolbar {{
                background: {COLORS['panel']};
                border-bottom: 2px solid {COLORS['panel_brd']};
            }}
            QToolBar QToolButton {{
                color: {COLORS['text']};
                padding: 4px 10px;
                font-family: '{system_font}';
            }}
            QToolBar#pcb_toolbar QToolButton, QToolBar#pcb_toolbar QLabel, QToolBar#pcb_toolbar QComboBox {{
                font-family: '{system_font}';
                font-size: 12px;
                background: transparent;
            }}
            QToolButton#pcb_select::menu-indicator {{
                image: none;
            }}
            QToolBar#pcb_toolbar QComboBox {{
                min-width: 62px;
                padding-left: 8px;
            }}
            QTabWidget#pcb_inspector::pane {{
                border: 1px solid {COLORS['panel_brd']};
            }}
            QTabWidget#pcb_inspector QListWidget {{
                background: {COLORS['comp_body']};
                border: 1px solid {COLORS['panel_brd']};
                border-radius: 6px;
                padding: 4px;
            }}
            QTabWidget#pcb_inspector QListWidget::item {{
                padding: 7px 4px;
            }}
            QLabel#pcb_status {{
                color: {COLORS['text_dim']};
            }}
            QToolBar#touch_toolbar QToolButton {{
                min-width: 44px;
                min-height: 44px;
                padding: 0 6px;
                font-family: '{system_font}';
            }}
            QToolBar#touch_toolbar QToolButton:checked {{
                border: 1px solid {COLORS['comp_sel']};
                font-weight: bold;
            }}
            QTabWidget#pcb_inspector QTabBar::tab {{
                padding: 7px 6px;
                border-bottom: 2px solid transparent;
            }}
            QTabWidget#pcb_inspector QTabBar::tab:selected {{
                border-bottom-color: {COLORS['comp_sel']};
                background: {COLORS['comp_body']};
            }}
            QPushButton, QToolBar#pcb_toolbar QToolButton {{
                background: {COLORS['comp_body']};
                color: {COLORS['text']};
                border: 1px solid {COLORS['panel_brd']};
                border-radius: 6px;
                padding: 5px 9px;
                text-align: center;
            }}
            QToolBar#pcb_toolbar QToolButton {{
                padding: 0 7px;
            }}
            QPushButton:hover, QToolBar#pcb_toolbar QToolButton:hover {{ background: {COLORS['toolbar']}; }}
            QPushButton:checked, QToolBar#pcb_toolbar QToolButton:checked {{ background: {COLORS['comp_sel']}; color: white; }}
            QToolBar::separator {{ width: 1px; margin: 5px 5px; background: {COLORS['panel_brd']}; }}
            QToolBar#component_toolbar QPushButton, QToolBar#pcb_toolbar QToolButton, QToolBar#mask_bar QToolButton {{
                background: transparent; color: {COLORS['text']}; border: 1px solid transparent;
                font-family: '{system_font}'; font-size: 12px; font-weight: 500;
                padding: 0 6px; min-height: 26px; border-radius: 6px;
            }}
            QToolBar#component_toolbar QPushButton:hover, QToolBar#pcb_toolbar QToolButton:hover,
            QToolBar#mask_bar QToolButton:hover {{ background: {COLORS['comp_body']}; border-color: {COLORS['panel_brd']}; }}
            QToolBar#component_toolbar QPushButton:checked, QToolBar#pcb_toolbar QToolButton:checked,
            QToolBar#mask_bar QToolButton:checked, QToolBar#component_toolbar QPushButton#run {{
                background: {COLORS['comp_sel']}; color: white;
            }}
            QToolBar#component_toolbar QPushButton#run:checked {{ background: #b23940; }}
            QToolBar#mask_bar {{ background: {COLORS['panel']}; padding: 3px 7px; }}
            QToolBar QLabel, QToolBar QWidget {{ background-color: transparent; }}
            QToolBar QLabel {{ padding: 0 4px; color: {COLORS['text_dim']}; }}
            QToolBar QComboBox, QToolBar QDoubleSpinBox, QTabWidget#mask_inspector QAbstractSpinBox,
            QTabWidget#mask_inspector QComboBox {{
                background: {COLORS['comp_body']}; border: 1px solid {COLORS['panel_brd']};
                border-radius: 5px; padding: 3px 6px; min-height: 18px;
            }}
            QTabBar::tab {{
                padding: 7px 12px; font-size: 12px; background: {COLORS['panel']};
                color: {COLORS['text_dim']}; border-bottom: 2px solid transparent;
            }}
            QTabBar::tab:selected {{ color: {COLORS['text']}; border-bottom-color: {COLORS['comp_sel']};
                background: {COLORS['comp_body']}; }}
            QTabWidget::pane {{ border: none; }}
            QToolButton#close_tab {{ border: none; border-radius: 4px; background: transparent; }}
            QToolButton#close_tab:hover {{ background: {COLORS['panel_brd']}; }}
            QLabel#tool_section {{ font-weight: bold; color: {COLORS['text_dim']}; }}
            QToolBar#component_toolbar QPushButton {{ padding: 0 4px; }}
            QLabel#mask_hint {{ color: {COLORS['text_dim']}; font-size: 12px; padding: 2px 10px; }}
            QTabWidget#mask_inspector QWidget, QTabWidget#pcb_inspector QWidget {{ font-size: 12px; }}
            QPushButton:disabled {{ color: {COLORS['text_dim']}; }}
            QMessageBox QPushButton {{ min-width: 82px; padding: 6px 12px; }}
            QMessageBox QLabel {{ font-size: 13px; }}
            QTextEdit, QPlainTextEdit {{ font-family: 'Menlo'; }}
            QTableWidget {{
                background: {COLORS['comp_body']};
                color: {COLORS['text']};
                gridline-color: {COLORS['panel_brd']};
                border: 1px solid {COLORS['panel_brd']};
            }}
            QHeaderView::section {{
                background: {COLORS['toolbar']};
                color: {COLORS['text']};
                border: none; padding: 4px;
            }}
            QTextEdit {{
                background: {COLORS['comp_body']};
                color: {COLORS['current']};
                border: 1px solid {COLORS['panel_brd']};
                border-radius: 6px;
            }}
            QScrollBar:vertical, QScrollBar:horizontal {{
                background: {COLORS['comp_body']}; width: 8px; height: 8px;
            }}
            QScrollBar::handle {{ background: {COLORS['panel_brd']}; border-radius: 6px; }}
            QStatusBar {{ background: {COLORS['toolbar']}; color: {COLORS['text_dim']}; }}
            QSplitter::handle {{ background: {COLORS['panel_brd']}; width: 1px; }}
            QGroupBox {{
                font-family: '{system_font}';
                margin-top: 6px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 6px;
                padding: 0 4px;
            }}
        """)

    # ── Modos ────────────────────────────────────

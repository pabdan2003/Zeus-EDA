"""Pin order in drawings is independent of the stable circuit contact IDs."""
import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication
from nodalab.ui.scene import CircuitScene

_APP = QApplication.instance() or QApplication([])
_ROOT = Path(__file__).resolve().parents[1] / 'backends'


def test_headers_and_shared_connections():
    boards = json.loads(next(_ROOT.glob('*avr*/src/*backend/data/boards.json')).read_text())
    boards['rp2040'] = json.loads(next(_ROOT.glob('*rp2040*/src/*backend/data/board.json')).read_text())
    for board in boards.values():
        scene = CircuitScene()
        kind = board.get('component_type', 'RP2040')
        scene.external_board_definitions = {kind: board}
        item = scene.place_component(kind, QPointF(), name='MCU1')
        pts = item.all_pin_positions_scene()
        assert len({(p.x(), p.y()) for p in pts}) == board['pin_count']
        assert all(p.x() % 20 == p.y() % 20 == 0 for p in pts)
        contacts = list(zip(board['pins'], pts, strict=True))
        def side(left):
            return [pin['name'] for pin, point in sorted(contacts, key=lambda pair: pair[1].y())
                    if (point.x() < 0) == left]
        left, right = side(True), side(False)
        if kind == 'RP2040':
            assert left[0] == 'GP0' and right[0] == 'VBUS' and right[-1] == 'GP16'
            continue
        nets = scene.extract_netlist()
        signals = {}
        for pin in board['pins']:
            name = pin['name'].removeprefix('ICSP ')
            signal = pin.get('gpio', '5V' if name == 'IOREF' else name)
            node = nets[f"MCU1__p{pin['number']}"]
            assert signals.setdefault(signal, node) == node
        assert len(set(signals.values())) == len(signals)
        assert left[-1].endswith('RESET') and right[-1].endswith('GND')
        if kind == 'AVR_328P_COMPACT':
            assert left[:3] == ['D13', '3V3', 'AREF'] and right[:2] == ['D12', 'D11']
        else:
            assert left[:3] == ['NC', 'IOREF', 'RESET']
            assert right[:4] == ['SCL', 'SDA', 'AREF', 'GND']
        if kind == 'AVR_2560_EXTENDED':
            assert left[-20:-4] == [f'D{i}' for i in range(22,54,2)]
            assert right[-20:-4] == [f'D{i}' for i in range(23,54,2)]


def test_legacy_project_keeps_grid_anchors():
    board = json.loads(next(_ROOT.glob('*avr*/src/*backend/data/boards.json')).read_text())['avr-328p-standard']
    del board['header_layout']
    scene = CircuitScene()
    kind = board['component_type']
    scene.external_board_definitions = {kind: board}
    item = scene.place_component(kind, QPointF(), external_definition=board, name='MCU1')
    pts = item.all_pin_positions_scene()
    assert pts[0] == QPointF(-100, -180)
    assert pts[-1] == QPointF(100, -180)

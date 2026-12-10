"""Catalog integration from a schematic to simulation and numbered PCB pads."""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QApplication

from nodalab.engine import MNASolver, Resistor, VoltageSource
from nodalab.pcb import build_pcb_board
from nodalab.ui.document_controller import DocumentController
from nodalab.ui.pcb_editor import PcbEditorWidget
from nodalab.ui.scene import CircuitScene, build_engine_components_for_item

_APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize('kind,temperature,supply,expected', [
    ('LM35', 25, 5, 0.25),
    ('LM35', 25, 3.3, 0),
    ('TMP36', 25, 3.3, 0.75),
    ('TMP36', -20, 3.3, 0.3),
    ('TMP36', 25, 0, 0),
])
def test_sensor_output_depends_on_temperature_and_supply(kind, temperature, supply, expected):
    scene = CircuitScene()
    sensor = scene.place_component(kind, QPointF(), value=temperature,
                                   node1='out', node2='0', node3='supply')
    components = build_engine_components_for_item(sensor, scene.extract_netlist())
    result = MNASolver().solve_dc([
        *components, VoltageSource('V1', 'supply', '0', supply),
        Resistor('R1', 'out', '0', 1e6),
    ])
    assert result['success'], result.get('error')
    assert result['voltages']['out'] == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize('temperature,expected', [(0, 100), (100, 138.5055), (-100, 60.25584)])
def test_pt100_nominal_curve(temperature, expected):
    scene = CircuitScene()
    sensor = scene.place_component('PT100', QPointF(), value=temperature)
    resistor, = build_engine_components_for_item(sensor, scene.extract_netlist())
    assert resistor.R == pytest.approx(expected)


@pytest.mark.parametrize('kind,supply,negative,headroom', [
    ('LM741', 15, -15, 2.0), ('TL081', 12, -12, 1.5), ('LM321', 5, 0, 1.5),
])
def test_op_amp_follower_and_output_saturation(kind, supply, negative, headroom):
    scene = CircuitScene()
    amp = scene.place_component(kind, QPointF(), node1='out', node2='out', node3='in')
    amp.node4, amp.node5 = 'vcc', 'vee'
    controls = build_engine_components_for_item(amp, scene.extract_netlist())
    for voltage, expected in ((1, 1), (supply, supply - headroom)):
        result = MNASolver().solve_dc([
            *controls, VoltageSource('Vp', 'vcc', '0', supply),
            VoltageSource('Vn', 'vee', '0', negative),
            VoltageSource('Vin', 'in', '0', voltage),
        ])
        assert result['success'], result.get('error')
        assert result['voltages']['out'] == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize('kind,package,expected', [
    ('LM741', '', ('?', 'p2', 'p3', 'p5', '?', 'p1', 'p4', '?')),
    ('TL081', 'SOIC-8 1.27mm', ('?', 'p2', 'p3', 'p5', '?', 'p1', 'p4', '?')),
    ('LM321', '', ('p3', 'p5', 'p2', 'p1', 'p4')),
    ('2N3904', '', ('p2', 'p3', 'p1')),
    ('2N3906', '', ('p2', 'p3', 'p1')),
    ('MMBT3904', '', ('p3', 'p2', 'p1')),
    ('MMBT3906', '', ('p3', 'p2', 'p1')),
    ('2N7002', '', ('p3', 'p2', 'p1')),
    ('PT100', '', ('p1', 'p2')),
    ('LM35', '', ('p3', 'p1', 'p2')),
    ('LM35', 'SOIC-8 1.27mm', ('p1', '?', '?', 'p2', '?', '?', '?', 'p3')),
    ('TMP36', '', ('p3', 'p1', 'p2')),
    ('TMP36', 'SOT-23-5', ('p1', 'p3', '?', 'p3', 'p2')),
    ('TMP36', 'SOIC-8 1.27mm', ('p1', '?', '?', 'p2', 'p3', '?', '?', 'p3')),
])
def test_numbered_pads_follow_physical_pinout(kind, package, expected):
    scene = CircuitScene()
    item = scene.place_component(kind, QPointF())
    pins = scene.extract_netlist()
    for index in range(1, len(item.all_pin_positions_scene()) + 1):
        assert f'{item.name}__p{index}' in pins
        setattr(item, f'node{index}', f'p{index}')
    item.footprint_name = package or item.footprint_name
    board = build_pcb_board(scene)
    footprint, = board.footprints
    assert not board.warnings
    assert footprint.footprint_name == item.footprint_name
    assert tuple(pad.net for pad in footprint.pads) == expected
    assert not [issue for issue in board.check_drc() if issue.severity == 'error']


def test_package_change_and_project_round_trip():
    scene = CircuitScene()
    sensor = scene.place_component('TMP36', QPointF(), value=0,
                                   node1='reading', node2='0', node3='vcc')
    sensor.footprint_name = 'SOT-23-5'
    amp = scene.place_component('TL081', QPointF(200, 0))
    amp.footprint_name = 'SOIC-8 1.27mm'
    amp.node4, amp.node5 = 'vcc', 'vee'

    restored = CircuitScene()
    DocumentController._load_sheet_data(None, restored,
                                       DocumentController._serialize_sheet(None, scene))
    sensor, amp = restored.components
    assert (sensor.comp_type, sensor.value, sensor.footprint_name) == ('TMP36', 0, 'SOT-23-5')
    assert (amp.comp_type, amp.node4, amp.node5, amp.footprint_name) == (
        'TL081', 'vcc', 'vee', 'SOIC-8 1.27mm')

    editor = PcbEditorWidget(restored)
    footprint = editor.board.footprints[0]
    assert [pad.net for pad in footprint.pads] == ['reading', 'vcc', '?', 'vcc', '0']
    editor.apply_properties(footprint, {'footprint_name': 'TO-92 Inline P1.27mm'})
    assert [pad.net for pad in footprint.pads] == ['vcc', 'reading', '0']
    editor.apply_properties(footprint, {'footprint_name': 'SOIC-8 1.27mm'})
    assert [pad.net for pad in footprint.pads] == ['reading', '?', '?', '0', 'vcc', '?', '?', 'vcc']


@pytest.mark.parametrize('kind,sign,turn_on', [
    ('2N3904', 1, 4), ('2N3906', -1, -4), ('2N7002', 1, 5),
])
def test_named_transistors_switch_current(kind, sign, turn_on):
    scene = CircuitScene()
    transistor = scene.place_component(kind, QPointF(), node1='out', node2='0', node3='control')
    components = build_engine_components_for_item(transistor, scene.extract_netlist())
    for control, on in ((0, False), (turn_on, True)):
        result = MNASolver().solve_dc([
            *components, VoltageSource('Vs', 'supply', '0', sign * 5),
            VoltageSource('Vin', 'in', '0', control),
            Resistor('Rload', 'supply', 'out', 1000),
            Resistor('Rin', 'in', 'control', 10_000),
        ])
        assert result['success'], result.get('error')
        voltage = abs(result['voltages']['out'])
        assert voltage < 1 if on else voltage > 4.9
